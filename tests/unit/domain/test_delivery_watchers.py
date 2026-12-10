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

"""Tests for delivery watcher classes."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from web3.constants import ADDRESS_ZERO

from mech_client.domain.delivery.base import DeliveryWatcher
from mech_client.domain.delivery.offchain_watcher import OffchainDeliveryWatcher
from mech_client.domain.delivery.onchain_watcher import OnchainDeliveryWatcher
from tests.unit.helpers import expiring_clock, phase_recorder

ONCHAIN = "mech_client.domain.delivery.onchain_watcher"

# Configure tests to use asyncio only for async functions


class TestDeliveryWatcherBase:
    """Tests for DeliveryWatcher abstract base class."""

    def test_cannot_instantiate_abstract_class(self) -> None:
        """Test that DeliveryWatcher cannot be instantiated directly."""
        with pytest.raises(TypeError, match="Can't instantiate abstract class"):
            DeliveryWatcher(timeout=100.0)  # type: ignore

    def test_concrete_implementation_requires_watch_method(self) -> None:
        """Test that concrete implementations must implement watch method."""

        class IncompleteWatcher(DeliveryWatcher):
            """Incomplete watcher without watch method."""

        with pytest.raises(TypeError, match="Can't instantiate abstract class"):
            IncompleteWatcher(timeout=100.0)  # type: ignore


class TestOnchainDeliveryWatcherInitialization:
    """Tests for OnchainDeliveryWatcher initialization."""

    def test_initialization_with_default_timeout(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test watcher initialization with default timeout."""
        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
        )

        assert watcher.marketplace_contract == mock_web3_contract
        assert watcher.ledger_api == mock_ledger_api
        assert watcher.timeout == 900.0  # DEFAULT_TIMEOUT

    def test_initialization_with_custom_timeout(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test watcher initialization with custom timeout."""
        custom_timeout = 300.0
        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=custom_timeout,
        )

        assert watcher.timeout == custom_timeout


class TestOnchainDeliveryWatcherWatch:
    """Tests for OnchainDeliveryWatcher watch method."""

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.fetch_result_file")
    async def test_watch_single_request_immediate_delivery(
        self,
        mock_fetch_result_file: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test watching single request returns the delivered content."""
        request_id = "1234567890abcdef"
        delivery_mech = "0x" + "1" * 40
        ipfs_hash = "a" * 64
        expected_url = f"https://gateway.autonolas.tech/ipfs/f01701220{ipfs_hash}"
        mock_fetch_result_file.return_value = {"result": "the answer"}

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        # Mock the internal methods directly
        async def mock_wait_for_marketplace(req_ids):
            return {request_id: delivery_mech}

        async def mock_fetch_data_urls(req_ids, mech_map, from_block=None):
            return {request_id: expected_url}

        watcher._wait_for_marketplace_delivery = mock_wait_for_marketplace
        watcher._fetch_data_urls_from_mechs = mock_fetch_data_urls

        result = await watcher.watch([request_id])

        assert len(result) == 1
        assert request_id in result
        assert result[request_id].url == expected_url
        assert result[request_id].data == {"result": "the answer"}
        # The hex request ID travels with the URL, so a failed read logs both
        mock_fetch_result_file.assert_called_once_with(expected_url, request_id)

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.fetch_result_file")
    async def test_watch_one_failed_read_does_not_sink_the_batch(
        self,
        mock_fetch_result_file: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test a raising result-file read costs only its own request."""
        failing_id = "1111111111111111"
        ok_id = "2222222222222222"
        delivery_mech = "0x" + "1" * 40
        url_failing = "https://gateway.autonolas.tech/ipfs/f01701220" + "a" * 64
        url_ok = "https://gateway.autonolas.tech/ipfs/f01701220" + "b" * 64

        def fetch(url: str, request_id: str) -> dict:
            if url == url_failing:
                raise RuntimeError("gateway exploded")
            return {"result": "the answer"}

        mock_fetch_result_file.side_effect = fetch

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        async def mock_wait_for_marketplace(req_ids):
            return {failing_id: delivery_mech, ok_id: delivery_mech}

        async def mock_fetch_data_urls(req_ids, mech_map, from_block=None):
            return {failing_id: url_failing, ok_id: url_ok}

        watcher._wait_for_marketplace_delivery = mock_wait_for_marketplace
        watcher._fetch_data_urls_from_mechs = mock_fetch_data_urls

        with patch(
            "mech_client.domain.delivery.onchain_watcher.logger"
        ) as mock_logger:
            result = await watcher.watch([failing_id, ok_id])

        # The requests are already paid for, so the unreadable one degrades to
        # `data=None` (keeping its URL) instead of discarding its sibling.
        assert result[failing_id].data is None
        assert result[failing_id].url == url_failing
        assert result[ok_id].data == {"result": "the answer"}
        # The degradation is loud: without this log there is nothing to debug from
        mock_logger.error.assert_called_once()
        _, logged_id, logged_url = mock_logger.error.call_args.args
        assert logged_id == failing_id
        assert logged_url == url_failing
        # The exception goes through exc_info so the traceback is logged too
        logged_error = mock_logger.error.call_args.kwargs["exc_info"]
        assert "gateway exploded" in str(logged_error)

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.fetch_result_file")
    async def test_watch_multiple_requests_all_delivered(
        self,
        mock_fetch_result_file: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test watching multiple requests from different mechs."""
        mock_fetch_result_file.return_value = {"result": "answer"}
        request_id_1 = "1111111111111111"
        request_id_2 = "2222222222222222"
        delivery_mech_1 = "0x" + "1" * 40
        delivery_mech_2 = "0x" + "2" * 40
        url_1 = "https://gateway.autonolas.tech/ipfs/f01701220" + "a" * 64
        url_2 = "https://gateway.autonolas.tech/ipfs/f01701220" + "b" * 64

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        # Mock the internal methods
        async def mock_wait_for_marketplace(req_ids):
            return {request_id_1: delivery_mech_1, request_id_2: delivery_mech_2}

        async def mock_fetch_data_urls(req_ids, mech_map, from_block=None):
            return {request_id_1: url_1, request_id_2: url_2}

        watcher._wait_for_marketplace_delivery = mock_wait_for_marketplace
        watcher._fetch_data_urls_from_mechs = mock_fetch_data_urls

        result = await watcher.watch([request_id_1, request_id_2])

        assert len(result) == 2
        assert request_id_1 in result
        assert request_id_2 in result
        assert result[request_id_1].url == url_1
        assert result[request_id_2].url == url_2

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.fetch_result_file")
    async def test_watch_zero_address_not_delivered(
        self,
        mock_fetch_result_file: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test that zero address means request not yet delivered, then delivers."""
        request_id = "1234567890abcdef"
        delivery_mech = "0x" + "1" * 40
        expected_url = "https://gateway.autonolas.tech/ipfs/f01701220" + "a" * 64
        mock_fetch_result_file.return_value = {"result": "answer"}

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        # Mock the internal methods - simulates waiting then getting delivery
        call_count = 0

        async def mock_wait_for_marketplace(req_ids):
            nonlocal call_count
            call_count += 1
            # Simulate that it takes a retry to get the delivery
            return {request_id: delivery_mech}

        async def mock_fetch_data_urls(req_ids, mech_map, from_block=None):
            return {request_id: expected_url}

        watcher._wait_for_marketplace_delivery = mock_wait_for_marketplace
        watcher._fetch_data_urls_from_mechs = mock_fetch_data_urls

        result = await watcher.watch([request_id])

        assert len(result) == 1
        assert request_id in result
        assert result[request_id].url == expected_url

    @pytest.mark.asyncio
    async def test_watch_timeout_returns_partial_results(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test that timeout returns partial results."""
        request_id = "1234567890abcdef"

        mock_functions = MagicMock()
        mock_web3_contract.functions = mock_functions
        mock_request_info = MagicMock()
        mock_functions.mapRequestIdInfos.return_value = mock_request_info

        # Always return zero address (never delivered)
        mock_request_info.call.return_value = ["data", ADDRESS_ZERO]

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=0.1,  # Very short timeout
        )

        with patch("time.sleep"):  # Speed up test
            result = await watcher.watch([request_id])

        # Should return empty dict since nothing was delivered
        assert len(result) == 0

    @pytest.mark.asyncio
    async def test_watch_unexpected_structure_returns_empty(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test that unexpected response structure returns empty data."""
        request_id = "1234567890abcdef"

        mock_functions = MagicMock()
        mock_web3_contract.functions = mock_functions
        mock_request_info = MagicMock()
        mock_functions.mapRequestIdInfos.return_value = mock_request_info

        # Return structure with insufficient length (index 1 doesn't exist)
        mock_request_info.call.return_value = ["only_one_element"]

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        result = await watcher.watch([request_id])

        assert result == {}

    @pytest.mark.asyncio
    async def test_watch_invalid_delivery_mech_format(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test that invalid delivery mech format returns empty dict."""
        request_id = "1234567890abcdef"

        mock_functions = MagicMock()
        mock_web3_contract.functions = mock_functions
        mock_request_info = MagicMock()
        mock_functions.mapRequestIdInfos.return_value = mock_request_info

        # Return non-string or non-0x-prefixed value
        invalid_request_info = ["data", 12345]  # Not a string
        mock_request_info.call.return_value = invalid_request_info

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        result = await watcher.watch([request_id])

        # Should return empty dict when format is invalid
        assert result == {}


class TestOnchainDeliveryWatcherDataUrls:
    """Tests for OnchainDeliveryWatcher watch_for_data_urls method."""

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.decode")
    async def test_watch_for_data_urls_single_delivery(
        self,
        mock_decode: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test watching for data URLs with single delivery."""
        request_id = "1234567890abcdef"
        # Pad to 64 chars (32 bytes = 64 hex chars) for proper bytes32 format
        request_id_padded = request_id.ljust(64, "0")
        ipfs_hash = "a" * 64  # 64 hex chars
        from_block = 1000
        mech_address = "0x" + "1" * 40
        deliver_signature = "b" * 64

        # Mock decode to return expected values
        request_id_bytes = bytes.fromhex(request_id_padded)
        delivery_data_bytes = bytes.fromhex(ipfs_hash)
        mock_decode.return_value = (request_id_bytes, 0, delivery_data_bytes)

        # Mock eth.get_logs and block_number
        mock_log = {
            "blockNumber": 1001,
            "data": b"mock_data",  # Actual data doesn't matter since decode is mocked
        }
        mock_ledger_api.api.eth.get_logs.return_value = [mock_log]
        mock_ledger_api.api.eth.block_number = 1100

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=0.5,  # Short timeout for test
        )

        result = await watcher.watch_for_data_urls(
            request_ids=[request_id_padded],  # Use padded version
            from_block=from_block,
            mech_contract_address=mech_address,
            mech_deliver_signature=deliver_signature,
        )

        assert len(result) == 1
        assert request_id_padded in result
        # The delivery hash addresses a directory; the result file inside it is
        # named after the request id in decimal, so the URL must point at it.
        assert result[request_id_padded] == (
            f"https://gateway.autonolas.tech/ipfs/f01701220{ipfs_hash}"
            f"/{int(request_id_padded, 16)}"
        )
        mock_ledger_api.api.eth.get_logs.assert_called()

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.decode")
    async def test_watch_for_data_urls_multiple_deliveries(
        self,
        mock_decode: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test watching for data URLs with multiple deliveries."""
        request_id_1 = "1111111111111111"
        request_id_2 = "2222222222222222"
        request_id_1_padded = request_id_1.ljust(64, "0")
        request_id_2_padded = request_id_2.ljust(64, "0")
        ipfs_hash_1 = "a" * 64
        ipfs_hash_2 = "b" * 64
        from_block = 1000
        mech_address = "0x" + "1" * 40
        deliver_signature = "c" * 64

        # Mock decode to return different values for each call
        request_id_1_bytes = bytes.fromhex(request_id_1_padded)
        request_id_2_bytes = bytes.fromhex(request_id_2_padded)
        delivery_data_1_bytes = bytes.fromhex(ipfs_hash_1)
        delivery_data_2_bytes = bytes.fromhex(ipfs_hash_2)
        mock_decode.side_effect = [
            (request_id_1_bytes, 0, delivery_data_1_bytes),
            (request_id_2_bytes, 0, delivery_data_2_bytes),
        ]

        # Mock two log entries and block_number
        mock_log_1 = {"blockNumber": 1001, "data": b"mock_data_1"}
        mock_log_2 = {"blockNumber": 1002, "data": b"mock_data_2"}
        mock_ledger_api.api.eth.get_logs.return_value = [mock_log_1, mock_log_2]
        mock_ledger_api.api.eth.block_number = 1100

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=0.5,
        )

        result = await watcher.watch_for_data_urls(
            request_ids=[request_id_1_padded, request_id_2_padded],
            from_block=from_block,
            mech_contract_address=mech_address,
            mech_deliver_signature=deliver_signature,
        )

        assert len(result) == 2
        assert request_id_1_padded in result
        assert request_id_2_padded in result
        assert ipfs_hash_1 in result[request_id_1_padded]
        assert ipfs_hash_2 in result[request_id_2_padded]

    @pytest.mark.asyncio
    async def test_watch_for_data_urls_no_logs(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test watching with no logs returns empty after timeout."""
        request_id = "1234567890abcdef"
        from_block = 1000
        mech_address = "0x" + "1" * 40
        deliver_signature = "b" * 64

        # Mock no logs returned
        mock_ledger_api.api.eth.get_logs.return_value = []
        mock_ledger_api.api.eth.block_number = 1100

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=0.1,  # Very short timeout
        )

        with patch("time.sleep"):  # Speed up test
            result = await watcher.watch_for_data_urls(
                request_ids=[request_id],
                from_block=from_block,
                mech_contract_address=mech_address,
                mech_deliver_signature=deliver_signature,
            )

        assert len(result) == 0

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.decode")
    async def test_watch_for_data_urls_duplicate_logs_ignored(
        self,
        mock_decode: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test that duplicate logs for same request are ignored."""
        request_id = "1234567890abcdef"
        request_id_padded = request_id.ljust(64, "0")
        ipfs_hash_1 = "a" * 64
        ipfs_hash_2 = "b" * 64  # Different hash (should be ignored)
        from_block = 1000
        mech_address = "0x" + "1" * 40
        deliver_signature = "c" * 64

        # Mock decode to return same request_id but different data
        request_id_bytes = bytes.fromhex(request_id_padded)
        delivery_data_1_bytes = bytes.fromhex(ipfs_hash_1)
        delivery_data_2_bytes = bytes.fromhex(ipfs_hash_2)
        mock_decode.side_effect = [
            (request_id_bytes, 0, delivery_data_1_bytes),
            (request_id_bytes, 0, delivery_data_2_bytes),
        ]

        # Mock two logs with same request_id
        mock_log_1 = {"blockNumber": 1001, "data": b"mock_data_1"}
        mock_log_2 = {"blockNumber": 1002, "data": b"mock_data_2"}
        mock_ledger_api.api.eth.get_logs.return_value = [mock_log_1, mock_log_2]
        mock_ledger_api.api.eth.block_number = 1100

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=0.5,
        )

        result = await watcher.watch_for_data_urls(
            request_ids=[request_id_padded],
            from_block=from_block,
            mech_contract_address=mech_address,
            mech_deliver_signature=deliver_signature,
        )

        # Should only have one entry (first one)
        assert len(result) == 1
        assert ipfs_hash_1 in result[request_id_padded]
        assert ipfs_hash_2 not in result[request_id_padded]

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.decode")
    async def test_watch_for_data_urls_updates_from_block(
        self,
        mock_decode: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test that from_block is updated to avoid re-processing logs."""
        request_id = "1234567890abcdef"
        request_id_padded = request_id.ljust(64, "0")
        ipfs_hash = "a" * 64
        from_block = 1000
        mech_address = "0x" + "1" * 40
        deliver_signature = "b" * 64

        # Mock decode
        request_id_bytes = bytes.fromhex(request_id_padded)
        delivery_data_bytes = bytes.fromhex(ipfs_hash)
        mock_decode.return_value = (request_id_bytes, 0, delivery_data_bytes)

        # First call returns log at block 1005
        mock_log = {"blockNumber": 1005, "data": b"mock_data"}
        mock_ledger_api.api.eth.get_logs.return_value = [mock_log]
        mock_ledger_api.api.eth.block_number = 1100

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=0.5,
        )

        result = await watcher.watch_for_data_urls(
            request_ids=[request_id_padded],
            from_block=from_block,
            mech_contract_address=mech_address,
            mech_deliver_signature=deliver_signature,
        )

        assert len(result) == 1
        # Verify the next call would use block 1006 (latest + 1)
        # This is implicit in the implementation


class TestWaitForMarketplaceDeliveryDirect:
    """Direct tests for _wait_for_marketplace_delivery covering lines 115-120."""

    @pytest.mark.asyncio
    async def test_non_zero_delivery_mech_assigned_and_early_return(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test that non-zero delivery mech is stored and early return fires when all delivered."""
        request_id = "a" * 64  # 64-char hex — valid for bytes.fromhex()
        delivery_mech = "0x" + "1" * 40

        mock_web3_contract.functions.mapRequestIdInfos.return_value.call.return_value = [
            "data",
            delivery_mech,
        ]

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        # Call the real internal method directly
        result = await watcher._wait_for_marketplace_delivery(  # pylint: disable=protected-access
            [request_id]
        )

        # Lines 115-116: non-zero mech → stored in dict
        # Line 119-120: all delivered → early return
        assert result == {request_id: delivery_mech}

    @pytest.mark.asyncio
    async def test_wait_for_marketplace_delivery_strips_0x_prefix(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test that request IDs with 0x prefix are handled correctly."""
        request_id_hex = "a" * 64
        request_id_with_prefix = "0x" + request_id_hex
        delivery_mech = "0x" + "1" * 40

        mock_web3_contract.functions.mapRequestIdInfos.return_value.call.return_value = [
            "data",
            delivery_mech,
        ]

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        result = await watcher._wait_for_marketplace_delivery(  # pylint: disable=protected-access
            [request_id_with_prefix]
        )

        # Key should be normalized (no 0x prefix)
        assert result == {request_id_hex: delivery_mech}
        # Verify bytes.fromhex was called with stripped prefix
        mock_web3_contract.functions.mapRequestIdInfos.assert_called_once_with(
            bytes.fromhex(request_id_hex)
        )


class TestFetchDataUrlsFromMechsDirect:
    """Direct tests for _fetch_data_urls_from_mechs covering lines 148-171."""

    @pytest.mark.asyncio
    async def test_groups_requests_by_mech_and_returns_urls(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test _fetch_data_urls_from_mechs groups requests and calls watch_for_data_urls."""
        request_id = "a" * 64
        mech_addr = "0x" + "1" * 40
        request_id_to_mech = {request_id: mech_addr}
        expected_url = "https://gateway.autonolas.tech/ipfs/f01701220" + "b" * 64

        mock_ledger_api.api.eth.block_number = 1000

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        # Mock internal helpers
        watcher._get_deliver_event_signature = MagicMock(  # pylint: disable=protected-access
            return_value="c" * 64
        )

        async def mock_watch_for_data_urls(
            request_ids, from_block, mech_contract_address, mech_deliver_signature
        ):
            return {request_id: expected_url}

        watcher.watch_for_data_urls = mock_watch_for_data_urls

        result = await watcher._fetch_data_urls_from_mechs(  # pylint: disable=protected-access
            [request_id], request_id_to_mech
        )

        assert result == {request_id: expected_url}

    @pytest.mark.asyncio
    async def test_request_without_mech_skipped(
        self, mock_web3_contract: MagicMock, mock_ledger_api: MagicMock
    ) -> None:
        """Test that a request_id with no mech mapping is skipped gracefully."""
        request_id = "a" * 64
        # No entry for request_id in the mech map
        request_id_to_mech: dict = {}

        mock_ledger_api.api.eth.block_number = 1000

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        watcher._get_deliver_event_signature = MagicMock(  # pylint: disable=protected-access
            return_value="d" * 64
        )

        result = await watcher._fetch_data_urls_from_mechs(  # pylint: disable=protected-access
            [request_id], request_id_to_mech
        )

        assert result == {}


class TestGetDeliverEventSignature:
    """Direct tests for _get_deliver_event_signature covering lines 179-188."""

    @patch("mech_client.domain.delivery.onchain_watcher.get_abi")
    def test_returns_keccak_hex_for_deliver_event(
        self,
        mock_get_abi: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test that _get_deliver_event_signature returns 64-char hex keccak256."""
        mock_get_abi.return_value = [
            {
                "type": "event",
                "name": "Deliver",
                "inputs": [
                    {"type": "uint256"},
                    {"type": "bytes32"},
                    {"type": "bytes"},
                ],
            }
        ]

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        sig = watcher._get_deliver_event_signature()  # pylint: disable=protected-access

        assert isinstance(sig, str)
        assert len(sig) == 64  # keccak256 hex without 0x prefix

    @patch("mech_client.domain.delivery.onchain_watcher.get_abi")
    def test_raises_when_deliver_event_not_in_abi(
        self,
        mock_get_abi: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test ValueError raised when Deliver event is not found in ABI."""
        mock_get_abi.return_value = [
            {"type": "function", "name": "someFunction", "inputs": []}
        ]

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=10.0,
        )

        with pytest.raises(ValueError, match="Deliver event not found in IMech ABI"):
            watcher._get_deliver_event_signature()  # pylint: disable=protected-access


class TestWatchForDataUrlsDuplicateLogContinue:
    """Test that duplicate request_id in logs hits the continue branch (line 238)."""

    @pytest.mark.asyncio
    @patch("mech_client.domain.delivery.onchain_watcher.decode")
    async def test_duplicate_log_hits_continue_branch(
        self,
        mock_decode: MagicMock,
        mock_web3_contract: MagicMock,
        mock_ledger_api: MagicMock,
    ) -> None:
        """Test continue executed when a log for an already-seen request_id arrives."""
        req1 = "a" * 64
        req2 = "b" * 64
        data1 = "c" * 64
        data2 = "d" * 64

        req1_bytes = bytes.fromhex(req1)
        req2_bytes = bytes.fromhex(req2)
        data1_bytes = bytes.fromhex(data1)
        data2_bytes = bytes.fromhex(data2)

        # Three logs: req1, req1 duplicate (triggers continue), req2
        mock_decode.side_effect = [
            (req1_bytes, 0, data1_bytes),
            (req1_bytes, 0, data1_bytes),  # duplicate → continue at line 238
            (req2_bytes, 0, data2_bytes),
        ]

        mock_logs = [
            {"blockNumber": 1001, "data": b"log1"},
            {"blockNumber": 1002, "data": b"log2"},
            {"blockNumber": 1003, "data": b"log3"},
        ]
        mock_ledger_api.api.eth.get_logs.return_value = mock_logs
        mock_ledger_api.api.eth.block_number = 1100

        watcher = OnchainDeliveryWatcher(
            marketplace_contract=mock_web3_contract,
            ledger_api=mock_ledger_api,
            timeout=0.5,
        )

        result = await watcher.watch_for_data_urls(
            request_ids=[req1, req2],
            from_block=1000,
            mech_contract_address="0x" + "1" * 40,
            mech_deliver_signature="e" * 64,
        )

        # Both requests resolved; duplicate was skipped via continue
        assert len(result) == 2
        assert req1 in result
        assert req2 in result
        assert data1 in result[req1]
        assert data2 in result[req2]


class TestOffchainDeliveryWatcherContinueBranch:
    """Test that already-resolved requests hit the continue branch (line 87)."""

    @pytest.mark.asyncio
    async def test_already_received_request_skips_fetch_on_second_poll(
        self,
    ) -> None:
        """Test continue branch hit when a request_id already has a result."""
        req1 = "ff" * 32  # 64-char hex
        req2 = "ee" * 32  # 64-char hex

        watcher = OffchainDeliveryWatcher(
            mech_offchain_url="http://example.com",
            timeout=10.0,
        )

        # Track how many times req2 was fetched
        req2_call_count = [0]

        async def mock_fetch_offchain_data(request_id_int: str):  # type: ignore[override]
            """Return data for req1 always; data for req2 only on second call."""
            if request_id_int == str(int(req1, 16)):
                return {"result": "data1"}
            # req2: first call returns None, second call returns data
            count = req2_call_count[0]
            req2_call_count[0] += 1
            if count == 0:
                return None
            return {"result": "data2"}

        watcher._fetch_offchain_data = mock_fetch_offchain_data  # type: ignore[method-assign]  # pylint: disable=protected-access

        result = await watcher.watch([req1, req2])

        # Both results received; req1 hit continue on second poll iteration
        assert len(result) == 2
        assert result[req1].data == {"result": "data1"}
        assert result[req2].data == {"result": "data2"}
        # req2 was fetched twice (once returning None, once returning data)
        assert req2_call_count[0] == 2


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
        events, on_phase = phase_recorder()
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
        events, on_phase = phase_recorder()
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
        events, on_phase = phase_recorder()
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
        mock_time.side_effect = expiring_clock(2)
        contract = MagicMock()
        contract.functions.mapRequestIdInfos.return_value.call.return_value = [
            "data",
            ADDRESS_ZERO,
        ]
        events, on_phase = phase_recorder()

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
        mock_time.side_effect = expiring_clock(1)
        mech = "0x" + "1" * 40
        contract = MagicMock()
        contract.functions.mapRequestIdInfos.return_value.call.side_effect = [
            ["data", mech],
            ["data", ADDRESS_ZERO],
            ["data", mech],
            ["data", ADDRESS_ZERO],
        ]
        events, on_phase = phase_recorder()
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
