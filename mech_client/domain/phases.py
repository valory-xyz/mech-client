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

"""Phase events a request reports to an ``on_phase`` callback, for timing."""

import logging
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Called with the event name and ``time.monotonic()`` in seconds.
OnPhase = Callable[[str, float], None]

# In the order a request reaches them; each fires once per request id, except
# ``poll_empty``, which fires for every poll that found nothing.
PHASE_REQUEST_ID = "request_id"
PHASE_POSTED = "posted"
PHASE_POLL_EMPTY = "poll_empty"
PHASE_POLL_ANSWERED = "poll_answered"
PHASE_RESULT_FETCHED = "result_fetched"


def notify_phase(on_phase: Optional[OnPhase], event: str) -> None:
    """
    Report a phase event, never letting the callback fail or delay the request.

    :param on_phase: The caller's callback, or None
    :param event: One of the ``PHASE_*`` names
    """
    if on_phase is None:
        return
    try:
        on_phase(event, time.monotonic())
    except Exception:  # pylint: disable=broad-except
        logger.debug("on_phase callback failed for %s", event, exc_info=True)
