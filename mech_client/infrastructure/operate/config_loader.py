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

from mech_client.infrastructure.operate.chains import (
    find_operate_service,
    operate_chain_name,
)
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

        service_obj = find_operate_service(manager.operate, chain_config)
        if not service_obj:
            return None

        return _extract_rpc_from_service(service_obj, operate_chain_name(chain_config))

    except Exception:  # pylint: disable=broad-except
        # If there's any error reading from operate config, return None
        # and fall back to other configuration sources
        return None


def _extract_rpc_from_service(service_obj: Any, operate_chain: str) -> Optional[str]:
    """Extract RPC URL from service configuration.

    :param service_obj: Service object
    :param operate_chain: The chain as operate names it
    :return: RPC URL or None
    """
    if operate_chain not in service_obj.chain_configs:
        return None

    chain_data = service_obj.chain_configs[operate_chain]
    if not hasattr(chain_data, "ledger_config") or not chain_data.ledger_config:
        return None

    ledger_config = chain_data.ledger_config
    if hasattr(ledger_config, "rpc") and ledger_config.rpc:
        return ledger_config.rpc

    return None
