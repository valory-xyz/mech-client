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

"""Tests for ``notify_phase``, the guard every phase event goes through."""

import inspect
from typing import Any
from unittest.mock import MagicMock, patch

import mech_client
from mech_client.domain import phases
from mech_client.domain.phases import notify_phase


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

        async def record() -> None:
            """Never runs."""

        coroutine = record()

        with patch.object(phases, "logger") as logger:
            notify_phase(MagicMock(return_value=coroutine), phases.PHASE_POSTED)

        assert inspect.getcoroutinestate(coroutine) == inspect.CORO_CLOSED
        logger.warning.assert_called_once_with(
            "on_phase must be synchronous; the %s event was not recorded", "posted"
        )

    def test_an_async_callback_is_warned_about_once(self) -> None:
        """Every poll fires an event, so a second one is closed without a warning."""

        async def pending() -> None:
            """Never runs."""

        coroutines = [pending(), pending()]
        returned = iter(coroutines)

        def record(event: str, at: float) -> Any:
            """Hand back the next coroutine, as an ``async def`` callback would."""
            return next(returned)

        with patch.object(phases, "logger") as logger:
            notify_phase(record, phases.PHASE_POLL_EMPTY)
            notify_phase(record, phases.PHASE_POLL_EMPTY)

        logger.warning.assert_called_once()
        assert [inspect.getcoroutinestate(c) for c in coroutines] == [
            inspect.CORO_CLOSED
        ] * 2

    def test_an_async_method_is_warned_about_once(self) -> None:
        """A bound method is a new object on each access, and still warns once."""

        class Timer:  # pylint: disable=too-few-public-methods
            """Holds an async callback."""

            async def record(self, event: str, at: float) -> None:
                """Never runs."""

        timer = Timer()
        with patch.object(phases, "logger") as logger:
            notify_phase(timer.record, phases.PHASE_POLL_EMPTY)
            notify_phase(timer.record, phases.PHASE_POLL_EMPTY)

        logger.warning.assert_called_once()

    def test_an_unreferenceable_async_callback_still_warns(self) -> None:
        """A callback a weak set cannot hold warns on each event rather than fail."""

        class Slotted:  # pylint: disable=too-few-public-methods
            """Callable with no ``__weakref__`` slot."""

            __slots__ = ()

            async def __call__(self, event: str, at: float) -> None:
                """Never runs."""

        with patch.object(phases, "logger") as logger:
            notify_phase(Slotted(), phases.PHASE_POLL_EMPTY)
            notify_phase(Slotted(), phases.PHASE_POLL_EMPTY)

        assert logger.warning.call_count == 2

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
