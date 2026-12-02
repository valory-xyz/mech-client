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

"""Configuration loading utilities."""

import json
from typing import Optional

from mech_client.infrastructure.config.chain_config import (
    LedgerConfig,
    MechConfig,
    effective_chain_id,
)
from mech_client.infrastructure.config.constants import MECH_CONFIGS
from mech_client.infrastructure.config.environment import EnvironmentConfig


def get_mech_config(
    chain_config: Optional[str] = None,
    agent_mode: bool = False,
    rpc_url: Optional[str] = None,
) -> MechConfig:
    """Load mech configuration for a specific chain.

    Loads configuration from mechs.json and applies environment variable
    overrides via dataclass __post_init__ methods. Propagates
    ``FileNotFoundError`` if the config is missing,
    ``json.JSONDecodeError`` if it is malformed, and ``KeyError`` if the
    requested chain is absent.

    :param chain_config: Chain name (gnosis, base, polygon, optimism, robinhood, arbitrum, celo).
                        If None, uses first chain in config.
    :param agent_mode: Whether running in agent mode (uses stored operate config)
    :param rpc_url: RPC endpoint to use instead of MECHX_CHAIN_RPC, the operate
        config and the mechs.json default; None keeps that lookup
    :return: MechConfig instance with loaded configuration
    :raises ValueError: If the chain entry lacks subgraph_dialect or registry_subgraph_dialect
    """
    with open(MECH_CONFIGS, "r", encoding="UTF-8") as file:
        data = json.load(file)

        if chain_config is None:
            chain_config = next(iter(data))

        entry = data[chain_config].copy()
        ledger_config_data = entry.pop("ledger_config")
        # Remove nvm_subscription if present (used by NVMConfig, not MechConfig)
        entry.pop("nvm_subscription", None)
        if "subgraph_dialect" not in entry or "registry_subgraph_dialect" not in entry:
            raise ValueError(
                f"mechs.json entry for {chain_config!r} requires subgraph_dialect and registry_subgraph_dialect "
                '("graph" or "squid")'
            )

        # Create LedgerConfig with agent_mode and chain_config context
        ledger_config = LedgerConfig(
            **ledger_config_data,
            agent_mode=agent_mode,
            chain_config=chain_config,
            rpc_override=rpc_url,
        )

        mech_config = MechConfig(
            **entry,
            ledger_config=ledger_config,
            agent_mode=agent_mode,
            chain_config=chain_config,
            rpc_override=rpc_url,
        )
        return mech_config


def get_chain_id(chain_config: str) -> int:
    """Return a chain's id as ``mechs.json`` configures it.

    Reads the file only: no environment override, RPC or operate lookup.

    :param chain_config: Chain name (gnosis, base, polygon, optimism, robinhood, arbitrum, celo)
    :return: The chain id
    :raises ValueError: If the chain is not in ``mechs.json``
    """
    with open(MECH_CONFIGS, "r", encoding="UTF-8") as file:
        data = json.load(file)
    if chain_config not in data:
        raise ValueError(
            f"Unknown chain {chain_config!r}; expected one of {sorted(data)}"
        )
    return int(data[chain_config]["ledger_config"]["chain_id"])


def ledger_chain_id(chain_config: str) -> int:
    """Return the chain id a chain's ledger, and so its payments, use.

    A chain not in ``mechs.json`` raises ``get_chain_id``'s ``ValueError``,
    override or not.

    :param chain_config: Chain name
    :return: ``MECHX_LEDGER_CHAIN_ID`` if set, else ``mechs.json``'s id
    """
    return effective_chain_id(get_chain_id(chain_config), EnvironmentConfig.load())
