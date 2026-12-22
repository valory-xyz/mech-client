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

"""The waits between delivery polls.

By default a watcher waits :data:`WAIT_SLEEP` seconds between polls. A caller
may pass a poll schedule instead: the waits to use in order, the last one
repeated for as long as the watch lasts. :data:`FAST_POLL_SCHEDULE` starts at
half a second and backs off to the default interval, so a delivery that comes
back quickly is seen sooner while a slow one costs no more polls per minute
than the default once the schedule has run out.
"""

import itertools
import math
from numbers import Real
from typing import Iterator, Optional, Sequence, Tuple

from mech_client.domain.delivery.constants import WAIT_SLEEP

# The shortest wait a schedule may hold, so a schedule cannot busy-poll a mech
MIN_POLL_SECONDS = 0.1
# Fast at first, then the default interval
FAST_POLL_SCHEDULE: Tuple[float, ...] = (0.5, 1.0, 2.0, WAIT_SLEEP)

PollSchedule = Sequence[float]


def validate_poll_schedule(
    schedule: Optional[PollSchedule],
) -> Optional[Tuple[float, ...]]:
    """
    Check a poll schedule and return it as a tuple of floats.

    Each wait must be a finite number of seconds from :data:`MIN_POLL_SECONDS`
    to :data:`WAIT_SLEEP`: a schedule can poll sooner than the default, never
    later.

    :param schedule: The waits between polls, in order, or None for the default
    :return: The schedule as a tuple, or None for the default
    :raises ValueError: if the schedule is empty, not a sequence, or holds a
        wait outside that range
    """
    if schedule is None:
        return None
    if isinstance(schedule, (str, bytes)) or not isinstance(schedule, Sequence):
        raise ValueError(
            f"poll_schedule must be a sequence of seconds, got {schedule!r}"
        )
    if not schedule:
        raise ValueError("poll_schedule must hold at least one wait")
    for wait in schedule:
        if (
            not isinstance(wait, Real)
            or isinstance(wait, bool)
            or not math.isfinite(wait)
            or not MIN_POLL_SECONDS <= wait <= WAIT_SLEEP
        ):
            raise ValueError(
                f"Each poll_schedule wait must be from {MIN_POLL_SECONDS} to "
                f"{WAIT_SLEEP} seconds, got {wait!r}"
            )
    return tuple(float(wait) for wait in schedule)


def poll_delays(schedule: Optional[Tuple[float, ...]]) -> Iterator[float]:
    """
    Yield the wait before each next poll, without end.

    :param schedule: A schedule checked by :func:`validate_poll_schedule`, or
        None for the default fixed interval
    :return: The waits in order, the last one repeated
    """
    waits = schedule or (WAIT_SLEEP,)
    return itertools.chain(waits[:-1], itertools.repeat(waits[-1]))
