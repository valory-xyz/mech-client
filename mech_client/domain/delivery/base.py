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

"""Base delivery watcher interface."""

from abc import ABC, abstractmethod
from typing import Dict, Iterator, List, Optional

from mech_client.domain.delivery.models import DeliveryResult
from mech_client.domain.delivery.poll import (
    PollSchedule,
    poll_delays,
    validate_poll_schedule,
)
from mech_client.domain.phases import OnPhase, Phase, notify_phase


class DeliveryWatcher(ABC):  # pylint: disable=too-few-public-methods
    """Abstract base class for delivery watchers.

    Defines the interface for watching and retrieving mech responses
    from different delivery mechanisms (on-chain, off-chain, etc.).
    """

    def __init__(
        self,
        timeout: float,
        on_phase: Optional[OnPhase] = None,
        poll_schedule: Optional[PollSchedule] = None,
    ):
        """
        Initialize delivery watcher.

        :param timeout: Maximum time to wait for delivery (seconds)
        :param on_phase: Called with each poll and result-file event, see
            :mod:`mech_client.domain.phases`
        :param poll_schedule: The waits between polls, the last one repeated,
            see :mod:`mech_client.domain.delivery.poll`; None waits
            ``WAIT_SLEEP`` seconds every time
        """
        self.timeout = timeout
        self.on_phase = on_phase
        self.poll_schedule = validate_poll_schedule(poll_schedule)

    def _poll_delays(self) -> Iterator[float]:
        """
        Start the waits between polls afresh, for one polling loop.

        :return: The wait before each next poll
        """
        return poll_delays(self.poll_schedule)

    def _phase(self, event: Phase) -> None:
        """
        Report a phase event to ``on_phase``, if one was given.

        :param event: One of the ``PHASE_*`` names
        """
        notify_phase(self.on_phase, event)

    @abstractmethod
    async def watch(self, request_ids: List[str]) -> Dict[str, DeliveryResult]:
        """
        Watch for delivery of mech responses.

        Implementations resolve the delivery to its content before returning,
        so every mechanism hands callers the same shape.

        :param request_ids: List of request IDs to watch for
        :return: Dictionary mapping request ID to its delivery result
        """
        ...
