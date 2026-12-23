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

"""Delivery mechanisms for mech responses."""

from mech_client.domain.delivery.base import DeliveryWatcher
from mech_client.domain.delivery.chat import ChatReport, chat_report, is_chat_prompt
from mech_client.domain.delivery.constants import DEFAULT_TIMEOUT, WAIT_SLEEP
from mech_client.domain.delivery.models import (
    DeliveryResult,
    FAULT_CLIENT,
    FAULT_MECH,
    RunFailure,
)
from mech_client.domain.delivery.offchain_watcher import OffchainDeliveryWatcher
from mech_client.domain.delivery.onchain_watcher import OnchainDeliveryWatcher
from mech_client.domain.delivery.poll import (
    FAST_POLL_SCHEDULE,
    MIN_POLL_SECONDS,
    PollSchedule,
)

__all__ = [
    "ChatReport",
    "chat_report",
    "is_chat_prompt",
    "DeliveryResult",
    "DeliveryWatcher",
    "FAULT_CLIENT",
    "FAULT_MECH",
    "OffchainDeliveryWatcher",
    "OnchainDeliveryWatcher",
    "RunFailure",
    "DEFAULT_TIMEOUT",
    "WAIT_SLEEP",
    "FAST_POLL_SCHEDULE",
    "MIN_POLL_SECONDS",
    "PollSchedule",
]
