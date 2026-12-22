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

"""Offchain delivery watcher for polling offchain mech endpoints."""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple, Union

import requests
from mech_client.domain.delivery.base import DeliveryWatcher
from mech_client.domain.delivery.models import (
    DeliveryResult,
    FAULT_CLIENT,
    FAULT_MECH,
    RunFailure,
)
from mech_client.domain.delivery.poll import PollSchedule
from mech_client.domain.phases import (
    OnPhase,
    PHASE_POLL_ANSWERED,
    PHASE_POLL_EMPTY,
    PHASE_RESULT_FETCHED,
)
from mech_client.infrastructure.ipfs.result_file import (
    build_result_file_url,
    fetch_result_file,
)
from mech_client.utils.redaction import redacted_cause

logger = logging.getLogger(__name__)

# Constants for offchain polling
OFFCHAIN_DELIVER_ENDPOINT = "fetch_offchain_info"
# Envelope field carrying what the mech charged for the request: the actual
# cost, at or below the maximum the requester signed, in the base units of
# the mech's payment asset. A mech that has not priced the request yet, or
# one running an older release, omits it. Surfaced as
# ``DeliveryResult.actual_delivery_rate``.
CHARGED_RATE_FIELD = "delivery_rate"
# Envelope ``status`` of a run that failed and is settled on-chain at its
# ``delivery_rate``. ``rejected`` is a refusal at acceptance and is not charged.
FAILED_STATUS = "failed"

# `IPFS_URL_TEMPLATE` already carries the multibase and multicodec prefix, so a
# delivery hash is the bare digest: 32 bytes, i.e. 64 hex characters.
DELIVERY_HASH_BYTES = 32


@dataclass(frozen=True)
class _PollFailed:
    """A poll whose HTTP request raised, as opposed to one the mech has not answered yet."""

    cause: str


def _is_delivery_hash(value: str) -> bool:
    """
    Report whether a value is shaped like the hash of a delivery directory.

    Checked by decoding rather than with ``int(value, 16)``, which would accept
    a ``0x`` prefix the bare digest never carries.

    :param value: Candidate ``task_result`` from the offchain endpoint
    :return: True if it is a 32-byte digest in hex
    """
    try:
        return len(bytes.fromhex(value)) == DELIVERY_HASH_BYTES
    except ValueError:
        return False


class OffchainDeliveryWatcher(
    DeliveryWatcher
):  # pylint: disable=too-few-public-methods
    """Watches for mech responses from offchain HTTP endpoints.

    Polls the offchain mech's delivery endpoint to fetch responses
    for given request IDs.
    """

    def __init__(
        self,
        mech_offchain_url: str,
        timeout: float,
        on_phase: Optional[OnPhase] = None,
        poll_schedule: Optional[PollSchedule] = None,
    ):
        """
        Initialize offchain delivery watcher.

        :param mech_offchain_url: Base URL of the offchain mech
        :param timeout: Maximum time to wait for delivery (seconds)
        :param on_phase: Called with each poll and result-file event, see
            :mod:`mech_client.domain.phases`
        :param poll_schedule: The waits between polls, see
            :mod:`mech_client.domain.delivery.poll`; None polls every
            ``WAIT_SLEEP`` seconds
        """
        super().__init__(timeout, on_phase, poll_schedule)
        self.mech_offchain_url = mech_offchain_url.rstrip("/")
        self.deliver_url = f"{self.mech_offchain_url}/{OFFCHAIN_DELIVER_ENDPOINT}"

    async def watch(self, request_ids: List[str]) -> Dict[str, DeliveryResult]:
        """
        Watch for delivery of offchain mech responses.

        Polls the offchain endpoint for each request ID until all responses
        are received or timeout occurs, then reads the result file each
        response points at.

        :param request_ids: List of request IDs to watch for
        :return: Dictionary mapping request ID to its delivery result
        """
        results: Dict[str, DeliveryResult] = {}
        # Result-file URLs seen for requests whose file has not been read yet.
        # A read that keeps failing is retried for as long as there is budget,
        # so the URL is held here to report at timeout rather than written into
        # `results`, which would mark the request done after a single attempt.
        # Retrying matters most for the ordinary case — a pinned file that
        # 404s until the gateway catches up — not just for unexpected errors.
        pending_files: Dict[str, Tuple[str, Optional[int]]] = {}
        # A result-file retry re-polls these; the re-poll reports no poll event.
        answered: Set[str] = set()
        # callers usually log at info: the first failure per request shows there
        failed_polls: Set[str] = set()
        prev_count = -1
        delays = self._poll_delays()
        start_time = time.time()

        # Convert request IDs to integers for offchain API
        request_id_ints = [str(int(rid, 16)) for rid in request_ids]

        while len(results) < len(request_ids):
            # Check timeout
            if time.time() - start_time > self.timeout:
                logger.warning(
                    f"Timeout after {self.timeout}s. "
                    f"Received {len(results)}/{len(request_ids)} responses."
                )
                break

            # Poll each pending request
            for request_id, request_id_int in zip(request_ids, request_id_ints):
                if request_id in results:
                    continue

                try:
                    response = await self._fetch_offchain_data(request_id_int)
                    if isinstance(response, _PollFailed):
                        # not a poll with nothing: it says nothing of the delivery
                        logger.log(
                            (
                                logging.DEBUG
                                if request_id in failed_polls
                                else logging.INFO
                            ),
                            "Delivery poll for request %s failed: %s",
                            request_id_int,
                            response.cause,
                        )
                        failed_polls.add(request_id)
                        continue
                    if not response:
                        if request_id not in answered:
                            self._phase(PHASE_POLL_EMPTY)
                        continue
                    if request_id not in answered:
                        answered.add(request_id)
                        self._phase(PHASE_POLL_ANSWERED)

                    charged = self._charged_rate(response, request_id_int)
                    failure = self._run_failure(response)
                    if failure is not None:
                        logger.warning(
                            "Request %s failed (fault: %s, charged: %s): %s",
                            request_id_int,
                            failure.fault,
                            charged,
                            failure.error,
                        )
                        results[request_id] = DeliveryResult(
                            request_id=request_id,
                            data=response,
                            actual_delivery_rate=charged,
                            failure=failure,
                        )
                        self._phase(PHASE_RESULT_FETCHED)
                        continue
                    url = self._result_file_url(response, request_id_int)
                    if url is None:
                        # The mech answered inline; the envelope is the answer.
                        results[request_id] = DeliveryResult(
                            request_id=request_id,
                            data=response,
                            actual_delivery_rate=charged,
                        )
                        self._phase(PHASE_RESULT_FETCHED)
                    else:
                        pending_files[request_id] = (url, charged)
                        # Off the event loop: a gateway round-trip here would
                        # otherwise stall every other request's poll.
                        data = await asyncio.to_thread(
                            fetch_result_file, url, request_id
                        )
                        if data is None:
                            # Not readable yet. `fetch_result_file` returns
                            # `None` for every HTTP failure, and a freshly
                            # pinned file routinely 404s while it propagates,
                            # so leave the request out of `results` to have the
                            # next cycle try again. The backfill below reports
                            # it with this URL if it never becomes readable.
                            continue
                        pending_files.pop(request_id, None)
                        results[request_id] = DeliveryResult(
                            request_id=request_id,
                            data=data,
                            url=url,
                            actual_delivery_rate=charged,
                        )
                        self._phase(PHASE_RESULT_FETCHED)
                    logger.info(
                        f"Received offchain response for request {request_id_int}"
                    )
                except Exception:  # pylint: disable=broad-except
                    # Log error but continue polling. Leaving the request out of
                    # `results` is what keeps it eligible for the next cycle.
                    # Retries are handled above, so anything here is unforeseen
                    # and the traceback is the part worth having.
                    logger.exception(
                        f"Error fetching offchain data for {request_id_int}"
                    )

            # Sleep before next poll if not all results received
            if len(results) < len(request_ids):
                current_count = len(results)
                if current_count != prev_count:
                    logger.info(
                        "Waiting for offchain delivery: %d/%d received",
                        current_count,
                        len(request_ids),
                    )
                    prev_count = current_count
                await asyncio.sleep(next(delays))

        # A request whose file never became readable still reports where to look,
        # the same shape the on-chain path returns for an unreadable result. Say
        # so per request: the timeout warning above only counts how many arrived,
        # which does not separate "never delivered" from "delivered, unreadable".
        # Popping on success above leaves this holding only unresolved requests.
        for request_id, (url, charged) in pending_files.items():
            logger.warning(
                "Delivered but unreadable for request %s; retry the result file "
                "at %s",
                request_id,
                url,
            )
            results[request_id] = DeliveryResult(
                request_id=request_id, data=None, url=url, actual_delivery_rate=charged
            )
            self._phase(PHASE_RESULT_FETCHED)

        return results

    @staticmethod
    def _charged_rate(response: Any, request_id_decimal: str) -> Optional[int]:
        """
        Read what the mech charged for the request from its envelope.

        The charge is settled on-chain by the mech, so the client only reports
        it: a missing field is a mech that does not report charges, and an
        unreadable one is logged and reported as unknown rather than failing a
        delivery that has already been paid for.

        :param response: Raw response from the offchain endpoint
        :param request_id_decimal: Request ID in decimal, for the log line
        :return: The charge in the payment asset's base units, or ``None`` when
            the envelope does not carry a usable one
        """
        if not isinstance(response, dict) or CHARGED_RATE_FIELD not in response:
            return None
        charged = response[CHARGED_RATE_FIELD]
        # ``bool`` is an ``int`` subclass; a mech would never mean it as a rate.
        if isinstance(charged, bool) or not isinstance(charged, (int, str)):
            charged = None
        else:
            try:
                charged = int(charged)
            except ValueError:
                charged = None
        if charged is None or charged < 0:
            logger.warning(
                "Request %s delivered with an unreadable %s %r; the charge is "
                "reported as unknown",
                request_id_decimal,
                CHARGED_RATE_FIELD,
                response[CHARGED_RATE_FIELD],
            )
            return None
        return charged

    @staticmethod
    def _run_failure(response: Any) -> Optional[RunFailure]:
        """
        Read a failed run from an offchain envelope.

        :param response: Raw response from the offchain endpoint
        :return: The failure, or ``None`` when the envelope is not a failed run
        """
        if not isinstance(response, dict) or response.get("status") != FAILED_STATUS:
            return None
        fault = response.get("fault")
        return RunFailure(
            error=str(response.get("error") or FAILED_STATUS),
            fault=fault if fault in (FAULT_CLIENT, FAULT_MECH) else None,
        )

    @staticmethod
    def _result_file_url(response: Any, request_id_decimal: str) -> Optional[str]:
        """
        Locate the result file an offchain response points at.

        The endpoint answers with an envelope carrying ``task_result``, the
        IPFS hash of the directory the mech filed the result under. Reading
        that file gives callers the same content the on-chain watcher returns.

        Only a well-formed hash counts. A mech reporting status through the
        field instead — ``"pending"``, ``"error"`` — would otherwise produce a
        URL that 404s, and since an unreadable file is now retried, that would
        spend the entire wait budget on a request that answered inline.

        :param response: Raw response from the offchain endpoint
        :param request_id_decimal: Request ID in decimal, the name of the
            result file inside the delivery directory
        :return: URL of the result file, or ``None`` for a mech that answered
            inline and pinned no file
        """
        task_result = (
            response.get("task_result") if isinstance(response, dict) else None
        )
        if not isinstance(task_result, str) or not _is_delivery_hash(task_result):
            return None
        return build_result_file_url(task_result, request_id_decimal)

    async def _fetch_offchain_data(
        self, request_id: str
    ) -> Union[Optional[Dict[str, Any]], _PollFailed]:
        """
        Fetch offchain data for a single request ID.

        :param request_id: Request ID (as integer string)
        :return: Response data if available, None if the mech has not
            answered, a ``_PollFailed`` with its redacted cause if the request
            itself failed
        """
        try:
            # Make synchronous request in async context
            # Note: Using requests in async is not ideal, but matches historic implementation
            # For production, consider using aiohttp
            response = requests.get(
                self.deliver_url,
                data={"request_id": request_id},
                timeout=30,
            )
            response.raise_for_status()
            data = response.json()

            # Return data if response is non-empty
            if data:
                return data

        except requests.exceptions.RequestException as e:
            # the next cycle retries it
            return _PollFailed(redacted_cause(e))

        return None
