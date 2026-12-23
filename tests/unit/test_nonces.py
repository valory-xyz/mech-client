# -*- coding: utf-8 -*-
# ------------------------------------------------------------------------------
#
#   Copyright 2026 Valory AG
#
#   Licensed under the Apache License, Version 2.0 (the "License");
#   you may not use this file except in compliance with the License.
#   You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#   Unless required by applicable law or agreed to in writing, software
#   distributed under the License is distributed on an "AS IS" BASIS,
#   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#   See the License for the specific language governing permissions and
#   limitations under the License.
#
# ------------------------------------------------------------------------------

"""Tests for the off-chain marketplace nonce allocator."""

import errno
import inspect
import json
import subprocess  # nosec B404  # runs our own interpreter only
import sys
import threading
from pathlib import Path
from unittest.mock import patch
from typing import (
    Any,
    Iterator,
    Callable,
    ContextManager,
    Dict,
    List,
    NamedTuple,
    Optional,
    Tuple,
    cast,
    get_args,
)

import pytest

from mech_client import nonces
from mech_client.domain.delivery.models import DeliveryResult
from mech_client.nonces import (
    NonceAllocator,
    NonceRefused,
    Reservation,
    is_rejected,
    is_rejected_envelope,
    outcome_of,
    send_with_nonce,
)
from mech_client.services.marketplace_service import (
    MechPriceExceeded,
    OffchainRequestRejected,
    OffchainTopUpFailed,
    PreSignHook,
    RequestIdMismatch,
)

SENDER = "0x" + "22" * 20
REQUEST_ID = "01"  # the hex request id of the stub mech's one request
GATEWAY_URL = "https://gateway.example/ipfs/ba/1"  # a read result file's url
MECH_A = "0x" + "a1" * 20
MECH_B = "0x" + "b2" * 20
GAP_RETRIES = 3


class Clock:
    """A clock that only moves when slept on."""

    def __init__(self) -> None:
        """Start at 1000."""
        self.now = 1000.0
        self.slept: List[float] = []

    def __call__(self) -> float:
        """Return the time."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Advance the time."""
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock() -> Clock:
    """Return a fake clock."""
    return Clock()


def _allocator(tmp_path: Path, clock: Clock) -> NonceAllocator:
    """Return an allocator on the fake clock, with a 60 s settle timeout."""
    return NonceAllocator(
        tmp_path,
        settle_timeout=60,
        gap_retries=GAP_RETRIES,
        clock=clock,
        sleep=clock.sleep,
    )


@pytest.fixture
def allocator(tmp_path: Path, clock: Clock) -> Iterator[NonceAllocator]:
    """Return an allocator on the fake clock, released after the test."""
    allocator = _allocator(tmp_path, clock)
    yield allocator
    allocator.close()


def held(allocator: NonceAllocator, nonce: int) -> Optional[Dict[str, Any]]:
    """Return the persisted slot for nonce on the test sender, or None."""
    path = allocator._path  # pylint: disable=protected-access
    queues = json.loads(path.read_text()) if path.exists() else {}
    return queues.get(f"gnosis:{SENDER}", {}).get("slots", {}).get(str(nonce))


def salt_of(allocator: NonceAllocator, nonce: int) -> Optional[str]:
    """Return the salt persisted with a held slot, or None if n is free."""
    slot = held(allocator, nonce)
    return None if slot is None else slot["salt"]


def _sync(allocator: NonceAllocator, map_nonces: int) -> None:
    """Re-read mapNonces for the test sender, as every reserve does."""
    key = allocator.key("gnosis", SENDER)
    # pylint: disable-next=protected-access
    allocator._sync(key, allocator._queue(key), map_nonces)


def reject(status: int, reason: str = "no", nonce: int = 0) -> OffchainRequestRejected:
    """Return mech-client's rejection for one HTTP answer."""
    return OffchainRequestRejected(
        f"HTTP {status}",
        request_id="01",
        nonce=nonce,
        status=status,
        reason=reason,
        unsent=[],
    )


def take(
    allocator: NonceAllocator, map_nonces: int, mech: str = MECH_A, timeout: float = 10
) -> ContextManager[Reservation]:
    """Return a reserve context with a fixed mapNonces."""
    return allocator.reserve(
        "gnosis", SENDER, mech, lambda: map_nonces, timeout=timeout
    )


def _enter(context: ContextManager) -> None:
    """Enter and leave a context, doing nothing inside."""
    with context:
        pass


def _crash_inside(context: ContextManager) -> None:
    """Raise inside a context, as a send that crashed would."""
    with context:
        raise RuntimeError("boom")


def test_nonces_follow_map_nonces_and_held_slots(allocator: NonceAllocator) -> None:
    """Allocate mapNonces + held slots; hold each until mapNonces passes it."""
    with take(allocator, 5) as slot:
        assert slot.nonce == 5
        slot.answered("accepted", mech=MECH_A, salt="s5", posted=True)
    with take(allocator, 5) as slot:
        assert slot.nonce == 6  # 5 is held: unsettled, never reissued
        slot.answered("accepted", mech=MECH_A, salt="s6", posted=True)
    assert salt_of(allocator, 6) == "s6"
    with take(allocator, 6) as slot:
        assert slot.nonce == 7  # 5 settled; 6 still held
        slot.answered("not_accepted", mech=MECH_A, salt="", posted=False)
    with take(allocator, 6) as slot:
        assert slot.nonce == 7  # not accepted: reused
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    assert salt_of(allocator, 99) is None


def test_one_mech_in_flight_per_sender(allocator: NonceAllocator, clock: Clock) -> None:
    """A second mech waits for the first's slots to settle, then is refused."""
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    with pytest.raises(NonceRefused) as refused:
        _enter(take(allocator, 5, MECH_B, timeout=5))
    assert refused.value.rule == "mech-in-flight"
    assert clock.slept  # it waited, re-reading mapNonces
    with take(allocator, 6, MECH_B) as slot:  # settled now
        assert slot.nonce == 6


def test_an_unanswered_reservation_is_held_as_unknown(
    allocator: NonceAllocator,
) -> None:
    """Leaving without an answer (a crash mid-send) never frees the nonce."""
    with pytest.raises(RuntimeError):
        _crash_inside(take(allocator, 5))
    with take(allocator, 5) as slot:
        assert slot.nonce == 6


def test_a_checksummed_mech_is_the_same_mech(allocator: NonceAllocator) -> None:
    """The mech's address in any case is one mech: its own slot never blocks it."""
    with take(allocator, 5, MECH_A.lower()) as slot:
        slot.answered("accepted", mech=MECH_A.lower(), salt="", posted=True)
    with take(allocator, 5, MECH_A.upper().replace("0X", "0x"), timeout=0) as slot:
        assert slot.nonce == 6


def test_a_checksummed_sender_is_the_same_sender(allocator: NonceAllocator) -> None:
    """The sender's address in any case is one queue: its slots are counted once."""
    checksummed = "0x" + "aB" * 20
    with allocator.reserve("Gnosis", checksummed, MECH_A, lambda: 5, timeout=1) as slot:
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    with allocator.reserve(
        "gnosis", checksummed.lower(), MECH_A, lambda: 5, timeout=1
    ) as slot:
        assert slot.nonce == 6  # 5 is held by the same queue
    assert allocator.key("Gnosis", checksummed) == allocator.key(
        "gnosis", checksummed.lower()
    )


def _overdue_queue(allocator: NonceAllocator, clock: Clock) -> None:
    """Hold 5 (unknown) and 6 (accepted, delivered long ago), both overdue: stalled."""
    with take(allocator, 5) as slot:
        slot.answered("unknown", mech=MECH_A, salt="s5", posted=True)
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="s6", posted=True)
    allocator.delivered("gnosis", SENDER, [6])
    clock.now += nonces.RESPONSE_TIMEOUT_SECONDS + 61
    _sync(allocator, 5)
    assert allocator.stalled("gnosis", SENDER)


def test_an_accepted_probe_restarts_the_settle_clock_of_later_slots(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """Unstuck at 5, the queue does not stall again on 6 and re-probe 5."""
    _overdue_queue(allocator, clock)
    with take(allocator, 5) as slot:
        assert slot.nonce == 5
        slot.answered("accepted", mech=MECH_A, salt="s5", posted=True)
    assert cast(dict, held(allocator, 6))["delivered_at"] is None
    with take(allocator, 5) as slot:
        assert slot.nonce == 7
    assert not allocator.stalled("gnosis", SENDER)


def test_a_store_path_that_does_not_exist_is_created(
    tmp_path: Path, clock: Clock
) -> None:
    """A fresh store directory is created, and the first reserve is saved there."""
    allocator = _allocator(tmp_path / "a" / "b", clock)
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    assert (tmp_path / "a" / "b" / nonces.NONCES_FILE).exists()


def test_a_store_path_that_cannot_be_created_is_unwritable(
    tmp_path: Path, clock: Clock
) -> None:
    """A path under a file cannot be created: requests are refused, nothing raises."""
    (tmp_path / "file").write_text("")
    allocator = _allocator(tmp_path / "file" / "store", clock)
    with pytest.raises(NonceRefused) as refused:
        _enter(take(allocator, 5))
    assert refused.value.rule == "mech-queue-unwritable"


def test_a_connect_format_slot_is_held(tmp_path: Path, clock: Clock) -> None:
    """A slot with only state, mech, salt and at, as Connect writes it, is read back."""
    (tmp_path / nonces.NONCES_FILE).write_text(
        json.dumps(
            {
                f"gnosis:{SENDER}": {
                    "stalled": False,
                    "slots": {
                        "5": {
                            "state": "accepted",
                            "mech": MECH_A,
                            "salt": "x",
                            "at": 1000,
                        }
                    },
                }
            }
        )
    )
    allocator = _allocator(tmp_path, clock)
    with take(allocator, 5) as slot:
        assert slot.nonce == 6


def test_a_stored_checksummed_mech_is_the_same_mech(
    tmp_path: Path, clock: Clock
) -> None:
    """A Connect store may keep the mech checksummed: it is still the same mech."""
    checksummed = "0x" + "aB" * 20
    (tmp_path / nonces.NONCES_FILE).write_text(
        json.dumps(
            {
                f"gnosis:{SENDER}": {
                    "slots": {
                        "5": {
                            "state": "accepted",
                            "mech": checksummed,
                            "salt": "",
                            "at": 1000,
                        }
                    }
                }
            }
        )
    )
    allocator = _allocator(tmp_path, clock)
    with take(allocator, 5, checksummed.lower(), timeout=0) as slot:
        assert slot.nonce == 6


def test_reserve_rereads_map_nonces_while_another_mech_settles(
    allocator: NonceAllocator,
) -> None:
    """MECH_B waits for MECH_A's 5 to settle, then gets 6 within its timeout."""
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    map_nonces = iter([5, 5, 6])
    with allocator.reserve(
        "gnosis", SENDER, MECH_B, lambda: next(map_nonces), timeout=30
    ) as slot:
        assert slot.nonce == 6
    assert held(allocator, 5) is None


def test_taken_resolves_our_unknown_or_stalls(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """Taken on a probe over our own unknown slot unstalls; otherwise it stalls."""
    with take(allocator, 5) as slot:
        slot.answered("unknown", mech=MECH_A, salt="s5", posted=True)
    assert allocator.stalled_since("gnosis", SENDER) is None
    with take(allocator, 5) as slot:
        assert slot.nonce == 6
        slot.answered("taken", mech=MECH_A, salt="", posted=True)  # someone else holds 6
    assert allocator.stalled("gnosis", SENDER)
    assert allocator.stalled_since("gnosis", SENDER) == clock.now
    clock.now += 5
    with take(allocator, 5) as slot:
        assert slot.nonce == 5  # stalled: only the probe at mapNonces
        slot.answered("taken", mech=MECH_A, salt="", posted=True)  # our own unknown 5
    assert held(allocator, 5) == {
        "state": "accepted",
        "mech": MECH_A,
        "salt": "s5",
        "at": clock.now - 5,  # its own settle clock runs on
        "delivered_at": None,
    }
    assert allocator.stalled_since("gnosis", SENDER) is None
    with take(allocator, 5) as slot:
        assert slot.nonce == 7  # resumed past 5 and the 6 the mech holds


def test_taken_with_no_slot_of_ours_keeps_that_mech_in_flight(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """The mech holds n for a request we lost: another mech must not be sent n too."""
    with take(allocator, 5) as slot:
        slot.answered("taken", mech=MECH_A, salt="s5", posted=True)
    assert held(allocator, 5) == {
        "state": "unknown",
        "mech": MECH_A,
        "salt": "",
        "at": clock.now,
        "delivered_at": None,
        "taken": True,
    }
    with pytest.raises(NonceRefused) as refused:
        _enter(take(allocator, 5, MECH_B, timeout=0))
    assert refused.value.rule == "mech-in-flight"
    with take(allocator, 6, MECH_B) as slot:  # mapNonces passed 5: settled
        assert slot.nonce == 6


def test_a_taken_marker_survives_a_restart(tmp_path: Path, clock: Clock) -> None:
    """Persisted as an optional field: a restart still keeps the other mech out."""
    first = _allocator(tmp_path, clock)
    with take(first, 5) as slot:
        slot.answered("taken", mech=MECH_A, salt="", posted=True)
    first.close()
    second = _allocator(tmp_path, clock)
    with take(second, 5) as slot:  # the probe over the marker, taken again
        slot.answered("taken", mech=MECH_A, salt="", posted=True)
    assert cast(dict, held(second, 5))["taken"] is True
    assert second.stalled("gnosis", SENDER)
    second.close()


def test_a_taken_flag_that_is_not_a_boolean_is_unreadable(
    tmp_path: Path, clock: Clock
) -> None:
    """A store whose flag cannot be read cannot tell whose the slot is."""
    (tmp_path / nonces.NONCES_FILE).write_text(
        json.dumps(
            {
                f"gnosis:{SENDER}": {
                    "slots": {
                        "5": {
                            "state": "unknown",
                            "mech": MECH_A,
                            "salt": "",
                            "at": 1,
                            "taken": "yes",
                        }
                    }
                }
            }
        )
    )
    allocator = _allocator(tmp_path, clock)
    with pytest.raises(NonceRefused) as refused:
        _enter(take(allocator, 5))
    assert refused.value.rule == "mech-queue-unreadable"
    allocator.close()


def test_taken_over_the_stuck_slot_keeps_the_stall_and_its_clock(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """mapNonces stuck on our overdue slot: taken probes under traffic change nothing.

    The stall clock keeps counting, so hard_cancel becomes allowed.
    """
    _overdue_queue(allocator, clock)
    stalled_at = cast(float, allocator.stalled_since("gnosis", SENDER))
    for _ in range(3):
        clock.now += 300
        with take(allocator, 5) as slot:
            assert slot.nonce == 5  # always the probe at the stuck nonce
            slot.answered("taken", mech=MECH_A, salt="", posted=True)
        assert allocator.stalled_since("gnosis", SENDER) == stalled_at
    assert cast(dict, held(allocator, 5))["state"] == "accepted"  # it is ours
    with allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=900) as nonce:
        assert nonce == 5


def test_an_unknown_probe_over_the_stuck_slot_keeps_its_clock(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """A 5xx to the probe, then the stale-nonce 401: the stuck slot still stalls."""
    _overdue_queue(allocator, clock)
    stalled_at = allocator.stalled_since("gnosis", SENDER)
    stuck_at = cast(dict, held(allocator, 5))["at"]
    clock.now += 300
    with take(allocator, 5) as slot:
        slot.answered("unknown", mech=MECH_A, salt="probe1", posted=True)
    with take(allocator, 5) as slot:
        assert slot.nonce == 5
        slot.answered("taken", mech=MECH_A, salt="probe2", posted=True)
    assert allocator.stalled_since("gnosis", SENDER) == stalled_at
    assert cast(dict, held(allocator, 5))["at"] == stuck_at


def test_a_crash_mid_probe_keeps_the_stuck_slot_as_it_was(
    tmp_path: Path, clock: Clock
) -> None:
    """The probe writes nothing over the held slot, so a restart still sees it stuck."""
    first = _allocator(tmp_path, clock)
    with take(first, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="s5", posted=True)
    first.delivered("gnosis", SENDER, [5])
    clock.now += 61
    _sync(first, 5)
    stalled_at = first.stalled_since("gnosis", SENDER)
    stuck = cast(dict, held(first, 5))
    clock.now += 300
    with take(first, 5) as probe:
        assert probe.nonce == 5
        first.close()  # the process dies before the mech answers
        second = _allocator(tmp_path, clock)
        with take(second, 5) as slot:
            assert slot.nonce == 5
            slot.answered("taken", mech=MECH_A, salt="probe", posted=True)
    assert second.stalled_since("gnosis", SENDER) == stalled_at
    assert cast(dict, held(second, 5)) == stuck
    second.close()


def test_an_unknown_probe_over_a_taken_marker_keeps_the_marker(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """The marker survives an unknown probe, and a crash mid-probe, so the stall stands."""
    with take(allocator, 5) as slot:
        slot.answered("taken", mech=MECH_A, salt="", posted=True)
    stalled_at = allocator.stalled_since("gnosis", SENDER)
    marker_at = clock.now
    clock.now += 5
    with take(allocator, 5) as slot:
        assert cast(dict, held(allocator, 5))["taken"] is True  # the probed slot
        slot.answered("unknown", mech=MECH_A, salt="probe1", posted=True)
    with take(allocator, 5) as slot:
        slot.answered("taken", mech=MECH_A, salt="probe2", posted=True)
    assert allocator.stalled_since("gnosis", SENDER) == stalled_at
    marker = cast(dict, held(allocator, 5))
    assert (marker["state"], marker["at"], marker["taken"]) == (
        "unknown",
        marker_at,
        True,
    )


def test_an_overdue_slot_stalls_the_queue(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """Timed out, then not settled within the settle timeout: stop sending.

    The settle clock starts when the request's own response timeout ends, or
    at its delivery if that came first: a mech still working within its time
    stalls nothing.
    """
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    clock.now += nonces.RESPONSE_TIMEOUT_SECONDS
    _sync(allocator, 5)
    assert not allocator.stalled("gnosis", SENDER)  # still within the settle time
    clock.now += 61
    _sync(allocator, 5)
    assert allocator.stalled("gnosis", SENDER)
    assert allocator.stalled_since("gnosis", SENDER) == clock.now


def test_a_delivery_starts_the_settle_clock(
    tmp_path: Path, allocator: NonceAllocator, clock: Clock
) -> None:
    """Delivered, then not settled within the settle timeout: stop sending."""
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    clock.now += 10
    allocator.delivered("gnosis", SENDER, [5, 9])  # 9 is not held: ignored
    assert cast(dict, held(allocator, 5))["delivered_at"] == clock.now
    clock.now += 50
    allocator.delivered("gnosis", SENDER, [5])  # a second sighting keeps the first
    allocator.delivered("gnosis", SENDER, [9])  # nothing held: nothing written
    clock.now += 11
    _sync(allocator, 5)
    assert allocator.stalled("gnosis", SENDER)
    allocator.close()
    restarted = _allocator(tmp_path, clock)
    queue = restarted._queue(  # pylint: disable=protected-access
        restarted.key("gnosis", SENDER)
    )
    assert queue.slots[5].delivered_at == 1010.0


def test_queues_survive_a_restart(tmp_path: Path, clock: Clock) -> None:
    """Held slots, salts and the stall are read back, so nothing is reissued."""
    first = _allocator(tmp_path, clock)
    with take(first, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="salt", posted=True)
    first.close()
    second = _allocator(tmp_path, clock)
    assert salt_of(second, 5) == "salt"
    with take(second, 5) as slot:
        assert slot.nonce == 6


def test_an_unknown_slot_survives_a_restart_as_unknown(
    tmp_path: Path, clock: Clock
) -> None:
    """A lost answer stays unknown, so a later taken still recognises it as ours."""
    first = _allocator(tmp_path, clock)
    with take(first, 5) as slot:
        slot.answered("unknown", mech=MECH_A, salt="s", posted=True)
    first.close()
    second = _allocator(tmp_path, clock)
    queue = second._queue(  # pylint: disable=protected-access
        second.key("gnosis", SENDER)
    )
    assert queue.slots[5].state == "unknown"


def test_an_unreadable_queue_file_refuses_every_request(
    tmp_path: Path, clock: Clock
) -> None:
    """Held nonces cannot be told from free ones: nothing is sent."""
    (tmp_path / nonces.NONCES_FILE).write_text("{not json")
    allocator = _allocator(tmp_path, clock)
    for context in (
        take(allocator, 5),
        allocator.exclusive("gnosis", SENDER, lambda: 5, timeout=1),
        allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=0),
    ):
        with pytest.raises(NonceRefused) as refused:
            _enter(context)
        assert refused.value.rule == "mech-queue-unreadable"
        assert "could not be read" in str(refused.value)


def test_on_chain_requests_wait_for_an_empty_queue(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """An on-chain request takes mapNonces itself, so no slot may be held."""
    with allocator.exclusive("gnosis", SENDER, lambda: 5, timeout=1):
        pass
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    start = clock.now
    with pytest.raises(NonceRefused, match="on-chain request must wait"):
        _enter(allocator.exclusive("gnosis", SENDER, lambda: 5, timeout=3))
    assert clock.now - start >= 3  # it waited out its timeout first
    map_nonces = iter([5, 5, 6])
    with allocator.exclusive("gnosis", SENDER, lambda: next(map_nonces), timeout=30):
        pass  # the slot settled during the wait
    assert held(allocator, 5) is None


def test_outcomes_follow_the_mechs_answers() -> None:
    """503 retries; the stale-nonce 401 is taken; 4xx not accepted; else unknown."""
    assert outcome_of(reject(503)) == "retry"
    assert outcome_of(reject(401, nonces.NONCE_TAKEN_REASON)) == "taken"
    assert outcome_of(reject(401, "bad signature")) == "unknown"  # held, not freed
    assert outcome_of(reject(402)) == "not_accepted"
    deposited = OffchainRequestRejected(
        "x", request_id="01", nonce=0, status=402, reason="r", unsent=[], deposited=9
    )
    assert outcome_of(deposited) == "not_accepted"
    assert outcome_of(reject(400)) == "not_accepted"  # the bound
    assert outcome_of(reject(499)) == "not_accepted"
    assert outcome_of(reject(399)) == "unknown"
    assert outcome_of(reject(500)) == "unknown"
    top_up = OffchainTopUpFailed("cap", request_id="01", nonce=0, unsent=[])
    assert outcome_of(top_up) == "not_accepted"


def test_the_taken_reason_is_the_mechs_verbatim() -> None:
    """Matched exactly: a drift here would turn every taken 401 into unknown."""
    assert nonces.NONCE_TAKEN_REASON == "wire nonce below sender's next expected slot"


def test_retry_leaves_the_reservation_open_for_the_resends_answer(
    allocator: NonceAllocator,
) -> None:
    """A caller driving a reservation answers retry on a 503, resends, then answers."""
    with take(allocator, 5) as slot:
        slot.answered("retry", mech=MECH_A, salt="s5", posted=True)
        assert slot.outcome is None
        slot.answered("accepted", mech=MECH_A, salt="s5", posted=True)
        assert slot.outcome == "accepted"
    assert cast(dict, held(allocator, 5))["state"] == "accepted"


def test_retry_alone_holds_the_nonce_as_unknown(allocator: NonceAllocator) -> None:
    """A resend may have reached the mech: left after retry, n is held."""
    with take(allocator, 5) as slot:
        slot.answered("retry", mech=MECH_A, salt="s5", posted=True)
    assert cast(dict, held(allocator, 5))["state"] == "unknown"


class BeforeHook(NamedTuple):
    """An exception send_request raises before its pre-sign hook runs."""

    error: Exception


class AfterHook(NamedTuple):
    """An exception send_request raises after the hook, before the POST."""

    error: Exception


class HookNotPassed(NamedTuple):
    """An exception from a send that never handed the hook to send_request."""

    error: Exception


def _send(
    allocator: NonceAllocator, answers: List[Any], **kwargs: Any
) -> Tuple[List[int], Any]:
    """Run send_with_nonce once; ``send`` pops its answers in order.

    ``send`` behaves like send_request: it marks the hook received, runs it,
    then marks it posting before answering, as a POST's answer comes after
    that. A ``BeforeHook`` answer fails before the hook, an ``AfterHook`` one
    after it but before posting, and a ``HookNotPassed`` one without the hook
    ever reaching send_request.
    """
    sent: List[int] = []

    def send(nonce: int, hook: PreSignHook) -> Any:
        sent.append(nonce)
        answer = answers.pop(0)
        if isinstance(answer, HookNotPassed):
            raise answer.error
        hook.mark_received()  # what send_request does on entry
        if isinstance(answer, BeforeHook):
            raise answer.error
        returned = hook(b"id", nonce)
        if inspect.isawaitable(returned):  # send_request's own guard
            returned.close()  # type: ignore[attr-defined]
            raise TypeError("on_request_id must be synchronous")
        if isinstance(answer, AfterHook):  # e.g. the signer, before the POST
            raise answer.error
        hook.mark_posting()  # what send_request does right before the POST
        if isinstance(answer, Exception):
            raise answer
        return answer

    try:
        result = send_with_nonce(
            allocator,
            chain="gnosis",
            sender=SENDER,
            mech=MECH_A,
            salt="s",
            read_map_nonces=lambda: 5,
            send=send,
            not_sent=kwargs.get("not_sent", (KeyError,)),
            timeout=1,
            on_request_id=kwargs.get("on_request_id"),
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        return sent, e
    return sent, result


def _call(data: Any, url: Optional[str] = None) -> Dict[str, Any]:
    """Return what send_request returns for one request, delivered with ``data``.

    ``data`` is the delivery's content: the mech's envelope for an inline
    answer, or None when no result file could be read. ``url`` is the result
    file it was read from, which an inline answer never has.
    """
    return {
        "tx_hash": None,
        "request_ids": [REQUEST_ID],
        "nonces": [5],
        "deliveries": {
            REQUEST_ID: DeliveryResult(request_id=REQUEST_ID, data=data, url=url)
        },
        "receipt": None,
    }


def test_send_with_nonce_retries_a_gap_then_succeeds(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """A 503 resends the same nonce after a pause; a later 200 holds it."""
    sent, result = _send(allocator, [reject(503), {"ok": 1}])
    assert sent == [5, 5]
    assert result == {"ok": 1}
    assert salt_of(allocator, 5) == "s"
    assert clock.slept == [nonces.GAP_RETRY_SECONDS]


def test_send_with_nonce_refuses_a_persistent_gap(allocator: NonceAllocator) -> None:
    """After gap_retries resends the request is refused as mech-nonce-gap; n is free."""
    sent, error = _send(
        allocator, [reject(503, "in-flight limit", 5)] * (GAP_RETRIES + 1)
    )
    assert len(sent) == GAP_RETRIES + 1
    assert isinstance(error, NonceRefused)
    assert error.rule == "mech-nonce-gap"
    # every 503 is read as a gap, so the mech's own reason is what tells them apart
    assert "HTTP 503 (in-flight limit) to nonce 5" in str(error)
    assert salt_of(allocator, 5) is None


@pytest.mark.parametrize(
    ("answer", "rule", "is_held", "detail"),
    [
        (
            reject(401, nonces.NONCE_TAKEN_REASON, 5),
            "mech-nonce-taken",
            True,
            "HTTP 401",
        ),
        (reject(402, "payment required", 5), "mech-request-rejected", True, "402"),
        (reject(500, "boom", 5), "mech-answer-unknown", True, "HTTP 500 (boom)"),
        (
            OffchainTopUpFailed("over the cap", request_id="01", nonce=5, unsent=[]),
            "mech-request-rejected",
            True,
            "top-up for nonce 5 failed: over the cap",
        ),
    ],
)
def test_send_with_nonce_names_each_rejection(
    allocator: NonceAllocator, answer: Exception, rule: str, is_held: bool, detail: str
) -> None:
    """Each answer names its rule; a posted request's slot is held."""
    _, error = _send(allocator, [answer])
    assert isinstance(error, NonceRefused)
    assert error.rule == rule
    assert detail in str(error)
    assert error.__cause__ is answer
    assert (salt_of(allocator, 5) is not None) is is_held


@pytest.mark.parametrize(
    "refusal",
    [
        HookNotPassed(KeyError("refused")),
        AfterHook(KeyError("refused")),
        BeforeHook(
            RequestIdMismatch("lying rpc", expected="aa", reported="bb", nonce=5)
        ),
        BeforeHook(MechPriceExceeded("too much", price=2, max_price=1)),
    ],
)
def test_send_with_nonce_frees_a_nonce_never_sent(
    allocator: NonceAllocator, refusal: Any
) -> None:
    """Refused before the POST (mech-client's own, or listed in not_sent): n is free."""
    sent, error = _send(allocator, [refusal])
    assert error is getattr(refusal, "error", refusal)
    sent, _ = _send(allocator, [{"ok": 1}])
    assert sent == [5]  # the freed 5 was reused


def _deposited_402() -> OffchainRequestRejected:
    """Return a 402 the mech answered after an auto-deposit landed."""
    return OffchainRequestRejected(
        "HTTP 402",
        request_id="01",
        nonce=5,
        status=402,
        reason="payment required",
        unsent=[],
        deposited=9,
    )


@pytest.mark.parametrize(
    "answer",
    [
        reject(400, "bad request", 5),
        reject(402, "payment required", 5),
        _deposited_402(),
        reject(403, "forbidden", 5),
        reject(404, "not found", 5),
        reject(422, "unprocessable", 5),
        OffchainTopUpFailed("over the cap", request_id="01", nonce=5, unsent=[]),
    ],
)
def test_a_posted_request_keeps_its_slot_whatever_the_answer(
    allocator: NonceAllocator, answer: Exception
) -> None:
    """A rejection or a failed top-up after the POST holds n; the next send gets n+1."""
    _, error = _send(allocator, [answer])
    assert isinstance(error, NonceRefused)
    assert error.rule == "mech-request-rejected"  # the mech's rejection, still
    assert "stays held" in str(error)
    assert cast(dict, held(allocator, 5))["state"] == "unknown"
    sent, _ = _send(allocator, [{"ok": 1}])
    assert sent == [6]


def _refused_top_up() -> OffchainTopUpFailed:
    """Return a top-up refused before any deposit transaction was sent."""
    return OffchainTopUpFailed(
        "over the cap", request_id="01", nonce=5, unsent=[], deposit_sent=False
    )


def test_a_top_up_refused_before_any_deposit_frees_its_slot(
    allocator: NonceAllocator,
) -> None:
    """The mech only answered 402 and nothing was deposited: n is free for the next."""
    _, error = _send(allocator, [_refused_top_up()])
    assert isinstance(error, NonceRefused)
    assert error.rule == "mech-request-rejected"
    assert "top-up for nonce 5 failed: over the cap" in str(error)
    assert "stays held" not in str(error)
    assert held(allocator, 5) is None
    sent, result = _send(allocator, [{"ok": 1}])
    assert sent == [5]  # the freed 5 was reused, so the mech sees no gap
    assert result == {"ok": 1}


def test_a_top_up_refused_for_another_nonce_keeps_the_slot(
    allocator: NonceAllocator,
) -> None:
    """A send that broke the one-request rule: the reserved n may be accepted."""
    other = OffchainTopUpFailed(
        "over the cap", request_id="02", nonce=6, unsent=[], deposit_sent=False
    )
    _, error = _send(allocator, [other])
    assert isinstance(error, NonceRefused)
    assert cast(dict, held(allocator, 5))["state"] == "unknown"
    sent, _ = _send(allocator, [{"ok": 1}])
    assert sent == [6]


@pytest.mark.parametrize("gaps", [1, 2, GAP_RETRIES])
def test_a_top_up_failed_after_an_earlier_resend_deposited_keeps_its_slot(
    allocator: NonceAllocator, gaps: int
) -> None:
    """A deposit from the first of several resends was broadcast: n stays held."""
    answers: List[Any] = [reject(503, "gap", 5)] * gaps + [_refused_top_up()]
    sends: List[int] = []

    def send(nonce: int, hook: PreSignHook) -> Any:
        hook.mark_received()
        hook.mark_posting()
        sends.append(nonce)
        if len(sends) == 1:
            hook.record_deposit(3)  # only the first send's 402 deposit landed
        raise answers.pop(0)

    with pytest.raises(NonceRefused) as raised:
        send_with_nonce(
            allocator,
            chain="gnosis",
            sender=SENDER,
            mech=MECH_A,
            salt="s",
            read_map_nonces=lambda: 5,
            send=send,
            not_sent=(KeyError,),
            timeout=1,
        )
    assert "stays held" in str(raised.value)
    assert sends == [5] * (gaps + 1)
    assert cast(dict, held(allocator, 5))["state"] == "unknown"


def test_a_posted_not_sent_exception_keeps_its_slot(
    allocator: NonceAllocator,
) -> None:
    """An exception named in not_sent, raised once posting, holds n all the same."""
    _, error = _send(allocator, [KeyError("after the POST")])
    assert isinstance(error, KeyError)
    assert cast(dict, held(allocator, 5))["state"] == "unknown"
    sent, _ = _send(allocator, [{"ok": 1}])
    assert sent == [6]


def test_a_posted_not_sent_exception_is_logged_as_held(
    allocator: NonceAllocator,
) -> None:
    """The log names the nonce and queue it holds; the caller's type is re-raised."""
    with patch.object(nonces.logger, "warning") as warning:
        _, error = _send(allocator, [KeyError("after the POST")])
    assert type(error) is KeyError  # pylint: disable=unidiomatic-typecheck
    warning.assert_called_once_with(
        nonces._HELD_AS_UNKNOWN,  # pylint: disable=protected-access
        5,
        NonceAllocator.key("gnosis", SENDER),
    )


def test_a_not_sent_exception_before_the_post_logs_no_held_slot(
    allocator: NonceAllocator,
) -> None:
    """Before the POST the slot is freed, so nothing is logged as held."""
    with patch.object(nonces.logger, "warning") as warning:
        _, error = _send(allocator, [AfterHook(KeyError("before the POST"))])
    assert isinstance(error, KeyError)
    warning.assert_not_called()
    assert held(allocator, 5) is None


def test_a_direct_answer_to_a_posted_request_keeps_its_slot(
    allocator: NonceAllocator,
) -> None:
    """A caller driving a reservation says it posted; not_accepted then holds n."""
    with take(allocator, 5) as slot:
        slot.answered("not_accepted", mech=MECH_A, salt="s5", posted=True)
        assert slot.outcome == "unknown"
    assert cast(dict, held(allocator, 5))["state"] == "unknown"
    with take(allocator, 5) as slot:
        assert slot.nonce == 6
        slot.answered("not_accepted", mech=MECH_A, salt="", posted=False)
    assert held(allocator, 6) is None  # not posted: n is free


def test_a_direct_answer_that_omits_posted_cannot_free_a_posted_slot(
    allocator: NonceAllocator,
) -> None:
    """posted is required: an answer that does not say leaves n held."""
    with pytest.raises(TypeError, match="posted"):
        with take(allocator, 5) as slot:
            slot.answered("not_accepted", mech=MECH_A, salt="s5")  # type: ignore[call-arg]
    assert cast(dict, held(allocator, 5))["state"] == "unknown"
    with take(allocator, 5) as slot:
        assert slot.nonce == 6


@pytest.mark.parametrize(
    "error",
    [ValueError("Tool 'x' not available"), RuntimeError("rpc down")],
)
def test_send_with_nonce_frees_a_nonce_that_failed_before_the_hook(
    allocator: NonceAllocator, error: Exception
) -> None:
    """Any failure before the hook returned reached no mech, whatever not_sent says."""
    _, raised = _send(allocator, [BeforeHook(error)], not_sent=())
    assert raised is error
    assert held(allocator, 5) is None


def test_send_with_nonce_runs_the_callers_hook_and_frees_on_its_refusal(
    allocator: NonceAllocator,
) -> None:
    """The caller's hook sees the id; if it raises, nothing was signed."""
    seen: List[Tuple[bytes, int]] = []
    sent, result = _send(
        allocator, [{"ok": 1}], on_request_id=lambda *a: seen.append(a)
    )
    assert (sent, result, seen) == ([5], {"ok": 1}, [(b"id", 5)])

    def refuse(request_id: bytes, nonce: int) -> None:
        raise PermissionError("not this one")

    _, raised = _send(allocator, [{"ok": 1}], on_request_id=refuse, not_sent=())
    assert isinstance(raised, PermissionError)
    assert held(allocator, 6) is None


def test_send_with_nonce_warns_when_send_skips_the_hook(
    allocator: NonceAllocator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A send that never runs the hook still records the answer, but says so."""
    warnings: List[str] = []
    monkeypatch.setattr(
        nonces.logger, "warning", lambda msg, *args: warnings.append(msg % args)
    )
    result = send_with_nonce(
        allocator,
        chain="gnosis",
        sender=SENDER,
        mech=MECH_A,
        salt="s",
        read_map_nonces=lambda: 5,
        send=lambda nonce, hook: {"ok": nonce},  # type: ignore[arg-type,return-value]
        not_sent=(),
        timeout=1,
    )
    assert result == {"ok": 5}
    assert any("never passed" in w for w in warnings)
    assert cast(dict, held(allocator, 5))["state"] == "accepted"


def test_send_with_nonce_holds_a_failure_when_send_never_passed_the_hook(
    allocator: NonceAllocator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the hook nothing tells a failure before the POST from one after."""
    errors: List[str] = []
    monkeypatch.setattr(
        nonces.logger, "error", lambda msg, *args: errors.append(msg % args)
    )
    _, raised = _send(allocator, [HookNotPassed(ValueError("transport"))], not_sent=())
    assert isinstance(raised, ValueError)
    assert cast(dict, held(allocator, 5))["state"] == "unknown"
    assert any("never passed" in e for e in errors)


def test_a_signer_failure_after_the_hook_frees_the_nonce(
    allocator: NonceAllocator,
) -> None:
    """Signing comes after the hook but before the POST: nothing reached the mech."""
    _, raised = _send(allocator, [AfterHook(ValueError("bad v byte"))], not_sent=())
    assert isinstance(raised, ValueError)
    assert held(allocator, 5) is None


def test_an_async_hook_is_refused_and_frees_the_nonce(
    allocator: NonceAllocator,
) -> None:
    """send_request's async-hook guard still fires through the tracking hook."""

    async def record(request_id: bytes, nonce: int) -> None:
        raise AssertionError("never awaited")

    sent, raised = _send(allocator, [{"ok": 1}], on_request_id=record)
    assert isinstance(raised, TypeError)
    assert held(allocator, 5) is None


def test_each_gap_retry_gets_a_fresh_hook(allocator: NonceAllocator) -> None:
    """A retry failing before its hook is a pre-sign failure, whatever attempt 1 did."""
    sent, raised = _send(
        allocator, [reject(503), BeforeHook(RuntimeError("rpc down"))], not_sent=()
    )
    assert sent == [5, 5]
    assert isinstance(raised, RuntimeError)
    assert held(allocator, 5) is None


def test_gap_retries_zero_never_resends(tmp_path: Path, clock: Clock) -> None:
    """Zero limits are valid: a 503 is sent once and refused as a nonce gap."""
    allocator = NonceAllocator(
        tmp_path, settle_timeout=0, gap_retries=0, clock=clock, sleep=clock.sleep
    )
    sent, raised = _send(allocator, [reject(503)])
    assert sent == [5]
    assert isinstance(raised, NonceRefused)
    assert raised.rule == "mech-nonce-gap"


def test_send_with_nonce_holds_a_lost_answer(allocator: NonceAllocator) -> None:
    """A transport error after the POST may have reached the mech: n is held."""
    sent, error = _send(allocator, [ConnectionError("lost")])
    assert sent == [5]
    assert isinstance(error, ConnectionError)
    assert cast(dict, held(allocator, 5))["state"] == "unknown"
    with take(allocator, 5) as slot:
        assert slot.nonce == 6


def test_send_with_nonce_frees_a_nonce_the_mech_rejected(
    allocator: NonceAllocator,
) -> None:
    """A delivery carrying status rejected frees n: the next request reuses it."""
    sent, result = _send(allocator, [_call({"status": "rejected", "reason": "no"})])
    assert sent == [5]
    assert result["deliveries"]  # the caller is still handed the delivery
    assert held(allocator, 5) is None
    sent, _ = _send(allocator, [_call({"status": "ok"})])
    assert sent == [5]  # reused, not skipped


@pytest.mark.parametrize(
    "data",
    [
        {"status": "ok", "content_cid": "ba"},
        {"status": "REJECTED"},
        {"reason": "no status at all"},
        {"status": None},
        "rejected",
        None,
    ],
)
def test_send_with_nonce_holds_a_nonce_not_delivered_as_rejected(
    allocator: NonceAllocator, data: Any
) -> None:
    """Only the mech's own rejected status frees n; any other payload holds it."""
    _, result = _send(allocator, [_call(data)])
    assert result["nonces"] == [5]  # the payload was read, not tripped over
    assert salt_of(allocator, 5) == "s"


def test_send_with_nonce_frees_only_the_nonce_its_own_delivery_rejected(
    allocator: NonceAllocator,
) -> None:
    """A rejection carried for another nonce of the call is not this slot's."""
    result = _call({"status": "rejected"})
    result["nonces"] = [6]  # the rejected delivery belongs to another request
    _, returned = _send(allocator, [result])
    assert returned["nonces"] == [6]
    assert salt_of(allocator, 5) == "s"  # the reserved nonce stays held
    with take(allocator, 5) as slot:
        assert slot.nonce == 6


def test_send_with_nonce_holds_a_nonce_whose_delivery_never_arrived(
    allocator: NonceAllocator,
) -> None:
    """A watch that timed out carries no delivery for the request: n stays held."""
    result = _call({"status": "rejected"})
    result["deliveries"] = {}
    _, returned = _send(allocator, [result])
    assert returned["deliveries"] == {}
    assert salt_of(allocator, 5) == "s"


def test_send_with_nonce_holds_a_nonce_whose_result_file_says_rejected(
    allocator: NonceAllocator,
) -> None:
    """A pinned result file is tool output: only the mech's inline answer frees n."""
    _, result = _send(allocator, [_call({"status": "rejected"}, url=GATEWAY_URL)])
    assert result["nonces"] == [5]
    assert salt_of(allocator, 5) == "s"


def test_a_rejected_delivery_keeps_a_probed_slot_under_a_later_one(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """6 is held above the probe at 5, so 5 keeps a slot: the one probed over."""
    _overdue_queue(allocator, clock)
    _, result = _send(allocator, [_call({"status": "rejected"})])
    assert result["nonces"] == [5]
    assert cast(dict, held(allocator, 5))["salt"] == "s5"  # the probed slot
    assert salt_of(allocator, 6) == "s6"
    # the POST was accepted, so 6 gets its settle clock back, as for ACCEPTED
    assert cast(dict, held(allocator, 6))["at"] == clock.now
    assert cast(dict, held(allocator, 6))["delivered_at"] is None
    assert not allocator.stalled("gnosis", SENDER)


def test_a_rejected_delivery_frees_the_only_slot_a_probe_ran_over(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """The mech admitted the probe, so it holds nothing at mapNonces: n is free."""
    with take(allocator, 5) as slot:
        slot.answered("unknown", mech=MECH_A, salt="s5", posted=True)
    clock.now += nonces.RESPONSE_TIMEOUT_SECONDS + 61
    _sync(allocator, 5)
    assert allocator.stalled("gnosis", SENDER)
    _, result = _send(allocator, [_call({"status": "rejected"})])
    assert result["nonces"] == [5]
    assert held(allocator, 5) is None
    assert not allocator.stalled("gnosis", SENDER)  # nothing left to re-stall on
    with take(allocator, 5) as slot:
        assert slot.nonce == 5


def test_a_rejected_delivery_holds_a_probe_a_gapped_store_held_above(
    tmp_path: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store that already has a gap must not be given a second one."""
    (tmp_path / nonces.NONCES_FILE).write_text(
        json.dumps(
            {
                f"gnosis:{SENDER}": {
                    "stalled": True,
                    "slots": {
                        "6": {
                            "state": "accepted",
                            "mech": MECH_A,
                            "salt": "s6",
                            "at": 1000,
                        }
                    },
                }
            }
        )
    )
    allocator = _allocator(tmp_path, clock)
    infos: List[str] = []
    monkeypatch.setattr(
        nonces.logger, "info", lambda msg, *args: infos.append(msg % args)
    )
    _, result = _send(allocator, [_call({"status": "rejected"})])
    assert result["nonces"] == [5]
    assert salt_of(allocator, 5) == "s"  # held: freeing it would gap under 6
    assert salt_of(allocator, 6) == "s6"
    assert any("stay held" in i for i in infos)
    assert not allocator.stalled("gnosis", SENDER)  # the POST was accepted
    allocator.close()


def test_each_request_of_a_call_pairs_with_its_own_nonce() -> None:
    """request_ids and nonces are in send order, so each delivery names its nonce."""
    result = {
        "request_ids": ["01", "02"],
        "nonces": [5, 6],
        "deliveries": {
            "01": DeliveryResult(request_id="01", data={"status": "ok"}),
            "02": DeliveryResult(request_id="02", data={"status": "rejected"}),
        },
    }
    # pylint: disable-next=protected-access
    assert nonces._rejected_nonces(cast(Any, result)) == [6]


@pytest.mark.parametrize(
    ("delivery", "rejected"),
    [
        (DeliveryResult(request_id="01", data={"status": "rejected"}), True),
        (
            DeliveryResult(
                request_id="01", data={"status": "rejected", "reason": "x"}
            ),
            True,
        ),
        (None, False),  # nothing arrived
        (DeliveryResult(request_id="01", data={"status": "ok"}), False),
        (DeliveryResult(request_id="01", data={}), False),
        (DeliveryResult(request_id="01", data=None), False),  # unreadable
        (DeliveryResult(request_id="01", data="rejected"), False),  # not a dict
        (DeliveryResult(request_id="01", data=["rejected"]), False),
        (  # a result file's tool output, not the mech's envelope
            DeliveryResult(
                request_id="01", data={"status": "rejected"}, url=GATEWAY_URL
            ),
            False,
        ),
    ],
)
def test_is_rejected_reads_only_the_mech_s_inline_envelope(
    delivery: Optional[DeliveryResult], rejected: bool
) -> None:
    """Only an inline delivery whose dict status is rejected is the mech's rejection."""
    assert is_rejected(delivery) is rejected
    if delivery is not None:  # the (data, url) form gives the same answer
        assert is_rejected_envelope(delivery.data, delivery.url) is rejected


@pytest.mark.parametrize(
    ("data", "url", "rejected"),
    [
        ({"status": "rejected"}, None, True),
        ({"status": "rejected"}, GATEWAY_URL, False),  # a result file's output
        ({"status": "ok"}, None, False),
        ({}, None, False),
        (None, None, False),
        ("rejected", None, False),
        (["rejected"], None, False),
    ],
)
def test_is_rejected_envelope_takes_a_delivery_s_data_and_url(
    data: Any, url: Optional[str], rejected: bool
) -> None:
    """A caller holding (data, url) rather than a DeliveryResult gets the same rule."""
    assert is_rejected_envelope(data, url) is rejected


def test_the_private_is_rejected_name_is_the_public_one() -> None:
    """Callers of the earlier private name get the same rule."""
    # pylint: disable-next=protected-access
    assert nonces._is_rejected is is_rejected


def test_the_slot_is_on_disk_before_the_post(allocator: NonceAllocator) -> None:
    """A crash mid-send leaves n held: it was written down before sending."""
    with take(allocator, 5) as slot:
        assert cast(dict, held(allocator, 5))["state"] == "unknown"
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    assert cast(dict, held(allocator, 5))["state"] == "accepted"


def test_a_restart_keeps_the_stall_and_its_time(tmp_path: Path, clock: Clock) -> None:
    """A stalled queue is still stalled after a restart, since the same time."""
    first = _allocator(tmp_path, clock)
    with take(first, 5) as slot:
        slot.answered("taken", mech=MECH_A, salt="", posted=True)
    stalled_at = clock.now
    clock.now += 100
    first.close()
    second = _allocator(tmp_path, clock)
    assert second.stalled_since("gnosis", SENDER) == stalled_at
    with take(second, 5) as slot:
        assert slot.nonce == 5


def test_a_stall_saved_without_its_time_counts_from_the_load(
    tmp_path: Path, clock: Clock
) -> None:
    """A store written before stalled_since existed restarts the stall clock."""
    (tmp_path / nonces.NONCES_FILE).write_text(
        json.dumps({f"gnosis:{SENDER}": {"stalled": True, "slots": {}}})
    )
    allocator = _allocator(tmp_path, clock)
    assert allocator.stalled_since("gnosis", SENDER) == clock.now


def test_the_settle_timeout_boundary_and_an_overdue_unknown(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """Exactly at the timeout is not overdue; past it, accepted or unknown stalls."""
    with take(allocator, 5) as slot:
        slot.answered("unknown", mech=MECH_A, salt="", posted=True)
    clock.now += nonces.RESPONSE_TIMEOUT_SECONDS + 60
    _sync(allocator, 5)
    assert not allocator.stalled("gnosis", SENDER)
    clock.now += 1
    _sync(allocator, 5)
    assert allocator.stalled("gnosis", SENDER)  # a lost POST stalls, not wedges


def test_a_rejected_probe_puts_back_what_it_replaced(allocator: NonceAllocator) -> None:
    """A stalled queue probes at mapNonces over a held slot; a refusal restores it."""
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="kept", posted=True)
    with take(allocator, 5) as slot:
        assert slot.nonce == 6
        slot.answered("taken", mech=MECH_A, salt="", posted=True)
    with take(allocator, 5) as slot:
        assert slot.nonce == 5  # the probe, over our accepted 5
        slot.answered("not_accepted", mech=MECH_A, salt="", posted=False)
    assert cast(dict, held(allocator, 5))["salt"] == "kept"
    with take(allocator, 5) as slot:
        slot.answered("retry", mech=MECH_A, salt="", posted=True)  # resent, same reservation
    # the resend's answer never came: 5 is still held, as our accepted slot
    assert cast(dict, held(allocator, 5))["state"] == "accepted"


def test_rejected_frees_the_slot_for_the_next_request(
    allocator: NonceAllocator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mech discarded the request, so n is free and handed out again."""
    infos: List[str] = []
    monkeypatch.setattr(
        nonces.logger, "info", lambda msg, *args: infos.append(msg % args)
    )
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="s5", posted=True)
    allocator.rejected("gnosis", SENDER, [(5, "s5")])
    assert any("freed" in i for i in infos)
    assert held(allocator, 5) is None  # gone from the store, not just from memory
    assert not allocator.stalled("gnosis", SENDER)
    with take(allocator, 5) as slot:
        assert slot.nonce == 5  # mapNonces still equals it


def test_rejected_leaves_a_nonce_it_does_not_hold(allocator: NonceAllocator) -> None:
    """A nonce never held, or already settled, is a no-op: the held one stands."""
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="s5", posted=True)
    allocator.rejected("gnosis", SENDER, [(4, "s4"), (6, "s6")])
    assert salt_of(allocator, 5) == "s5"
    with take(allocator, 5) as slot:
        assert slot.nonce == 6


def test_rejected_keeps_a_slot_held_as_unknown(allocator: NonceAllocator) -> None:
    """An unknown slot keeps its own rule: only mapNonces passing it frees it."""
    with take(allocator, 5) as slot:
        slot.answered("unknown", mech=MECH_A, salt="s5", posted=True)
    allocator.rejected("gnosis", SENDER, [(5, "s5")])
    assert salt_of(allocator, 5) == "s5"
    with take(allocator, 5) as slot:
        assert slot.nonce == 6


def test_rejected_keeps_a_slot_a_later_one_is_held_above(
    allocator: NonceAllocator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next nonce is mapNonces + held slots, so only the top slot may go."""
    infos: List[str] = []
    monkeypatch.setattr(
        nonces.logger, "info", lambda msg, *args: infos.append(msg % args)
    )
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="s5", posted=True)
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="s6", posted=True)
    allocator.rejected("gnosis", SENDER, [(5, "s5")])
    assert salt_of(allocator, 5) == "s5"  # 6 is live above it
    assert salt_of(allocator, 6) == "s6"
    assert any("stay held" in i for i in infos)
    with take(allocator, 5) as slot:
        assert slot.nonce == 7


def test_rejected_leaves_the_next_request_holding_a_reissued_nonce(
    allocator: NonceAllocator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repeat for the request that freed n must not free what reserved n next."""
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="first", posted=True)
    allocator.rejected("gnosis", SENDER, [(5, "first")])
    with take(allocator, 5) as slot:
        assert slot.nonce == 5  # reissued to the next request
        slot.answered("accepted", mech=MECH_A, salt="second", posted=True)
    infos: List[str] = []
    monkeypatch.setattr(
        nonces.logger, "info", lambda msg, *args: infos.append(msg % args)
    )
    allocator.rejected("gnosis", SENDER, [(5, "first")])  # the late repeat
    assert salt_of(allocator, 5) == "second"
    assert any("stay held" in i for i in infos)
    with take(allocator, 5) as slot:
        assert slot.nonce == 6


def test_rejected_frees_a_batch_from_the_top_down(allocator: NonceAllocator) -> None:
    """Every held slot rejected together is freed, the top one first."""
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="s5", posted=True)
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="s6", posted=True)
    allocator.rejected("gnosis", SENDER, [(5, "s5"), (6, "s6")])
    assert held(allocator, 5) is None
    assert held(allocator, 6) is None
    with take(allocator, 5) as slot:
        assert slot.nonce == 5


def test_rejected_leaves_the_stall_as_it_found_it(
    allocator: NonceAllocator, clock: Clock
) -> None:
    """Freeing a rejected slot is not an accepted request: it clears no stall."""
    _overdue_queue(allocator, clock)
    allocator.rejected("gnosis", SENDER, [(6, "s6")])
    assert held(allocator, 6) is None
    assert allocator.stalled("gnosis", SENDER)


def _hold_lock(allocator: NonceAllocator) -> Tuple[threading.Event, threading.Thread]:
    """Hold the test sender's queue lock in a thread until the event is set."""
    entered, release = threading.Event(), threading.Event()

    def hold() -> None:
        with take(allocator, 5) as slot:
            entered.set()
            release.wait(5)
            slot.answered("accepted", mech=MECH_A, salt="", posted=True)

    worker = threading.Thread(target=hold)
    worker.start()
    entered.wait(5)
    return release, worker


def test_delivered_waits_for_the_queue_lock(allocator: NonceAllocator) -> None:
    """delivered and _sync both change a queue's slots under its own lock."""
    with take(allocator, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
    release, worker = _hold_lock(allocator)  # holds 6 in flight
    marker = threading.Thread(target=allocator.delivered, args=("gnosis", SENDER, [5]))
    marker.start()
    marker.join(0.2)
    assert marker.is_alive()  # waiting for the reservation to be answered
    release.set()
    worker.join(5)
    marker.join(5)
    assert cast(dict, held(allocator, 5))["delivered_at"] is not None


def test_a_second_allocator_on_one_store_is_refused(
    tmp_path: Path, clock: Clock
) -> None:
    """Two would hand out the same nonce; once the first is closed, one may open."""
    first = _allocator(tmp_path, clock)
    with pytest.raises(NonceRefused) as refused:
        _allocator(tmp_path, clock)
    assert refused.value.rule == "mech-queue-locked"
    first.close()
    first.close()  # closing twice is harmless
    second = _allocator(tmp_path, clock)
    with take(second, 5) as slot:
        assert slot.nonce == 5
    second.close()


def test_another_process_holding_the_store_is_refused(
    tmp_path: Path, clock: Clock
) -> None:
    """The lock is the operating system's, so it holds across processes too."""
    probe = (
        "import sys\n"
        "from mech_client.nonces import NonceAllocator, NonceRefused\n"
        "try:\n"
        "    NonceAllocator(sys.argv[1], settle_timeout=60, gap_retries=0).close()\n"
        "except NonceRefused as e:\n"
        "    print(e.rule)\n"
        "else:\n"
        "    print('opened')\n"
    )

    def open_elsewhere() -> str:
        return subprocess.run(  # nosec B603  # our own interpreter and code
            [sys.executable, "-c", probe, str(tmp_path)],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        ).stdout.strip()

    allocator = _allocator(tmp_path, clock)
    assert open_elsewhere() == "mech-queue-locked"
    allocator.close()
    assert open_elsewhere() == "opened"


def test_a_closed_allocator_refuses_and_writes_nothing(
    tmp_path: Path, clock: Clock
) -> None:
    """Closed, it is no second payer: it hands out nothing and never saves over the next one."""
    first = _allocator(tmp_path, clock)
    with take(first, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="a5", posted=True)
    first.close()
    with pytest.raises(NonceRefused) as refused:
        _enter(take(first, 5))
    assert refused.value.rule == "mech-queue-closed"
    second = _allocator(tmp_path, clock)
    with take(second, 5) as slot:
        assert slot.nonce == 6
        slot.answered("accepted", mech=MECH_A, salt="b6", posted=True)
    first.delivered("gnosis", SENDER, [5])  # would save first's stale queues
    assert salt_of(second, 6) == "b6"
    assert cast(dict, held(second, 5))["delivered_at"] is None
    second.close()


def test_an_answer_after_close_is_logged_and_not_written(
    tmp_path: Path, clock: Clock
) -> None:
    """The store is the next allocator's: a late answer says what it did not write."""
    first = _allocator(tmp_path, clock)
    with patch.object(nonces.logger, "warning") as warning:
        with take(first, 5) as slot:
            first.close()
            second = _allocator(tmp_path, clock)
            before = second._path.read_text()  # pylint: disable=protected-access
            slot.answered("accepted", mech=MECH_A, salt="a5", posted=True)  # does not raise
    message = warning.call_args.args[0] % warning.call_args.args[1:]
    assert "5" in message and f"gnosis:{SENDER}" in message
    assert "'accepted'" in message
    assert second._path.read_text() == before  # pylint: disable=protected-access
    assert cast(dict, held(second, 5))["state"] == "unknown"
    second.close()


def test_every_change_after_close_is_logged_naming_the_store(
    tmp_path: Path, clock: Clock
) -> None:
    """A hard cancel or a delivery that ends after close says what it did not write."""
    first = _allocator(tmp_path, clock)
    with take(first, 5) as slot:
        slot.answered("accepted", mech=MECH_A, salt="a5", posted=True)
    with take(first, 5) as slot:
        slot.answered("taken", mech=MECH_A, salt="", posted=True)  # 6 taken elsewhere: stall
    stalled_at = first.stalled_since("gnosis", SENDER)
    clock.now += 10
    with patch.object(nonces.logger, "warning") as warning:
        with first.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=0):
            first.close()
        first.delivered("gnosis", SENDER, [5])
    messages = [c.args[0] % c.args[1:] for c in warning.call_args_list]
    store = str(tmp_path / nonces.NONCES_FILE)
    assert len(messages) == 2
    assert all(store in m and f"gnosis:{SENDER}" in m for m in messages)
    assert "hard cancel of mech nonce 5" in messages[0]
    assert "deliveries of mech nonces [5]" in messages[1]
    second = _allocator(tmp_path, clock)
    assert second.stalled_since("gnosis", SENDER) == stalled_at
    assert cast(dict, held(second, 5))["delivered_at"] is None
    second.close()


def test_a_close_mid_reserve_never_sends_an_unsaved_slot(
    tmp_path: Path, clock: Clock
) -> None:
    """Closed between the check and the placeholder's save: n is not handed out."""
    allocator = _allocator(tmp_path, clock)

    def read_then_close() -> int:
        allocator.close()
        return 5

    with pytest.raises(NonceRefused) as refused:
        _enter(allocator.reserve("gnosis", SENDER, MECH_A, read_then_close, timeout=1))
    assert refused.value.rule == "mech-queue-closed"
    assert held(allocator, 5) is None


def test_close_unlocks_before_closing_the_handle(tmp_path: Path, clock: Clock) -> None:
    """The lock is released explicitly; Windows may keep it past a bare close."""
    allocator = _allocator(tmp_path, clock)
    handle = allocator._lock_handle  # pylint: disable=protected-access
    with patch.object(nonces, "_unlock_file", wraps=nonces._unlock_file) as unlock:
        allocator.close()
    unlock.assert_called_once_with(handle)
    assert cast(Any, handle).closed


def test_a_write_is_flushed_to_disk_before_its_rename(
    allocator: NonceAllocator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The placeholder must survive a power loss: data, then rename, then directory.

    Windows cannot open a directory to fsync it, so there the rename is the last step.
    """
    events: List[str] = []
    real_fsync, real_replace = nonces.os.fsync, Path.replace

    def fsync(fd: int) -> None:
        events.append("fsync")
        real_fsync(fd)

    def replace(self: Path, target: Path) -> Path:
        events.append("replace")
        return real_replace(self, target)

    monkeypatch.setattr(nonces.os, "fsync", fsync)
    monkeypatch.setattr(Path, "replace", replace)
    with take(allocator, 5) as slot:
        directory_sync = [] if sys.platform == "win32" else ["fsync"]
        assert events == ["fsync", "replace", *directory_sync]
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)


def test_a_directory_that_cannot_be_synced_still_takes_requests(
    allocator: NonceAllocator,
) -> None:
    """The rename has landed: a mount that cannot fsync a directory only warns."""
    with (
        patch.object(
            nonces, "_sync_dir", side_effect=OSError(errno.EINVAL, "Invalid argument")
        ),
        patch.object(nonces.logger, "warning") as warning,
    ):
        with take(allocator, 5) as slot:
            slot.answered("accepted", mech=MECH_A, salt="a5", posted=True)
        with take(allocator, 5) as slot:
            assert slot.nonce == 6
            slot.answered("accepted", mech=MECH_A, salt="a6", posted=True)
    message = warning.call_args.args[0] % warning.call_args.args[1:]
    assert str(allocator._path.parent) in message  # pylint: disable=protected-access
    assert f"errno {errno.EINVAL}" in message
    assert salt_of(allocator, 6) == "a6"


@pytest.mark.parametrize(
    "error",
    [BlockingIOError(errno.EAGAIN, "busy"), OSError(errno.EACCES, "locked")],
)
def test_a_held_lock_is_refused_as_locked(
    tmp_path: Path, clock: Clock, error: OSError
) -> None:
    """flock's and msvcrt's ways of saying another holder has it."""
    with patch.object(nonces, "_lock_file", side_effect=error):
        with pytest.raises(NonceRefused) as refused:
            _allocator(tmp_path, clock)
    assert refused.value.rule == "mech-queue-locked"


def test_a_lock_that_fails_otherwise_makes_the_store_unwritable(
    tmp_path: Path, clock: Clock
) -> None:
    """A filesystem without locks is not another allocator: say why, and refuse."""
    with (
        patch.object(
            nonces, "_lock_file", side_effect=OSError(errno.ENOLCK, "no locks")
        ),
        patch.object(nonces.logger, "error") as error,
    ):
        allocator = _allocator(tmp_path, clock)
    message = error.call_args.args[0] % error.call_args.args[1:]
    assert "could not lock" in message and "no locks" in message
    with pytest.raises(NonceRefused) as refused:
        _enter(take(allocator, 5))
    assert refused.value.rule == "mech-queue-unwritable"


def test_a_lock_file_that_cannot_be_opened_makes_the_store_unwritable(
    tmp_path: Path, clock: Clock
) -> None:
    """No lock, no store: requests are refused rather than the allocator raising."""
    (tmp_path / nonces.LOCK_FILE).mkdir()
    allocator = _allocator(tmp_path, clock)
    with pytest.raises(NonceRefused) as refused:
        _enter(take(allocator, 5))
    assert refused.value.rule == "mech-queue-unwritable"


def test_a_reservation_is_answered_once(allocator: NonceAllocator) -> None:
    """A second answer would replay the first's prior; its fields are read-only."""
    with take(allocator, 5) as slot:
        assert (slot.nonce, slot.prior, slot.outcome) == (5, None, None)
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)
        with pytest.raises(RuntimeError, match="already answered"):
            slot.answered("not_accepted", mech=MECH_A, salt="", posted=False)
        with pytest.raises(AttributeError):
            slot.nonce = 6  # type: ignore[misc]
        with pytest.raises(AttributeError):
            slot.prior = None  # type: ignore[misc]
    assert cast(dict, held(allocator, 5))["state"] == "accepted"


def test_the_rule_constants_are_the_rule_type() -> None:
    """Callers compare against RULE_* constants; each is a NonceRule value."""
    constants = {v for k, v in vars(nonces).items() if k.startswith("RULE_")}
    assert constants == set(get_args(nonces.NonceRule))


def test_the_lock_wait_is_bounded(allocator: NonceAllocator) -> None:
    """A second request on the same sender waits for the lock, then is refused."""
    release, worker = _hold_lock(allocator)
    with pytest.raises(NonceRefused, match="still being sent"):
        _enter(take(allocator, 5, timeout=0.05))
    release.set()
    worker.join(5)


def test_an_unwritable_store_refuses_requests_not_answers(
    allocator: NonceAllocator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed write never fails an accepted request; it stops the next one."""
    real_replace = Path.replace
    writes: List[int] = []

    def full_after_one(self: Path, target: Path) -> Path:
        writes.append(1)
        if len(writes) > 1:
            raise OSError(28, "No space left on device")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", full_after_one)
    with take(allocator, 5) as slot:  # the placeholder is on disk
        slot.answered("accepted", mech=MECH_A, salt="", posted=True)  # does not raise
    for context in (
        take(allocator, 6),
        allocator.exclusive("gnosis", SENDER, lambda: 5, timeout=1),
        allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=0),
    ):
        with pytest.raises(NonceRefused) as refused:
            _enter(context)
        assert refused.value.rule == "mech-queue-unwritable"


def test_a_placeholder_that_cannot_be_saved_is_never_sent(
    allocator: NonceAllocator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Held only in memory, n would be reissued after a restart: refuse first."""

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "replace", full)
    with pytest.raises(NonceRefused) as refused:  # before the body would run
        _enter(take(allocator, 5))
    assert refused.value.rule == "mech-queue-unwritable"
    queue = allocator._queue(  # pylint: disable=protected-access
        allocator.key("gnosis", SENDER)
    )
    assert queue.slots == {}


@pytest.mark.parametrize(
    "content",
    [
        "[1, 2]",
        '{"gnosis:0x": {"slots": {"5": {"state": "accepted"}}}}',
        '{"gnosis:0x": {"slots": {"5": {"state": "pending", "mech": "m",'
        ' "salt": "", "at": 1}}}}',
    ],
)
def test_a_wrong_shaped_queue_file_is_unreadable(
    tmp_path: Path, clock: Clock, content: str
) -> None:
    """Valid JSON in the wrong shape is as unreadable as broken JSON."""
    (tmp_path / nonces.NONCES_FILE).write_text(content)
    allocator = _allocator(tmp_path, clock)
    with pytest.raises(NonceRefused) as refused:
        _enter(take(allocator, 5))
    assert refused.value.rule == "mech-queue-unreadable"


@pytest.mark.parametrize("kwargs", [{"gap_retries": -1}, {"settle_timeout": -1}])
def test_negative_limits_are_refused(tmp_path: Path, kwargs: Dict[str, int]) -> None:
    """A negative gap_retries would never send; a negative settle timeout makes no sense."""
    with pytest.raises(ValueError, match="must not be negative"):
        NonceAllocator(tmp_path, **{"settle_timeout": 1, "gap_retries": 1, **kwargs})


def test_gap_retries_is_read_only(allocator: NonceAllocator) -> None:
    """It is fixed at construction, where it was checked."""
    assert allocator.gap_retries == GAP_RETRIES
    with pytest.raises(AttributeError):
        allocator.gap_retries = -1  # type: ignore[misc]


def test_a_refusal_reads_as_its_detail() -> None:
    """str() is the detail; rule and detail are kept apart."""
    refused = NonceRefused("mech-in-flight", "wait")
    assert (str(refused), refused.rule, refused.detail) == (
        "wait",
        "mech-in-flight",
        "wait",
    )


class TestHardCancel:
    """The last resort: consume a stuck mapNonces on-chain once stalled long enough."""

    @staticmethod
    def _stall(allocator: NonceAllocator) -> None:
        """Hold 5 (stuck) and 6 (accepted), then stall on a taken 7."""
        for nonce in (5, 6):
            with take(allocator, 5) as slot:
                assert slot.nonce == nonce
                slot.answered("accepted", mech=MECH_A, salt=f"s{nonce}", posted=True)
        with take(allocator, 5) as slot:
            slot.answered("taken", mech=MECH_A, salt="", posted=True)

    def test_a_queue_that_is_not_stalled_is_refused(
        self, allocator: NonceAllocator
    ) -> None:
        """Nothing to recover: refused without yielding."""
        with pytest.raises(NonceRefused) as refused:
            _enter(allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=0))
        assert refused.value.rule == "mech-queue-not-stalled"
        assert "is not stalled" in str(refused.value)

    def test_a_stall_younger_than_the_threshold_is_refused(
        self, allocator: NonceAllocator, clock: Clock
    ) -> None:
        """Stalled, but not for long enough yet."""
        self._stall(allocator)
        clock.now += 599
        with pytest.raises(NonceRefused) as refused:
            _enter(allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=600))
        assert refused.value.rule == "mech-queue-not-stalled"
        assert "stalled for 599s" in str(refused.value)

    def test_a_probe_taken_again_keeps_the_stall_clock(
        self, allocator: NonceAllocator, clock: Clock
    ) -> None:
        """Probes another signer keeps taking do not restart the hard-cancel wait."""
        with take(allocator, 5) as slot:
            slot.answered("taken", mech=MECH_A, salt="", posted=True)  # not ours
        stalled_at = clock.now
        clock.now += 300
        with take(allocator, 5) as slot:
            assert slot.nonce == 5
            slot.answered("taken", mech=MECH_A, salt="", posted=True)
        assert allocator.stalled_since("gnosis", SENDER) == stalled_at
        assert cast(dict, held(allocator, 5))["at"] == stalled_at  # still theirs

    def test_it_yields_map_nonces_and_the_next_sync_frees_only_that_slot(
        self, allocator: NonceAllocator, clock: Clock
    ) -> None:
        """n = mapNonces is consumed; later accepted slots stay held."""
        self._stall(allocator)
        clock.now += 600
        with allocator.hard_cancel(
            "gnosis", SENDER, lambda: 5, stalled_for=600
        ) as nonce:
            assert nonce == 5
        # the on-chain request moved mapNonces past 5
        with take(allocator, 6) as slot:
            assert slot.nonce == 6  # still stalled: the probe at mapNonces
            # the mech already holds our 6, so it answers as the deployed one does
            slot.answered("taken", mech=MECH_A, salt="", posted=True)
        assert held(allocator, 5) is None
        assert salt_of(allocator, 6) == "s6"
        assert not allocator.stalled("gnosis", SENDER)

    def test_each_cancel_needs_its_own_stall_window(
        self, allocator: NonceAllocator, clock: Clock
    ) -> None:
        """A second cancel straight after the first is refused, then allowed later."""
        self._stall(allocator)
        clock.now += 600
        with allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=600):
            clock.now += 30  # the on-chain request takes a while
        assert allocator.stalled_since("gnosis", SENDER) == clock.now
        with pytest.raises(NonceRefused) as refused:
            _enter(allocator.hard_cancel("gnosis", SENDER, lambda: 6, stalled_for=600))
        assert refused.value.rule == "mech-queue-not-stalled"
        clock.now += 600
        with allocator.hard_cancel(
            "gnosis", SENDER, lambda: 6, stalled_for=600
        ) as nonce:
            assert nonce == 6

    def test_a_failed_cancel_also_restarts_the_window(
        self, tmp_path: Path, allocator: NonceAllocator, clock: Clock
    ) -> None:
        """The on-chain request may have landed even if the body raised."""
        self._stall(allocator)
        clock.now += 600
        with pytest.raises(RuntimeError):
            _crash_inside(
                allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=600)
            )
        assert allocator.stalled_since("gnosis", SENDER) == clock.now
        allocator.close()
        assert _allocator(tmp_path, clock).stalled_since("gnosis", SENDER) == clock.now

    def test_a_taken_probe_over_a_fresh_slot_restarts_later_clocks(
        self, allocator: NonceAllocator, clock: Clock
    ) -> None:
        """After a cancel, a taken probe at 6 unstalls and 7's old delivery is forgiven."""
        for nonce in (5, 6, 7):
            with take(allocator, 5) as slot:
                assert slot.nonce == nonce
                slot.answered("accepted", mech=MECH_A, salt=f"s{nonce}", posted=True)
        with take(allocator, 5) as slot:
            slot.answered("taken", mech=MECH_A, salt="", posted=True)  # 8 taken elsewhere: stall
        with allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=0):
            pass
        _sync(allocator, 6)  # the on-chain request consumed 5
        allocator.delivered("gnosis", SENDER, [7])
        clock.now += 61  # past 7's settle timeout, not past 6's
        with take(allocator, 6) as slot:
            assert slot.nonce == 6  # the probe
            slot.answered("taken", mech=MECH_A, salt="", posted=True)  # the mech holds our 6
        assert not allocator.stalled("gnosis", SENDER)
        assert cast(dict, held(allocator, 7))["at"] == clock.now
        assert cast(dict, held(allocator, 7))["delivered_at"] is None
        with take(allocator, 6) as slot:
            assert slot.nonce == 9  # 8 is still held by the other request

    def test_it_restarts_the_settle_clock_of_later_slots(
        self, allocator: NonceAllocator, clock: Clock
    ) -> None:
        """After consuming 5 on-chain, 6 is not overdue at once."""
        _overdue_queue(allocator, clock)
        with allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=0):
            pass
        _sync(allocator, 6)  # the on-chain request moved mapNonces past 5
        assert held(allocator, 5) is None
        assert cast(dict, held(allocator, 6))["at"] == clock.now
        assert cast(dict, held(allocator, 6))["delivered_at"] is None
        with take(allocator, 6) as slot:  # still stalled from the cancel: probe 6
            assert slot.nonce == 6
            slot.answered("taken", mech=MECH_A, salt="", posted=True)  # the mech holds our 6
        with take(allocator, 6) as slot:
            assert slot.nonce == 7

    def test_it_holds_the_queue_while_the_on_chain_request_is_sent(
        self, allocator: NonceAllocator, clock: Clock
    ) -> None:
        """No off-chain request goes out meanwhile, and a send in flight refuses it."""
        self._stall(allocator)
        clock.now += 600
        with allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=600):
            with pytest.raises(NonceRefused, match="still being sent"):
                _enter(take(allocator, 5, timeout=0))
        release, worker = _hold_lock(allocator)
        with pytest.raises(NonceRefused) as refused:
            _enter(allocator.hard_cancel("gnosis", SENDER, lambda: 5, stalled_for=0))
        assert refused.value.rule == "mech-in-flight"
        release.set()
        worker.join(5)
