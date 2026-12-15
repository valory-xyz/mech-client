# -*- coding: utf-8 -*-
# ------------------------------------------------------------------------------
#
#   Copyright 2025-2026 Valory AG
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

"""Tests for offchain delivery watcher."""

import logging
from typing import Any, Iterator, List, Tuple
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests

from mech_client.domain.delivery import FAULT_CLIENT, FAULT_MECH, RunFailure
from mech_client.domain.delivery import offchain_watcher
from mech_client.domain.delivery.offchain_watcher import OffchainDeliveryWatcher
from tests.unit.helpers import expiring_clock, phase_recorder



class TestOffchainDeliveryWatcherInitialization:
    """Tests for OffchainDeliveryWatcher initialization."""

    def test_initialization_with_trailing_slash(self) -> None:
        """Test initialization strips trailing slash from URL."""
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com/", timeout=60.0
        )

        assert watcher.mech_offchain_url == "https://mech.example.com"
        assert (
            watcher.deliver_url
            == "https://mech.example.com/fetch_offchain_info"
        )
        assert watcher.timeout == 60.0

    def test_initialization_without_trailing_slash(self) -> None:
        """Test initialization with URL without trailing slash."""
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=30.0
        )

        assert watcher.mech_offchain_url == "https://mech.example.com"
        assert (
            watcher.deliver_url
            == "https://mech.example.com/fetch_offchain_info"
        )
        assert watcher.timeout == 30.0


class TestOffchainDeliveryWatcherWatch:
    """Tests for watch method."""

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_watch_single_request_immediate_delivery(
        self, mock_requests: MagicMock
    ) -> None:
        """Test watching single request with immediate delivery."""
        # Setup mock response
        mock_response = MagicMock()
        mock_response.json.return_value = {"data": "response_data", "result": "success"}
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Watch for delivery
        request_ids = ["0x1a"]  # Hex request ID
        results = await watcher.watch(request_ids)

        # Verify
        assert len(results) == 1
        assert "0x1a" in results
        assert results["0x1a"].data["data"] == "response_data"

        # Verify request was made with integer string
        mock_requests.get.assert_called_once()
        call_kwargs = mock_requests.get.call_args[1]
        assert call_kwargs["data"]["request_id"] == "26"  # hex 0x1a = 26

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_watch_multiple_requests_all_delivered(
        self, mock_requests: MagicMock
    ) -> None:
        """Test watching multiple requests with all delivered."""
        # Setup mock responses - different data for each request
        def mock_get_response(*args, **kwargs):
            request_id = kwargs["data"]["request_id"]
            mock_response = MagicMock()
            mock_response.json.return_value = {
                "data": f"response_for_{request_id}",
                "request_id": request_id,
            }
            mock_response.raise_for_status.return_value = None
            return mock_response

        mock_requests.get.side_effect = mock_get_response

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Watch for multiple deliveries
        request_ids = ["0xa", "0x14", "0x1e"]  # 10, 20, 30 in decimal
        results = await watcher.watch(request_ids)

        # Verify all received
        assert len(results) == 3
        assert "0xa" in results
        assert "0x14" in results
        assert "0x1e" in results
        assert results["0xa"].data["data"] == "response_for_10"
        assert results["0x14"].data["data"] == "response_for_20"
        assert results["0x1e"].data["data"] == "response_for_30"

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.asyncio.sleep")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_watch_delayed_delivery(
        self, mock_requests: MagicMock, mock_sleep: AsyncMock
    ) -> None:
        """Test watching with delayed delivery (multiple polls)."""
        # Setup mock to return None first, then data
        call_count = 0

        def mock_get_response(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            mock_response = MagicMock()

            # Return None on first call, data on second
            if call_count == 1:
                mock_response.json.return_value = None
            else:
                mock_response.json.return_value = {"data": "delayed_response"}

            mock_response.raise_for_status.return_value = None
            return mock_response

        mock_requests.get.side_effect = mock_get_response
        mock_sleep.return_value = None

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Watch for delivery
        request_ids = ["0x1"]
        results = await watcher.watch(request_ids)

        # Verify delivery received after delay
        assert len(results) == 1
        assert results["0x1"].data["data"] == "delayed_response"

        # Verify sleep was called (polling happened)
        assert mock_sleep.call_count >= 1

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.time.time")
    @patch("mech_client.domain.delivery.offchain_watcher.asyncio.sleep")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_watch_timeout_no_responses(
        self, mock_requests: MagicMock, mock_sleep: AsyncMock, mock_time: MagicMock
    ) -> None:
        """Test watching with timeout and no responses."""
        # Setup mock time to simulate timeout
        mock_time.side_effect = [0.0, 70.0, 70.0]  # Start, timeout check, logger record

        # Setup mock to always return None
        mock_response = MagicMock()
        mock_response.json.return_value = None
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response
        mock_sleep.return_value = None

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Watch for delivery
        request_ids = ["0x1"]
        results = await watcher.watch(request_ids)

        # Verify timeout with no results
        assert len(results) == 0

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.time.time")
    @patch("mech_client.domain.delivery.offchain_watcher.asyncio.sleep")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_watch_timeout_partial_responses(
        self, mock_requests: MagicMock, mock_sleep: AsyncMock, mock_time: MagicMock
    ) -> None:
        """Test watching with timeout and partial responses."""
        # Setup mock time to simulate timeout after first response
        # Extra values for progress logging calls
        mock_time.side_effect = [0.0, 10.0, 10.0, 10.0, 70.0, 70.0, 70.0]

        # Setup mock to return data for first request, None for second
        def mock_get_response(*args, **kwargs):
            request_id = kwargs["data"]["request_id"]
            mock_response = MagicMock()
            if request_id == "10":
                mock_response.json.return_value = {"data": "response_1"}
            else:
                mock_response.json.return_value = None
            mock_response.raise_for_status.return_value = None
            return mock_response

        mock_requests.get.side_effect = mock_get_response
        mock_sleep.return_value = None

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Watch for multiple deliveries
        request_ids = ["0xa", "0x14"]  # 10, 20 in decimal
        results = await watcher.watch(request_ids)

        # Verify partial results
        assert len(results) == 1
        assert "0xa" in results
        assert "0x14" not in results

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_watch_http_error_retries(
        self, mock_requests: MagicMock
    ) -> None:
        """Test watching with HTTP errors continues to retry."""
        # Setup mock to fail first, then succeed
        call_count = 0

        def mock_get_response(*args, **kwargs):
            nonlocal call_count
            call_count += 1

            if call_count == 1:
                # First call raises exception
                raise requests.exceptions.RequestException("Network error")
            else:
                # Second call succeeds
                mock_response = MagicMock()
                mock_response.json.return_value = {"data": "success_after_retry"}
                mock_response.raise_for_status.return_value = None
                return mock_response

        mock_requests.get.side_effect = mock_get_response

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Watch for delivery
        request_ids = ["0x1"]
        results = await watcher.watch(request_ids)

        # Verify delivery received after error
        assert len(results) == 1
        assert results["0x1"].data["data"] == "success_after_retry"

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_watch_empty_response_treated_as_none(
        self, mock_requests: MagicMock
    ) -> None:
        """Test watching with empty response is treated as no data."""
        # Setup mock to return empty dict
        call_count = 0

        def mock_get_response(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            mock_response = MagicMock()

            # Return empty dict first, then data
            if call_count == 1:
                mock_response.json.return_value = {}
            else:
                mock_response.json.return_value = {"data": "real_response"}

            mock_response.raise_for_status.return_value = None
            return mock_response

        mock_requests.get.side_effect = mock_get_response

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Watch for delivery
        request_ids = ["0x1"]
        results = await watcher.watch(request_ids)

        # Verify non-empty response received
        assert len(results) == 1
        assert results["0x1"].data["data"] == "real_response"

        # Verify multiple calls were made
        assert mock_requests.get.call_count >= 2


class TestOffchainDeliveryWatcherResolvesResultFile:
    """Tests for resolving the `task_result` hash to the delivered file."""

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.fetch_result_file")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_task_result_resolved_to_result_file(
        self, mock_requests: MagicMock, mock_fetch_result_file: MagicMock
    ) -> None:
        """Test the envelope's task_result hash is fetched as the result file."""
        ipfs_hash = "a" * 64
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "request_id": "26",
            "task_result": ipfs_hash,
        }
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response
        mock_fetch_result_file.return_value = {"result": '{"answer": 42}'}

        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        results = await watcher.watch(["0x1a"])

        # The result file lives under the *decimal* request id, not the hex one
        expected_url = f"https://gateway.autonolas.tech/ipfs/f01701220{ipfs_hash}/26"
        mock_fetch_result_file.assert_called_once_with(expected_url, "0x1a")
        assert results["0x1a"].url == expected_url
        assert results["0x1a"].data == {"result": '{"answer": 42}'}

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.asyncio.sleep")
    @patch("mech_client.domain.delivery.offchain_watcher.fetch_result_file")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_unreadable_result_file_is_retried(
        self,
        mock_requests: MagicMock,
        mock_fetch_result_file: MagicMock,
        mock_sleep: AsyncMock,
    ) -> None:
        """Test an unreadable file leaves the request pending so the poll retries."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "request_id": "26",
            "task_result": "b" * 64,
        }
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response
        # `fetch_result_file` returns None for every HTTP failure — this is the
        # shape a freshly pinned file takes while the gateway catches up, and
        # the case the retry exists for.
        mock_fetch_result_file.side_effect = [None, None, {"result": "the answer"}]

        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        results = await watcher.watch(["0x1a"])

        assert mock_fetch_result_file.call_count == 3
        assert results["0x1a"].data == {"result": "the answer"}
        # The URL travels with the content it was read from
        assert results["0x1a"].url is not None
        assert mock_sleep.await_count >= 1

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.logger")
    @patch("mech_client.domain.delivery.offchain_watcher.asyncio.sleep")
    @patch("mech_client.domain.delivery.offchain_watcher.fetch_result_file")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_raising_result_file_read_is_retried(
        self,
        mock_requests: MagicMock,
        mock_fetch_result_file: MagicMock,
        mock_sleep: AsyncMock,
        mock_logger: MagicMock,
    ) -> None:
        """Test an unforeseen error also leaves the request eligible for retry."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "request_id": "26",
            "task_result": "b" * 64,
        }
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response
        mock_fetch_result_file.side_effect = [
            RuntimeError("gateway exploded"),
            {"result": "the answer"},
        ]

        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        results = await watcher.watch(["0x1a"])

        assert mock_fetch_result_file.call_count == 2
        assert results["0x1a"].data == {"result": "the answer"}
        assert results["0x1a"].url is not None
        # ...and the unforeseen error was logged with its traceback
        mock_logger.exception.assert_called_once()
        assert "26" in mock_logger.exception.call_args.args[0]

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.time.time")
    @patch("mech_client.domain.delivery.offchain_watcher.asyncio.sleep")
    @patch("mech_client.domain.delivery.offchain_watcher.fetch_result_file")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_unreadable_result_file_reports_its_url_at_timeout(
        self,
        mock_requests: MagicMock,
        mock_fetch_result_file: MagicMock,
        mock_sleep: AsyncMock,
        mock_time: MagicMock,
    ) -> None:
        """Test a read failing until timeout still reports where the answer is."""
        ipfs_hash = "b" * 64
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "request_id": "26",
            "task_result": ipfs_hash,
        }
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response
        mock_fetch_result_file.return_value = None

        def clock() -> Iterator[float]:
            """Start the clock, allow one poll, then run past the budget."""
            yield 0.0  # start_time
            yield 0.0  # first timeout check — inside the budget
            while True:
                yield 999.0  # every check after — expired

        mock_time.side_effect = clock()

        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        results = await watcher.watch(["0x1a"])

        # Pins that the poll actually reached the read, so a regression that
        # short-circuits it fails here rather than as a KeyError below.
        assert mock_fetch_result_file.call_count >= 1
        assert "0x1a" in results
        # Content is unavailable, but the request is still reported with the URL
        # to fetch it by hand — the same shape the on-chain path returns.
        assert results["0x1a"].data is None
        assert (
            results["0x1a"].url
            == f"https://gateway.autonolas.tech/ipfs/f01701220{ipfs_hash}/26"
        )

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "task_result",
        ["pending", "error", "0x" + "a" * 62, "z" * 64],
        ids=["short-status", "short-error", "wrong-length-prefixed", "not-hex"],
    )
    @patch("mech_client.domain.delivery.offchain_watcher.fetch_result_file")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_non_hash_task_result_is_treated_as_inline(
        self,
        mock_requests: MagicMock,
        mock_fetch_result_file: MagicMock,
        task_result: str,
    ) -> None:
        """Test a status string in `task_result` does not become a URL to poll."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "request_id": "26",
            "task_result": task_result,
        }
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response

        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        results = await watcher.watch(["0x1a"])

        # Treated as an inline answer: no gateway read, and crucially no URL
        # that would 404 for the whole wait budget now that reads are retried.
        mock_fetch_result_file.assert_not_called()
        assert results["0x1a"].url is None
        assert results["0x1a"].data == {"request_id": "26", "task_result": task_result}

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.time.time")
    @patch("mech_client.domain.delivery.offchain_watcher.asyncio.sleep")
    @patch("mech_client.domain.delivery.offchain_watcher.fetch_result_file")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_one_readable_one_not_in_the_same_batch(
        self,
        mock_requests: MagicMock,
        mock_fetch_result_file: MagicMock,
        mock_sleep: AsyncMock,
        mock_time: MagicMock,
    ) -> None:
        """Test a batch where one file reads and the other never does."""
        readable_hash = "a" * 64
        stuck_hash = "b" * 64

        def envelope(_url: str, **kwargs: Any) -> MagicMock:
            """Answer each request with its own delivery hash."""
            request_id = str(kwargs["data"]["request_id"])
            response = MagicMock()
            response.raise_for_status.return_value = None
            response.json.return_value = {
                "request_id": request_id,
                "task_result": readable_hash if request_id == "10" else stuck_hash,
            }
            return response

        mock_requests.get.side_effect = envelope
        mock_requests.exceptions.RequestException = requests.exceptions.RequestException
        mock_fetch_result_file.side_effect = (
            lambda url, _rid: {"result": "the answer"} if readable_hash in url else None
        )

        def clock() -> Iterator[float]:
            """Allow one poll of both requests, then expire the budget."""
            yield 0.0  # start_time
            yield 0.0  # first timeout check — inside the budget
            while True:
                yield 999.0  # every check after — expired

        mock_time.side_effect = clock()

        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        results = await watcher.watch(["0xa", "0x14"])

        # The readable one keeps the content it actually read; the backfill must
        # not overwrite it while filling in the one that stayed unreadable.
        assert results["0xa"].data == {"result": "the answer"}
        assert readable_hash in str(results["0xa"].url)
        assert results["0x14"].data is None
        assert stuck_hash in str(results["0x14"].url)

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.fetch_result_file")
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_inline_response_passed_through(
        self, mock_requests: MagicMock, mock_fetch_result_file: MagicMock
    ) -> None:
        """Test a response without task_result is returned as-is."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"result": "inline answer"}
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response

        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        results = await watcher.watch(["0x1a"])

        mock_fetch_result_file.assert_not_called()
        assert results["0x1a"].data == {"result": "inline answer"}
        assert results["0x1a"].url is None


class TestOffchainDeliveryWatcherFetchData:
    """Tests for _fetch_offchain_data method."""

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_fetch_offchain_data_success(
        self, mock_requests: MagicMock
    ) -> None:
        """Test successful data fetch."""
        # Setup mock response
        mock_response = MagicMock()
        mock_response.json.return_value = {"data": "test_data", "status": "delivered"}
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Fetch data
        data = await watcher._fetch_offchain_data("123")  # pylint: disable=protected-access

        # Verify
        assert data is not None
        assert data["data"] == "test_data"
        assert data["status"] == "delivered"

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests")
    async def test_fetch_offchain_data_empty_response(
        self, mock_requests: MagicMock
    ) -> None:
        """Test fetch with empty response returns None."""
        # Setup mock response with empty dict
        mock_response = MagicMock()
        mock_response.json.return_value = {}
        mock_response.raise_for_status.return_value = None
        mock_requests.get.return_value = mock_response

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Fetch data
        data = await watcher._fetch_offchain_data("123")  # pylint: disable=protected-access

        # Verify None returned
        assert data is None

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests.get")
    async def test_fetch_offchain_data_http_error(
        self, mock_get: MagicMock
    ) -> None:
        """Test fetch with HTTP error reports a failed poll."""
        # Setup mock response that raises on raise_for_status()
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError(
            "404 Not Found"
        )
        mock_get.return_value = mock_response

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Fetch data
        data = await watcher._fetch_offchain_data("123")  # pylint: disable=protected-access

        assert data == offchain_watcher._PollFailed("HTTPError: 404 Not Found")  # pylint: disable=protected-access

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests.get")
    async def test_fetch_offchain_data_timeout(
        self, mock_get: MagicMock
    ) -> None:
        """Test fetch with timeout reports a failed poll."""
        # Setup mock to raise timeout on get
        mock_get.side_effect = requests.exceptions.Timeout("Request timeout")

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Fetch data
        data = await watcher._fetch_offchain_data("123")  # pylint: disable=protected-access

        assert data == offchain_watcher._PollFailed("Timeout: Request timeout")  # pylint: disable=protected-access

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests.get")
    async def test_fetch_offchain_data_connection_error(
        self, mock_get: MagicMock
    ) -> None:
        """Test fetch with connection error reports a failed poll."""
        # Setup mock to raise connection error
        mock_get.side_effect = requests.exceptions.ConnectionError(
            "Connection refused"
        )

        # Create watcher
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        # Fetch data
        data = await watcher._fetch_offchain_data("123")  # pylint: disable=protected-access

        assert data == offchain_watcher._PollFailed("ConnectionError: Connection refused")  # pylint: disable=protected-access

    @pytest.mark.anyio
    @patch("mech_client.domain.delivery.offchain_watcher.requests.get")
    async def test_a_failed_poll_carries_its_cause_redacted(
        self, mock_get: MagicMock
    ) -> None:
        """A failed poll's cause has no URL path or key."""
        mock_get.side_effect = requests.exceptions.ConnectionError(
            "refused: https://mech.example.com/fetch_offchain_info?key=secret"
        )
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="https://mech.example.com", timeout=60.0
        )

        data = await watcher._fetch_offchain_data("123")  # pylint: disable=protected-access

        assert data == offchain_watcher._PollFailed(  # pylint: disable=protected-access
            "ConnectionError: refused: https://mech.example.com/..."
        )


WATCHER = "mech_client.domain.delivery.offchain_watcher"
RESULT_FILE_HASH = "a" * 64
CHARGE = 120


def _envelope_response(envelope: Any) -> MagicMock:
    """A ``fetch_offchain_info`` response whose JSON body is ``envelope``.

    :param envelope: the body the mech answers with
    :return: a mock response
    """
    response = MagicMock()
    response.json.return_value = envelope
    response.raise_for_status.return_value = None
    return response


class TestOffchainDeliveryWatcherReportsCharge:
    """The envelope's ``delivery_rate`` is what the mech charged; it travels with the result."""

    @pytest.mark.anyio
    @patch(f"{WATCHER}.requests")
    async def test_inline_answer_carries_the_charge(self, mock_requests: MagicMock) -> None:
        """A mech answering inline reports its charge next to the answer."""
        envelope = {"request_id": "26", "result": "the answer", "delivery_rate": CHARGE}
        mock_requests.get.return_value = _envelope_response(envelope)

        results = await OffchainDeliveryWatcher("https://mech.example.com", 60.0).watch(["0x1a"])

        assert results["0x1a"].actual_delivery_rate == CHARGE
        assert results["0x1a"].data == envelope

    @pytest.mark.anyio
    @patch(f"{WATCHER}.fetch_result_file")
    @patch(f"{WATCHER}.requests")
    async def test_result_file_answer_carries_the_charge(
        self, mock_requests: MagicMock, mock_fetch_result_file: MagicMock
    ) -> None:
        """The charge comes from the envelope even though the answer is read from a file."""
        mock_requests.get.return_value = _envelope_response(
            {"request_id": "26", "task_result": RESULT_FILE_HASH, "delivery_rate": str(CHARGE)}
        )
        mock_fetch_result_file.return_value = {"result": "the answer"}

        results = await OffchainDeliveryWatcher("https://mech.example.com", 60.0).watch(["0x1a"])

        assert results["0x1a"].actual_delivery_rate == CHARGE
        assert results["0x1a"].data == {"result": "the answer"}
        assert results["0x1a"].url is not None

    @pytest.mark.anyio
    @patch(f"{WATCHER}.logger")
    @patch(f"{WATCHER}.requests")
    async def test_a_mech_that_reports_no_charge_gives_none(
        self, mock_requests: MagicMock, mock_logger: MagicMock
    ) -> None:
        """An envelope without the field is a mech that does not report charges, not an error."""
        mock_requests.get.return_value = _envelope_response({"request_id": "26", "result": "x"})

        results = await OffchainDeliveryWatcher("https://mech.example.com", 60.0).watch(["0x1a"])

        assert results["0x1a"].actual_delivery_rate is None
        mock_logger.warning.assert_not_called()

    @pytest.mark.anyio
    @pytest.mark.parametrize("charged", ["abc", "", None, 1.5, True, -1, [CHARGE], {"wei": CHARGE}])
    @patch(f"{WATCHER}.logger")
    @patch(f"{WATCHER}.requests")
    async def test_an_unusable_charge_is_unknown_and_logged(
        self, mock_requests: MagicMock, mock_logger: MagicMock, charged: Any
    ) -> None:
        """A charge that is not a non-negative integer is reported as unknown, with a warning."""
        mock_requests.get.return_value = _envelope_response(
            {"request_id": "26", "result": "x", "delivery_rate": charged}
        )

        results = await OffchainDeliveryWatcher("https://mech.example.com", 60.0).watch(["0x1a"])

        assert results["0x1a"].actual_delivery_rate is None
        assert results["0x1a"].data is not None
        mock_logger.warning.assert_called_once()
        assert "26" in mock_logger.warning.call_args.args

    @pytest.mark.anyio
    @patch(f"{WATCHER}.time.time")
    @patch(f"{WATCHER}.asyncio.sleep")
    @patch(f"{WATCHER}.fetch_result_file")
    @patch(f"{WATCHER}.requests")
    async def test_an_unreadable_file_still_reports_the_charge(
        self,
        mock_requests: MagicMock,
        mock_fetch_result_file: MagicMock,
        mock_sleep: AsyncMock,
        mock_time: MagicMock,
    ) -> None:
        """The charge was settled whether or not the file can be read, so it is reported either way."""
        mock_requests.get.return_value = _envelope_response(
            {"request_id": "26", "task_result": RESULT_FILE_HASH, "delivery_rate": CHARGE}
        )
        mock_fetch_result_file.return_value = None

        def clock() -> Iterator[float]:
            """Start the clock, allow one poll, then run past the budget."""
            yield 0.0
            yield 0.0
            while True:
                yield 999.0

        mock_time.side_effect = clock()

        results = await OffchainDeliveryWatcher("https://mech.example.com", 60.0).watch(["0x1a"])

        assert results["0x1a"].data is None
        assert results["0x1a"].url is not None
        assert results["0x1a"].actual_delivery_rate == CHARGE


FAILED_ERROR = "ValueError: Tool nope is not supported."


class TestOffchainDeliveryWatcherReportsFailedRuns:
    """A ``failed`` envelope is a finished, charged run: its error, fault and charge are kept."""

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("fault", "expected_fault"),
        [
            (FAULT_CLIENT, FAULT_CLIENT),
            (FAULT_MECH, FAULT_MECH),
            ("nobody", None),
            (None, None),
        ],
    )
    @patch(f"{WATCHER}.fetch_result_file")
    @patch(f"{WATCHER}.requests")
    async def test_a_failed_run_is_delivered_with_its_failure(
        self,
        mock_requests: MagicMock,
        mock_fetch_result_file: MagicMock,
        fault: Any,
        expected_fault: Any,
    ) -> None:
        """One poll finishes it; no result file is read."""
        envelope = {
            "status": "failed",
            "error": FAILED_ERROR,
            "fault": fault,
            "delivery_rate": CHARGE,
            "task_result": RESULT_FILE_HASH,
        }
        mock_requests.get.return_value = _envelope_response(envelope)

        results = await OffchainDeliveryWatcher("https://mech.example.com", 60.0).watch(["0x1a"])

        assert results["0x1a"].failure == RunFailure(error=FAILED_ERROR, fault=expected_fault)
        assert results["0x1a"].actual_delivery_rate == CHARGE
        assert results["0x1a"].url is None
        mock_requests.get.assert_called_once()
        mock_fetch_result_file.assert_not_called()

    @pytest.mark.anyio
    @patch(f"{WATCHER}.requests")
    async def test_a_failed_run_without_an_error_is_still_a_failure(
        self, mock_requests: MagicMock
    ) -> None:
        """A missing error message does not turn the envelope into an answer."""
        mock_requests.get.return_value = _envelope_response(
            {"status": "failed", "fault": FAULT_MECH}
        )

        results = await OffchainDeliveryWatcher("https://mech.example.com", 60.0).watch(["0x1a"])

        assert results["0x1a"].failure == RunFailure(error="failed", fault=FAULT_MECH)
        assert results["0x1a"].actual_delivery_rate is None

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "envelope",
        [
            {"status": "rejected", "reason": "bad prompt"},
            {"status": "ok", "result": "the answer", "delivery_rate": CHARGE},
            {"result": "the answer"},
        ],
    )
    @patch(f"{WATCHER}.requests")
    async def test_other_envelopes_carry_no_failure(
        self, mock_requests: MagicMock, envelope: Any
    ) -> None:
        """A refusal or an answer is delivered inline as before, with no failure."""
        mock_requests.get.return_value = _envelope_response(envelope)

        results = await OffchainDeliveryWatcher("https://mech.example.com", 60.0).watch(["0x1a"])

        assert results["0x1a"].failure is None
        assert results["0x1a"].data == envelope


def _poll(*bodies: Any) -> List[MagicMock]:
    """One ``fetch_offchain_info`` response per body, in order."""
    return [_envelope_response(body) for body in bodies]


def _failed_poll_logs(logger: MagicMock) -> List[Tuple[int, str]]:
    """The ``(level, message)`` of each failed-poll line logged through ``logger.log``."""
    return [
        (level, fmt % tuple(args))
        for (level, fmt, *args), _ in logger.log.call_args_list
        if fmt.startswith("Delivery poll")
    ]


class TestOffchainWatcherPhases:
    """The off-chain watcher reports each poll and the result-file read."""

    @pytest.mark.anyio
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.fetch_result_file", return_value={"result": "x"})
    @patch(f"{WATCHER}.requests")
    async def test_on_phase_polls_then_answer(
        self, mock_requests: MagicMock, _fetch: MagicMock, _sleep: AsyncMock
    ) -> None:
        """Empty polls, the answering poll, then the file read."""
        mock_requests.get.side_effect = _poll(
            {}, {}, {"task_result": RESULT_FILE_HASH}
        )
        events, on_phase = phase_recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_empty", "poll_empty", "poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.fetch_result_file", return_value={"result": "x"})
    @patch(f"{WATCHER}.requests")
    async def test_on_phase_first_poll_answers(
        self, mock_requests: MagicMock, _fetch: MagicMock
    ) -> None:
        """An answer on the first poll has no ``poll_empty`` before it."""
        mock_requests.get.side_effect = _poll({"task_result": RESULT_FILE_HASH})
        events, on_phase = phase_recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.fetch_result_file", side_effect=[None, None, {"r": 1}])
    @patch(f"{WATCHER}.requests")
    async def test_on_phase_result_file_retry(
        self, mock_requests: MagicMock, _fetch: MagicMock, _sleep: AsyncMock
    ) -> None:
        """Re-polls while the file 404s report no second ``poll_answered``."""
        mock_requests.get.side_effect = _poll(*[{"task_result": RESULT_FILE_HASH}] * 3)
        events, on_phase = phase_recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.fetch_result_file", side_effect=[None, {"r": 1}])
    @patch(f"{WATCHER}.requests")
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
        events, on_phase = phase_recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.requests")
    async def test_on_phase_fires_per_request_id(
        self, mock_requests: MagicMock, _sleep: AsyncMock
    ) -> None:
        """Each id reports its own polls; one answering does not silence the other."""
        mock_requests.get.side_effect = _poll(
            {"result": "a"}, {}, {"result": "b"}
        )
        events, on_phase = phase_recorder()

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
    @patch(f"{WATCHER}.logger", MagicMock())
    @patch(f"{WATCHER}.time.time")
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.fetch_result_file", return_value=None)
    @patch(f"{WATCHER}.requests")
    async def test_on_phase_result_file_given_up(
        self,
        mock_requests: MagicMock,
        _fetch: MagicMock,
        _sleep: AsyncMock,
        mock_time: MagicMock,
    ) -> None:
        """A file never read is reported as fetched once the wait gives up on it."""
        mock_requests.get.side_effect = _poll({"task_result": RESULT_FILE_HASH})
        mock_time.side_effect = expiring_clock(1)
        events, on_phase = phase_recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.logger", MagicMock())
    @patch(f"{WATCHER}.time.time")
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.requests")
    async def test_on_phase_timeout(
        self, mock_requests: MagicMock, _sleep: AsyncMock, mock_time: MagicMock
    ) -> None:
        """A wait that times out reports only empty polls."""
        mock_requests.get.side_effect = _poll({}, {})
        mock_time.side_effect = expiring_clock(2)
        events, on_phase = phase_recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_empty", "poll_empty"]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.fetch_result_file", return_value={"result": "x"})
    @patch(f"{WATCHER}.requests")
    async def test_a_request_s_first_failed_poll_logs_at_info(
        self,
        mock_requests: MagicMock,
        _fetch: MagicMock,
        _sleep: AsyncMock,
    ) -> None:
        """Each request's first failed poll in a watch is at info, the rest at debug."""
        refused = requests.exceptions.ConnectionError(
            "refused: https://m/fetch_offchain_info?key=secret"
        )
        answer = {"task_result": RESULT_FILE_HASH}
        # cycle 1: both fail; cycle 2: both fail; cycle 3: both answer
        mock_requests.get.side_effect = [refused] * 4 + _poll(answer, answer)
        mock_requests.exceptions.RequestException = (
            requests.exceptions.RequestException
        )
        with patch.object(offchain_watcher, "logger") as logger:
            await OffchainDeliveryWatcher("https://m", 60.0).watch(["0x1a", "0x1b"])

        failed = _failed_poll_logs(logger)
        cause = "ConnectionError: refused: https://m/..."
        assert failed == [
            (logging.INFO, f"Delivery poll for request 26 failed: {cause}"),
            (logging.INFO, f"Delivery poll for request 27 failed: {cause}"),
            (logging.DEBUG, f"Delivery poll for request 26 failed: {cause}"),
            (logging.DEBUG, f"Delivery poll for request 27 failed: {cause}"),
        ]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.fetch_result_file", return_value={"result": "x"})
    @patch(f"{WATCHER}.requests")
    async def test_each_watch_logs_a_request_s_first_failed_poll_at_info(
        self,
        mock_requests: MagicMock,
        _fetch: MagicMock,
        _sleep: AsyncMock,
    ) -> None:
        """A second watch on the same watcher logs its first failure at info again."""
        refused = requests.exceptions.ConnectionError("refused")
        answer = {"task_result": RESULT_FILE_HASH}
        mock_requests.get.side_effect = [refused, *_poll(answer)] * 2
        mock_requests.exceptions.RequestException = (
            requests.exceptions.RequestException
        )
        watcher = OffchainDeliveryWatcher("https://m", 60.0)
        with patch.object(offchain_watcher, "logger") as logger:
            await watcher.watch(["0x1a"])
            await watcher.watch(["0x1a"])

        failed = _failed_poll_logs(logger)
        message = "Delivery poll for request 26 failed: ConnectionError: refused"
        assert failed == [(logging.INFO, message), (logging.INFO, message)]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.fetch_result_file", return_value={"result": "x"})
    @patch(f"{WATCHER}.requests")
    async def test_a_failed_poll_is_not_reported_empty(
        self, mock_requests: MagicMock, _fetch: MagicMock, _sleep: AsyncMock
    ) -> None:
        """A poll whose request failed reports nothing; the next one still answers."""
        mock_requests.get.side_effect = [
            *_poll({}),
            requests.exceptions.ConnectionError("refused"),
            *_poll({"task_result": RESULT_FILE_HASH}),
        ]
        mock_requests.exceptions.RequestException = (
            requests.exceptions.RequestException
        )
        events, on_phase = phase_recorder()

        results = await OffchainDeliveryWatcher(
            "https://m", 60.0, on_phase=on_phase
        ).watch(["0x1a"])

        assert results["0x1a"].data == {"result": "x"}
        assert events == ["poll_empty", "poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "envelope",
        [{"result": "inline"}, {"status": "failed", "error": "boom"}],
        ids=["inline", "failed-run"],
    )
    @patch(f"{WATCHER}.requests")
    async def test_on_phase_inline_answer(
        self, mock_requests: MagicMock, envelope: Any
    ) -> None:
        """An answer with no result file is fetched as soon as it is seen."""
        mock_requests.get.side_effect = _poll(envelope)
        events, on_phase = phase_recorder()

        await OffchainDeliveryWatcher("https://m", 60.0, on_phase=on_phase).watch(
            ["0x1a"]
        )

        assert events == ["poll_answered", "result_fetched"]

    @pytest.mark.anyio
    @patch(f"{WATCHER}.time.time")
    @patch(f"{WATCHER}.asyncio.sleep", new_callable=AsyncMock)
    @patch(f"{WATCHER}.requests")
    async def test_on_phase_error_does_not_fail_the_watch(
        self, mock_requests: MagicMock, _sleep: AsyncMock, mock_time: MagicMock
    ) -> None:
        """A raising callback leaves the delivery as it would have been."""
        mock_requests.get.side_effect = _poll({"result": "inline"})
        mock_time.side_effect = expiring_clock(1)

        def broken(event: str, at: float) -> None:
            raise RuntimeError("callback bug")

        results = await OffchainDeliveryWatcher(
            "https://m", 60.0, on_phase=broken
        ).watch(["0x1a"])

        assert results["0x1a"].data == {"result": "inline"}
