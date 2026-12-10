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

import inspect
import logging
import time
from typing import Any, Callable, Literal, Optional

logger = logging.getLogger(__name__)

# Called with the event name and ``time.monotonic()`` in seconds.
OnPhase = Callable[[str, float], None]

# In the order a request reaches them, once per request id, except:
# - ``poll_empty`` fires for each empty poll before the answer;
# - ``posted`` fires for every POST that returned, whatever its status, so a 402
#   and its retry after the auto-deposit are two, the deposit between them;
# - ``result_fetched`` also closes a result given up on, never read;
# - an on-chain request reports no ``request_id``, and its ``posted`` is the
#   transaction sent.
Phase = Literal["request_id", "posted", "poll_empty", "poll_answered", "result_fetched"]
PHASE_REQUEST_ID: Phase = "request_id"
PHASE_POSTED: Phase = "posted"
PHASE_POLL_EMPTY: Phase = "poll_empty"
PHASE_POLL_ANSWERED: Phase = "poll_answered"
PHASE_RESULT_FETCHED: Phase = "result_fetched"


def notify_phase(on_phase: Optional[OnPhase], event: Phase) -> None:
    """
    Report a phase event; an exception from the callback never reaches the request.

    :param on_phase: The caller's callback, or None
    :param event: One of the ``PHASE_*`` names
    """
    if on_phase is None:
        return
    try:
        returned: Any = on_phase(event, time.monotonic())
    except Exception:  # pylint: disable=broad-except
        logger.debug("on_phase callback failed for %s", event, exc_info=True)
        return
    if inspect.iscoroutine(returned):
        # an async callback: nothing here awaits it, and waiting would delay
        # the request, so it is closed unrun
        returned.close()
        logger.warning(
            "on_phase must be synchronous; the %s event was not recorded", event
        )
