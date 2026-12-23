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

"""Tests for the waits between delivery polls."""

import itertools
from typing import Any, Callable, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from web3.constants import ADDRESS_ZERO

import mech_client
from mech_client.domain.delivery import (
    FAST_POLL_SCHEDULE,
    MIN_POLL_SECONDS,
    WAIT_SLEEP,
    OffchainDeliveryWatcher,
    OnchainDeliveryWatcher,
)
from mech_client.domain.delivery.base import DeliveryWatcher
from mech_client.domain.delivery.poll import (
    MAX_POLL_SCHEDULE_LENGTH,
    poll_delays,
    validate_poll_schedule,
)

OFFCHAIN = "mech_client.domain.delivery.offchain_watcher"
ONCHAIN = "mech_client.domain.delivery.onchain_watcher"


def _first(schedule: Optional[tuple], count: int) -> List[float]:
    """The first ``count`` waits a schedule gives."""
    return list(itertools.islice(poll_delays(schedule), count))


def _stop_after(
    watcher: DeliveryWatcher, polls: int, waits: List[float]
) -> Callable[[float], Any]:
    """An asyncio.sleep stand-in that records each wait and ends the watch after ``polls``."""

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == polls:
            watcher.timeout = -1  # the next timeout check ends the loop

    return sleep


class TestValidatePollSchedule:
    """Only waits from MIN_POLL_SECONDS to WAIT_SLEEP make a schedule."""

    def test_none_is_the_default(self) -> None:
        """None stays None: the fixed interval."""
        assert validate_poll_schedule(None) is None

    def test_a_schedule_becomes_a_tuple_of_floats(self) -> None:
        """Any sequence of in-range numbers is accepted, ints included."""
        assert validate_poll_schedule([1, 2.5, 3]) == (1.0, 2.5, 3.0)
        assert validate_poll_schedule(FAST_POLL_SCHEDULE) == FAST_POLL_SCHEDULE

    def test_the_bounds_are_inclusive(self) -> None:
        """Exactly the minimum and exactly the default interval are allowed."""
        assert validate_poll_schedule((MIN_POLL_SECONDS, WAIT_SLEEP)) == (
            MIN_POLL_SECONDS,
            WAIT_SLEEP,
        )

    @pytest.mark.parametrize(
        "schedule",
        [
            (),
            [],
            "0.5",
            b"1",
            0.5,
            {0.5},
            (0.0,),
            (MIN_POLL_SECONDS / 2,),
            (-1.0,),
            (WAIT_SLEEP + 0.001,),
            (0.5, 10.0),
            (0.1,),
            (1.0,),
            (0.5, 1.0),
            (3.0, 0.5),
            (0.5,) * 8 + (WAIT_SLEEP,),
            (float("nan"),),
            (float("inf"),),
            (True,),
            ("1",),
            (None,),
        ],
    )
    def test_anything_else_is_refused(self, schedule: Any) -> None:
        """Empty, too long, not ending at WAIT_SLEEP, out of range or not numbers."""
        with pytest.raises(ValueError, match="poll_schedule"):
            validate_poll_schedule(schedule)


class TestPollDelays:
    """The waits in order, the last repeated."""

    def test_the_default_waits_the_fixed_interval(self) -> None:
        """No schedule: WAIT_SLEEP every time, as before."""
        assert _first(None, 5) == [WAIT_SLEEP] * 5

    def test_the_fast_schedule_backs_off_to_the_default(self) -> None:
        """0.5, 1, 2, then the default interval forever."""
        assert _first(FAST_POLL_SCHEDULE, 7) == [0.5, 1.0, 2.0, 3.0, 3.0, 3.0, 3.0]

    def test_every_schedule_settles_at_the_default(self) -> None:
        """The longest allowed fast prefix still ends at WAIT_SLEEP, forever."""
        longest = (MIN_POLL_SECONDS,) * (MAX_POLL_SCHEDULE_LENGTH - 1) + (WAIT_SLEEP,)

        assert validate_poll_schedule(longest) == longest
        assert _first(longest, 10)[-3:] == [WAIT_SLEEP] * 3
        assert _first((WAIT_SLEEP,), 3) == [WAIT_SLEEP] * 3

    def test_the_fast_schedule_is_exported(self) -> None:
        """Callers can import it from mech_client itself."""
        assert mech_client.FAST_POLL_SCHEDULE is FAST_POLL_SCHEDULE
        assert "PollSchedule" in mech_client.__all__


class TestWatcherSchedule:
    """Both watchers wait as their schedule says, and refuse a bad one."""

    @pytest.mark.parametrize(
        "build",
        [
            lambda s: OffchainDeliveryWatcher("https://m", 1.0, poll_schedule=s),
            lambda s: OnchainDeliveryWatcher(MagicMock(), MagicMock(), 1.0, None, s),
        ],
    )
    def test_a_bad_schedule_is_refused_at_construction(
        self, build: Callable[[Any], DeliveryWatcher]
    ) -> None:
        """The check runs before any poll."""
        with pytest.raises(ValueError, match="poll_schedule"):
            build((5.0,))

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("schedule", "expected"),
        [
            (None, [WAIT_SLEEP] * 5),
            (FAST_POLL_SCHEDULE, [0.5, 1.0, 2.0, 3.0, 3.0]),
        ],
    )
    async def test_offchain_waits_follow_the_schedule(
        self, schedule: Optional[tuple], expected: List[float]
    ) -> None:
        """Each empty poll is followed by the schedule's next wait."""
        watcher = OffchainDeliveryWatcher(
            "https://m", 60.0, poll_schedule=schedule
        )
        waits: List[float] = []

        with (
            patch.object(watcher, "_fetch_offchain_data", AsyncMock(return_value={})),
            patch(f"{OFFCHAIN}.asyncio.sleep", _stop_after(watcher, 5, waits)),
        ):
            assert await watcher.watch(["ab"]) == {}

        assert waits == expected

    @pytest.mark.asyncio
    async def test_each_offchain_watch_starts_the_schedule_afresh(self) -> None:
        """A second watch on the same watcher starts fast again."""
        watcher = OffchainDeliveryWatcher(
            "https://m", 60.0, poll_schedule=FAST_POLL_SCHEDULE
        )
        waits: List[float] = []

        with patch.object(watcher, "_fetch_offchain_data", AsyncMock(return_value={})):
            with patch(f"{OFFCHAIN}.asyncio.sleep", _stop_after(watcher, 2, waits)):
                await watcher.watch(["ab"])
            watcher.timeout = 60.0
            with patch(f"{OFFCHAIN}.asyncio.sleep", _stop_after(watcher, 4, waits)):
                await watcher.watch(["ab"])

        assert waits == [0.5, 1.0, 0.5, 1.0]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("schedule", "expected"),
        [
            (None, [WAIT_SLEEP] * 3),
            (FAST_POLL_SCHEDULE, [0.5, 1.0, 2.0]),
        ],
    )
    async def test_onchain_marketplace_waits_follow_the_schedule(
        self, schedule: Optional[tuple], expected: List[float]
    ) -> None:
        """The marketplace poll waits as the schedule says."""
        contract = MagicMock()
        contract.functions.mapRequestIdInfos.return_value.call.return_value = [
            "data",
            ADDRESS_ZERO,
        ]
        watcher = OnchainDeliveryWatcher(
            contract, MagicMock(), 60.0, poll_schedule=schedule
        )
        waits: List[float] = []

        with patch(f"{ONCHAIN}.asyncio.sleep", _stop_after(watcher, 3, waits)):
            assert await watcher.watch(["ab"]) == {}

        assert waits == expected

    @pytest.mark.asyncio
    async def test_onchain_event_scan_starts_the_schedule_afresh(self) -> None:
        """The Deliver-event scan has its own schedule, starting fast again."""
        ledger_api = MagicMock()
        ledger_api.api.eth.block_number = 10
        ledger_api.api.eth.get_logs.return_value = []
        watcher = OnchainDeliveryWatcher(
            MagicMock(), ledger_api, 60.0, poll_schedule=FAST_POLL_SCHEDULE
        )
        waits: List[float] = []

        with patch(f"{ONCHAIN}.asyncio.sleep", _stop_after(watcher, 5, waits)):
            result = await watcher.watch_for_data_urls(
                request_ids=["ab"],
                from_block=1,
                mech_contract_address="0x" + "1" * 40,
                mech_deliver_signature="00",
            )

        assert result == {}
        assert waits == [0.5, 1.0, 2.0, 3.0, 3.0]
