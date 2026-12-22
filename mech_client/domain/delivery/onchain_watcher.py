# -*- coding: utf-8 -*-
# ------------------------------------------------------------------------------
#
#   Copyright 2025 Valory AG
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

"""On-chain delivery watcher for marketplace mechs."""

import asyncio
import logging
import time
from typing import Dict, List, Optional

from aea_ledger_ethereum import EthereumApi
from eth_abi import decode
from eth_utils import keccak
from mech_client.domain.delivery.base import DeliveryWatcher
from mech_client.domain.delivery.constants import DEFAULT_TIMEOUT, MAX_BLOCK_RANGE
from mech_client.domain.delivery.models import DeliveryResult
from mech_client.domain.delivery.poll import PollSchedule
from mech_client.domain.phases import (
    OnPhase,
    PHASE_POLL_ANSWERED,
    PHASE_POLL_EMPTY,
    PHASE_RESULT_FETCHED,
)
from mech_client.infrastructure.blockchain.abi_loader import get_abi
from mech_client.infrastructure.ipfs.result_file import (
    build_result_file_url,
    fetch_result_file,
)
from web3.constants import ADDRESS_ZERO
from web3.contract import Contract as Web3Contract

logger = logging.getLogger(__name__)

DELIVERY_MECH_INDEX = 1


class OnchainDeliveryWatcher(DeliveryWatcher):
    """Watcher for on-chain mech response delivery.

    Polls the marketplace contract for delivery events and extracts
    response data from on-chain logs.
    """

    def __init__(
        self,
        marketplace_contract: Web3Contract,
        ledger_api: EthereumApi,
        timeout: Optional[float] = None,
        on_phase: Optional[OnPhase] = None,
        poll_schedule: Optional[PollSchedule] = None,
    ):
        """
        Initialize on-chain delivery watcher.

        :param marketplace_contract: Marketplace contract instance
        :param ledger_api: Ethereum API for blockchain interactions
        :param timeout: Maximum time to wait for delivery (default: 15 minutes)
        :param on_phase: Called with each marketplace poll and result-file
            event, see :mod:`mech_client.domain.phases`
        :param poll_schedule: The waits between polls, see
            :mod:`mech_client.domain.delivery.poll`; None polls every
            ``WAIT_SLEEP`` seconds. The marketplace poll and the Deliver-event
            scan each start it afresh.
        """
        super().__init__(timeout or DEFAULT_TIMEOUT, on_phase, poll_schedule)
        self.marketplace_contract = marketplace_contract
        self.ledger_api = ledger_api

    async def watch(
        self, request_ids: List[str], from_block: Optional[int] = None
    ) -> Dict[str, DeliveryResult]:
        """
        Watch for marketplace delivery and read the delivered results.

        First polls marketplace to see which mechs delivered, then polls each
        mech's contract for the IPFS location of the response, then reads the
        result file itself so callers get the content rather than a URL they
        have to resolve.

        :param request_ids: List of request IDs to watch for
        :param from_block: Block to start scanning for Deliver events (e.g. tx block)
        :return: Dictionary mapping request ID to its delivery result
        """
        request_id_to_mech = await self._wait_for_marketplace_delivery(request_ids)

        if not request_id_to_mech:
            return {}

        urls = await self._fetch_data_urls_from_mechs(
            request_ids, request_id_to_mech, from_block
        )

        # Read the result files concurrently and off the event loop. A batch
        # delivers one file per request; reading them one after another would
        # serialise that many gateway round-trips, each with its own timeout,
        # after the caller's wait budget has already been spent.
        #
        # `return_exceptions` keeps one bad read from sinking the batch: the
        # requests are paid for by the time we get here, so a file that cannot
        # be read degrades to `data=None` — its URL still points at it — rather
        # than discarding every sibling result along with it.
        file_data = await asyncio.gather(
            *(
                asyncio.to_thread(fetch_result_file, url, request_id)
                for request_id, url in urls.items()
            ),
            return_exceptions=True,
        )

        results: Dict[str, DeliveryResult] = {}
        for (request_id, url), data in zip(urls.items(), file_data):
            if isinstance(data, BaseException):
                # `fetch_result_file` logs the read failures it anticipates, so
                # anything surfacing here is unforeseen. Say so loudly: the
                # delivery is degraded either way, and a silent `None` would
                # leave nothing to debug from.
                # `gather` preserves __traceback__ on what it hands back, so
                # pass the exception itself: the stack is the useful part of
                # an error nothing anticipated.
                logger.error(
                    "Unexpected error reading the result file for request %s "
                    "from %s",
                    request_id,
                    url,
                    exc_info=data,
                )
                data = None
            results[request_id] = DeliveryResult(
                request_id=request_id, data=data, url=url
            )
            self._phase(PHASE_RESULT_FETCHED)
        # Delivered, but its Deliver event was not found in time: given up on.
        for _ in set(request_id_to_mech) - set(urls):
            self._phase(PHASE_RESULT_FETCHED)
        return results

    async def _wait_for_marketplace_delivery(
        self, request_ids: List[str]
    ) -> Dict[str, str]:
        """
        Wait for marketplace to register delivery from mechs.

        :param request_ids: List of request IDs to watch for (with or without 0x prefix)
        :return: Dictionary mapping request ID to delivery mech address
        """
        # Normalize request IDs to consistent format (no 0x prefix)
        request_ids = [rid.removeprefix("0x") for rid in request_ids]
        request_ids_data: Dict[str, str] = {}
        prev_count = -1
        delays = self._poll_delays()
        start_time = time.time()

        while True:
            for request_id in request_ids:
                request_id_info = self.marketplace_contract.functions.mapRequestIdInfos(
                    bytes.fromhex(request_id)
                ).call()

                # Return empty data if structure is unexpected
                if len(request_id_info) <= DELIVERY_MECH_INDEX:
                    return request_ids_data

                delivery_mech = request_id_info[DELIVERY_MECH_INDEX]
                if not isinstance(delivery_mech, str) or not delivery_mech.startswith(
                    "0x"
                ):
                    return {}

                if delivery_mech == ADDRESS_ZERO:
                    self._phase(PHASE_POLL_EMPTY)
                    continue
                if request_id not in request_ids_data:
                    self._phase(PHASE_POLL_ANSWERED)
                request_ids_data[request_id] = delivery_mech

            # All requests delivered
            if len(request_ids_data) == len(request_ids):
                logger.info(
                    "Marketplace delivery complete: %d/%d",
                    len(request_ids_data),
                    len(request_ids),
                )
                return request_ids_data

            # Only log when progress changes to avoid spamming
            current_count = len(request_ids_data)
            if current_count != prev_count:
                logger.info(
                    "Waiting for marketplace delivery: %d/%d received",
                    current_count,
                    len(request_ids),
                )
                prev_count = current_count

            # Sleep once per polling cycle, not per request ID
            await asyncio.sleep(next(delays))

            # Check timeout once per polling cycle
            elapsed_time = time.time() - start_time
            if elapsed_time >= self.timeout:
                logger.warning(
                    "Timeout reached while waiting for marketplace delivery. "
                    "Received %d/%d.",
                    len(request_ids_data),
                    len(request_ids),
                )
                return request_ids_data

    async def _fetch_data_urls_from_mechs(
        self,
        request_ids: List[str],
        request_id_to_mech: Dict[str, str],
        from_block: Optional[int] = None,
    ) -> Dict[str, str]:
        """
        Fetch IPFS URLs from mech contracts.

        Groups requests by mech and fetches Deliver events from each mech
        to extract IPFS URLs with response data.

        :param request_ids: List of request IDs
        :param request_id_to_mech: Mapping of request ID to mech address
        :param from_block: Block to start scanning from (defaults to current - 100)
        :return: Dictionary mapping request ID to IPFS URL
        """
        # Group request IDs by mech
        mech_to_request_ids: Dict[str, List[str]] = {}
        for request_id in request_ids:
            mech = request_id_to_mech.get(request_id)
            if mech:
                mech_to_request_ids.setdefault(mech, []).append(request_id)

        # Get Deliver event signature from IMech ABI
        mech_deliver_signature = self._get_deliver_event_signature()

        # Start scanning from the tx block (all Deliver events are after it).
        # Falls back to current_block - 100 for callers that don't provide it.
        if from_block is None:
            from_block = self.ledger_api.api.eth.block_number - 100

        # Fetch data URLs from each mech
        all_results: Dict[str, str] = {}
        for mech_address, mech_request_ids in mech_to_request_ids.items():
            results = await self.watch_for_data_urls(
                request_ids=mech_request_ids,
                from_block=from_block,
                mech_contract_address=mech_address,
                mech_deliver_signature=mech_deliver_signature,
            )
            all_results.update(results)

        return all_results

    def _get_deliver_event_signature(self) -> str:
        """
        Calculate Deliver event signature from IMech ABI.

        :return: Event signature hash (without 0x prefix)
        """
        abi = get_abi("IMech.json")
        for item in abi:
            if item.get("type") == "event" and item.get("name") == "Deliver":
                # Build event signature: Deliver(uint256,bytes32,bytes)
                param_types = [param["type"] for param in item.get("inputs", [])]
                event_signature = f"Deliver({','.join(param_types)})"
                # Calculate keccak256 hash
                return keccak(text=event_signature).hex()

        raise ValueError("Deliver event not found in IMech ABI")

    async def watch_for_data_urls(  # pylint: disable=too-many-locals
        self,
        request_ids: List[str],
        from_block: int,
        mech_contract_address: str,
        mech_deliver_signature: str,
    ) -> Dict[str, str]:
        """
        Watch for delivery events and extract result file URLs.

        Polls blockchain logs for Deliver events and extracts the IPFS hash
        from event data. The hash addresses a directory, so the request ID
        (in decimal, the name the mech files the result under) is appended to
        get a URL that resolves to the result itself.

        :param request_ids: List of request IDs to watch for
        :param from_block: Block number to start searching from
        :param mech_contract_address: Mech contract address
        :param mech_deliver_signature: Topic signature for Deliver event
        :return: Dictionary mapping request ID to its result file URL
        """
        results = {}
        prev_count = -1
        delays = self._poll_delays()
        start_time = time.time()

        def get_logs(from_block_: int, to_block_: int) -> List:
            logs = self.ledger_api.api.eth.get_logs(
                {
                    "fromBlock": from_block_,
                    "toBlock": to_block_,
                    "address": mech_contract_address,
                    "topics": ["0x" + mech_deliver_signature],
                }
            )
            return logs

        def get_event_data(log: Dict) -> tuple:
            data_types = ["bytes32", "uint256", "bytes"]
            data_bytes = bytes(log["data"])
            request_id_bytes, _, delivery_data_bytes = decode(data_types, data_bytes)
            return request_id_bytes, delivery_data_bytes

        while True:
            latest_block = self.ledger_api.api.eth.block_number

            # Paginate through blocks in capped chunks to avoid RPC limits
            scan_from = from_block
            while scan_from <= latest_block:
                scan_to = min(scan_from + MAX_BLOCK_RANGE - 1, latest_block)
                logs = get_logs(scan_from, scan_to)
                for log in logs:
                    event_data = get_event_data(log)
                    request_id, delivery_data = (data.hex() for data in event_data)

                    if request_id in results:
                        continue

                    if request_id in request_ids:
                        results[request_id] = build_result_file_url(
                            delivery_data, str(int(request_id, 16))
                        )

                    if len(results) == len(request_ids):
                        logger.info(
                            "All delivery events found: %d/%d",
                            len(results),
                            len(request_ids),
                        )
                        return results

                scan_from = scan_to + 1

            current_count = len(results)
            if current_count != prev_count:
                logger.info(
                    "Waiting for delivery events: %d/%d received",
                    current_count,
                    len(request_ids),
                )
                prev_count = current_count

            from_block = latest_block + 1
            await asyncio.sleep(next(delays))
            elapsed_time = time.time() - start_time
            if elapsed_time >= self.timeout:
                logger.warning(
                    "Timeout reached. Received %d/%d delivery events.",
                    len(results),
                    len(request_ids),
                )
                return results
