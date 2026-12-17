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

"""Configuration loading utilities for agent mode."""

from typing import Any, Optional

from mech_client.infrastructure.operate.chains import find_operate_service
from mech_client.infrastructure.operate.manager import OperateManager


def load_rpc_from_operate(chain_config: str) -> Optional[str]:
    """Load RPC URL from stored operate configuration.

    Reads the RPC URL that was persisted during `mechx setup` for the specified chain.
    This allows commands to reuse the RPC configuration without requiring
    MECHX_CHAIN_RPC to be set as an environment variable.

    :param chain_config: Chain name
    :return: RPC URL from operate config, or None if not found
    """
    try:
        manager = OperateManager()

        # Check if operate is initialized
        if not manager.is_initialized():
            return None

        found = find_operate_service(manager.operate, chain_config)
        if not found:
            return None

        return _extract_rpc_from_chain_entry(found.chain_entry)

    except Exception:  # pylint: disable=broad-except
        # If there's any error reading from operate config, return None
        # and fall back to other configuration sources
        return None


def _extract_rpc_from_chain_entry(chain_entry: Optional[Any]) -> Optional[str]:
    """Extract RPC URL from a service's configuration on one chain.

    :param chain_entry: The service's ``chain_configs`` entry, or None
    :return: RPC URL or None
    """
    if chain_entry is None:
        return None

    if not hasattr(chain_entry, "ledger_config") or not chain_entry.ledger_config:
        return None

    ledger_config = chain_entry.ledger_config
    if hasattr(ledger_config, "rpc") and ledger_config.rpc:
        return ledger_config.rpc

    return None
