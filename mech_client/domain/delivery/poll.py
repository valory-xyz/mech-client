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

"""The waits between delivery polls: WAIT_SLEEP each, or a poll schedule.

A poll schedule is used in order, from the start of each polling loop: at
most MAX_POLL_SCHEDULE_LENGTH waits of MIN_POLL_SECONDS to WAIT_SLEEP each,
the last exactly WAIT_SLEEP, which then repeats.
"""

import itertools
import math
from numbers import Real
from typing import Iterator, Optional, Sequence, Tuple

from mech_client.domain.delivery.constants import WAIT_SLEEP

# The shortest wait a schedule may hold, so a schedule cannot busy-poll a mech
MIN_POLL_SECONDS = 0.1
MAX_POLL_SCHEDULE_LENGTH = 8
FAST_POLL_SCHEDULE: Tuple[float, ...] = (0.5, 1.0, 2.0, WAIT_SLEEP)

PollSchedule = Sequence[float]


def validate_poll_schedule(
    schedule: Optional[PollSchedule],
) -> Optional[Tuple[float, ...]]:
    """
    Check a poll schedule against the module's rule; return it as floats.

    :param schedule: The waits between polls, in order, or None for the default
    :return: The schedule as a tuple, or None for the default
    :raises ValueError: if it breaks the rule or is not a sequence of numbers
    """
    if schedule is None:
        return None
    if isinstance(schedule, (str, bytes)) or not isinstance(schedule, Sequence):
        raise ValueError(
            f"poll_schedule must be a sequence of seconds, got {schedule!r}"
        )
    if not schedule:
        raise ValueError("poll_schedule must hold at least one wait")
    if len(schedule) > MAX_POLL_SCHEDULE_LENGTH:
        raise ValueError(
            f"poll_schedule holds at most {MAX_POLL_SCHEDULE_LENGTH} waits, "
            f"got {len(schedule)}"
        )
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
    if schedule[-1] != WAIT_SLEEP:
        raise ValueError(
            f"poll_schedule must end at {WAIT_SLEEP} seconds, the default "
            f"interval it repeats, got {schedule[-1]!r}"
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
