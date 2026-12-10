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

"""Tests for the phase events the delivery watchers report."""

import inspect
from typing import Any, Callable, List, Tuple
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests
from web3.constants import ADDRESS_ZERO

import mech_client
from mech_client.domain import phases
from mech_client.domain.delivery.offchain_watcher import OffchainDeliveryWatcher
from mech_client.domain.delivery.onchain_watcher import OnchainDeliveryWatcher
from mech_client.domain.phases import notify_phase

OFFCHAIN = "mech_client.domain.delivery.offchain_watcher"
ONCHAIN = "mech_client.domain.delivery.onchain_watcher"
RESULT_FILE_HASH = "a" * 64


def _recorder() -> Tuple[List[str], Callable[[str, float], None]]:
    """A callback recording event names, and the list it records into."""
    events: List[str] = []
    return events, lambda event, at: events.append(event)


def _poll(*bodies: Any) -> List[MagicMock]:
    """One ``fetch_offchain_info`` response per body, in order."""
    responses = []
    for body in bodies:
        response = MagicMock()
        response.json.return_value = body
        response.raise_for_status.return_value = None
        responses.append(response)
    return responses


def _expiring_clock(polls: int) -> Any:
    """``time.time`` values that allow ``polls`` timeout checks, then expire."""

    def clock() -> Any:
        yield 0.0  # start_time
        for _ in range(polls):
            yield 0.0
        while True:
            yield 999.0

    return clock()


class TestNotifyPhase:
    """The guard every event goes through."""

    def test_no_callback_is_a_no_op(self) -> None:
        """Left out, nothing is called."""
        notify_phase(None, phases.PHASE_POSTED)

    def test_the_callback_gets_the_event_and_monotonic_time(self) -> None:
        """The callback is handed the event and ``time.monotonic()``."""
        on_phase = MagicMock()

        with patch.object(phases.time, "monotonic", return_value=12.5):
            notify_phase(on_phase, phases.PHASE_POSTED)

        on_phase.assert_called_once_with("posted", 12.5)

    def test_an_async_callback_is_closed_and_warned_about(self) -> None:
        """A coroutine nothing would await is closed, never left pending."""
        coroutines: List[Any] = []

        async def record(event: str, at: float) -> None:
            """Never runs."""

        def callback(event: str, at: float) -> Any:
            coroutines.append(record(event, at))
            return coroutines[-1]

        with patch.object(phases, "logger") as logger:
            notify_phase(callback, phases.PHASE_POSTED)

        assert inspect.getcoroutinestate(coroutines[0]) == inspect.CORO_CLOSED
        logger.warning.assert_called_once_with(
            "on_phase must be synchronous; the %s event was not recorded", "posted"
        )

    def test_a_returned_task_is_left_to_run(self) -> None:
        """A sync callback that scheduled its own work has recorded the event."""

        class Scheduled:  # pylint: disable=too-few-public-methods
            """Awaitable, like a Task the callback started, but not a coroutine."""

            def __await__(self) -> Any:
                return iter([])

        with patch.object(phases, "logger") as logger:
            notify_phase(MagicMock(return_value=Scheduled()), phases.PHASE_POSTED)

        logger.warning.assert_not_called()

    def test_a_raising_callback_is_logged_at_debug_and_swallowed(self) -> None:
        """A callback bug never reaches the request."""
        with patch.object(phases, "logger") as logger:
            notify_phase(MagicMock(side_effect=RuntimeError("bug")), "posted")

        logger.debug.assert_called_once()

    def test_the_names_are_exported(self) -> None:
        """An off-chain payer imports the type and the names from mech_client."""
        assert mech_client.OnPhase is phases.OnPhase
        for name in (
            "PHASE_REQUEST_ID",
            "PHASE_POSTED",
            "PHASE_POLL_EMPTY",
            "PHASE_POLL_ANSWERED",
            "PHASE_RESULT_FETCHED",
        ):
            assert name in mech_client.__all__
            assert getattr(mech_client, name) == getattr(phases, name)


class TestOffchainWatcherPhases:
    """The off-chain watcher reports each poll and the result-file read."""

    @pytest.mark.anyio
    @patch(f"{OFFCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{OFFCHAIN}.fetch_result_file", return_value={"result": "x"})
    @patch(f"{OFFCHAIN}.requests")
    async def test_on_phase_polls_then_answer(
        self, mock_requests: MagicMock, _fetch: MagicMock, _sleep: AsyncMock
    ) -> None:
        """Empty polls, the answering poll, then the file read."""
        mock_requests.get.side_effect = _poll(
            {}, {}, {"task_result": RESULT_FILE_HASH}
        )
        events, on_phase = _recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_empty", "poll_empty", "poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{OFFCHAIN}.fetch_result_file", return_value={"result": "x"})
    @patch(f"{OFFCHAIN}.requests")
    async def test_on_phase_first_poll_answers(
        self, mock_requests: MagicMock, _fetch: MagicMock
    ) -> None:
        """An answer on the first poll has no ``poll_empty`` before it."""
        mock_requests.get.side_effect = _poll({"task_result": RESULT_FILE_HASH})
        events, on_phase = _recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{OFFCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{OFFCHAIN}.fetch_result_file", side_effect=[None, None, {"r": 1}])
    @patch(f"{OFFCHAIN}.requests")
    async def test_on_phase_result_file_retry(
        self, mock_requests: MagicMock, _fetch: MagicMock, _sleep: AsyncMock
    ) -> None:
        """Re-polls while the file 404s report no second ``poll_answered``."""
        mock_requests.get.side_effect = _poll(*[{"task_result": RESULT_FILE_HASH}] * 3)
        events, on_phase = _recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{OFFCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{OFFCHAIN}.fetch_result_file", side_effect=[None, {"r": 1}])
    @patch(f"{OFFCHAIN}.requests")
    async def test_a_failed_re_poll_of_an_answered_id_is_not_empty(
        self, mock_requests: MagicMock, _fetch: MagicMock, _sleep: AsyncMock
    ) -> None:
        """A re-poll during a result-file retry that errors reports no ``poll_empty``."""
        answered = _poll({"task_result": RESULT_FILE_HASH})[0]
        mock_requests.get.side_effect = [
            answered,
            requests.exceptions.ConnectionError("blip"),
            answered,
        ]
        mock_requests.exceptions.RequestException = (
            requests.exceptions.RequestException
        )
        events, on_phase = _recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{OFFCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{OFFCHAIN}.requests")
    async def test_on_phase_fires_per_request_id(
        self, mock_requests: MagicMock, _sleep: AsyncMock
    ) -> None:
        """Each id reports its own polls; one answering does not silence the other."""
        mock_requests.get.side_effect = _poll(
            {"result": "a"}, {}, {"result": "b"}
        )
        events, on_phase = _recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a", "0x1b"]
        )

        assert events == [
            "poll_answered",
            "result_fetched",
            "poll_empty",
            "poll_answered",
            "result_fetched",
        ]

    @pytest.mark.anyio
    @patch(f"{OFFCHAIN}.logger", MagicMock())
    @patch(f"{OFFCHAIN}.time.time")
    @patch(f"{OFFCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{OFFCHAIN}.fetch_result_file", return_value=None)
    @patch(f"{OFFCHAIN}.requests")
    async def test_on_phase_result_file_given_up(
        self,
        mock_requests: MagicMock,
        _fetch: MagicMock,
        _sleep: AsyncMock,
        mock_time: MagicMock,
    ) -> None:
        """A file never read is reported as fetched once the wait gives up on it."""
        mock_requests.get.side_effect = _poll({"task_result": RESULT_FILE_HASH})
        mock_time.side_effect = _expiring_clock(1)
        events, on_phase = _recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{OFFCHAIN}.logger", MagicMock())
    @patch(f"{OFFCHAIN}.time.time")
    @patch(f"{OFFCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{OFFCHAIN}.requests")
    async def test_on_phase_timeout(
        self, mock_requests: MagicMock, _sleep: AsyncMock, mock_time: MagicMock
    ) -> None:
        """A wait that times out reports only empty polls."""
        mock_requests.get.side_effect = _poll({}, {})
        mock_time.side_effect = _expiring_clock(2)
        events, on_phase = _recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_empty", "poll_empty"]

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "envelope",
        [{"result": "inline"}, {"status": "failed", "error": "boom"}],
        ids=["inline", "failed-run"],
    )
    @patch(f"{OFFCHAIN}.requests")
    async def test_on_phase_inline_answer(
        self, mock_requests: MagicMock, envelope: Any
    ) -> None:
        """An answer with no result file is fetched as soon as it is seen."""
        mock_requests.get.side_effect = _poll(envelope)
        events, on_phase = _recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{OFFCHAIN}.requests")
    async def test_on_phase_error_does_not_fail_the_watch(
        self, mock_requests: MagicMock
    ) -> None:
        """A raising callback leaves the delivery as it would have been."""
        mock_requests.get.side_effect = _poll({"result": "inline"})

        def broken(event: str, at: float) -> None:
            raise RuntimeError("callback bug")

        results = await OffchainDeliveryWatcher(
            "https://m", 60.0, on_phase=broken
        ).watch(["0x1a"])

        assert results["0x1a"].data == {"result": "inline"}


class TestOnchainWatcherPhases:
    """The on-chain watcher reports each marketplace poll and each file read."""

    @pytest.mark.asyncio
    @patch(f"{ONCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{ONCHAIN}.fetch_result_file", return_value={"result": "x"})
    async def test_on_phase_onchain_events(
        self, _fetch: MagicMock, _sleep: AsyncMock
    ) -> None:
        """Empty polls, the delivering poll, then the file read, once each."""
        mech = "0x" + "1" * 40
        contract = MagicMock()
        contract.functions.mapRequestIdInfos.return_value.call.side_effect = [
            ["data", ADDRESS_ZERO],
            ["data", ADDRESS_ZERO],
            ["data", mech],
        ]
        events, on_phase = _recorder()
        watcher = OnchainDeliveryWatcher(contract, MagicMock(), 60.0, on_phase=on_phase)

        with patch.object(
            watcher,
            "_fetch_data_urls_from_mechs",
            AsyncMock(return_value={"ab": "https://gateway/ipfs/x/171"}),
        ):
            await watcher.watch(["ab"])

        assert events == ["poll_empty", "poll_empty", "poll_answered", "result_fetched"]

    @pytest.mark.asyncio
    @patch(f"{ONCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    async def test_an_id_already_delivered_reports_no_second_answer(
        self, _sleep: AsyncMock
    ) -> None:
        """Re-polling a delivered id while its sibling waits fires nothing for it."""
        mech = "0x" + "1" * 40
        contract = MagicMock()
        contract.functions.mapRequestIdInfos.return_value.call.side_effect = [
            ["data", mech],
            ["data", ADDRESS_ZERO],
            ["data", mech],
            ["data", mech],
        ]
        events, on_phase = _recorder()
        watcher = OnchainDeliveryWatcher(contract, MagicMock(), 60.0, on_phase=on_phase)

        delivered = await watcher._wait_for_marketplace_delivery(  # pylint: disable=protected-access
            ["aa", "bb"]
        )

        assert delivered == {"aa": mech, "bb": mech}
        assert events == ["poll_answered", "poll_empty", "poll_answered"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "urls, read",
        [
            ({}, {"result": "x"}),
            ({"ab": "https://gateway/ipfs/x/171"}, RuntimeError("gateway")),
        ],
        ids=["deliver-event-not-found", "read-raised"],
    )
    @patch(f"{ONCHAIN}.fetch_result_file")
    async def test_a_result_given_up_on_is_reported_fetched(
        self, fetch: MagicMock, urls: Any, read: Any
    ) -> None:
        """A delivered id whose result could not be read still closes its wait."""
        fetch.side_effect = [read]
        events, on_phase = _recorder()
        watcher = OnchainDeliveryWatcher(MagicMock(), MagicMock(), 60.0, on_phase=on_phase)

        with (
            patch.object(
                watcher,
                "_wait_for_marketplace_delivery",
                AsyncMock(return_value={"ab": "0x" + "1" * 40}),
            ),
            patch.object(watcher, "_fetch_data_urls_from_mechs", AsyncMock(return_value=urls)),
        ):
            await watcher.watch(["ab"])

        assert events == ["result_fetched"]


class TestOnchainWatcherTimeout:
    """A timed-out on-chain wait: no ``poll_answered`` or ``result_fetched`` for a pending id."""

    @pytest.mark.asyncio
    @patch(f"{ONCHAIN}.logger", MagicMock())
    @patch(f"{ONCHAIN}.time.time")
    @patch(f"{ONCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    async def test_on_phase_onchain_timeout(
        self, _sleep: AsyncMock, mock_time: MagicMock
    ) -> None:
        """Never delivered: one ``poll_empty`` per cycle and nothing else."""
        mock_time.side_effect = _expiring_clock(2)
        contract = MagicMock()
        contract.functions.mapRequestIdInfos.return_value.call.return_value = [
            "data",
            ADDRESS_ZERO,
        ]
        events, on_phase = _recorder()

        results = await OnchainDeliveryWatcher(
            contract, MagicMock(), 60.0, on_phase=on_phase
        ).watch(["ab"])

        assert results == {}
        assert events == ["poll_empty"] * 3

    @pytest.mark.asyncio
    @patch(f"{ONCHAIN}.logger", MagicMock())
    @patch(f"{ONCHAIN}.time.time")
    @patch(f"{ONCHAIN}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{ONCHAIN}.fetch_result_file", return_value={"result": "x"})
    async def test_only_the_delivered_id_is_answered_and_fetched(
        self, _fetch: MagicMock, _sleep: AsyncMock, mock_time: MagicMock
    ) -> None:
        """One id delivered, its sibling still pending at the timeout."""
        mock_time.side_effect = _expiring_clock(1)
        mech = "0x" + "1" * 40
        contract = MagicMock()
        contract.functions.mapRequestIdInfos.return_value.call.side_effect = [
            ["data", mech],
            ["data", ADDRESS_ZERO],
            ["data", mech],
            ["data", ADDRESS_ZERO],
        ]
        events, on_phase = _recorder()
        watcher = OnchainDeliveryWatcher(contract, MagicMock(), 60.0, on_phase=on_phase)

        with patch.object(
            watcher,
            "_fetch_data_urls_from_mechs",
            AsyncMock(return_value={"aa": "https://gateway/ipfs/x/170"}),
        ):
            results = await watcher.watch(["aa", "bb"])

        assert list(results) == ["aa"]
        assert events == [
            "poll_answered",
            "poll_empty",
            "poll_empty",
            "result_fetched",
        ]
