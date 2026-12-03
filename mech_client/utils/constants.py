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

"""Shared application-level constants."""

from typing import Iterable

from mech_client.infrastructure.config.constants import (
    CHAIN_ID_ARBITRUM,
    CHAIN_ID_BASE,
    CHAIN_ID_CELO,
    CHAIN_ID_ETHEREUM,
    CHAIN_ID_GNOSIS,
    CHAIN_ID_OPTIMISM,
    CHAIN_ID_POLYGON,
    CHAIN_ID_ROBINHOOD,
)
from mech_client.infrastructure.config.constants import (
    CHAIN_ID_TO_NAME as _CHAIN_ID_TO_NAME,
)

# CLI and user-facing constants
OPERATE_FOLDER_NAME = ".operate_mech_client"
SETUP_MODE_COMMAND = "setup"

# Default values
DEFAULT_TIMEOUT = 900.0  # 15 minutes in seconds
DEFAULT_MAX_RETRIES = 3
DEFAULT_GAS_LIMIT = 500000

# Transaction timeouts
TRANSACTION_RECEIPT_TIMEOUT = 300.0  # 5 minutes
TRANSACTION_CONFIRMATION_BLOCKS = 1

# IPFS constants
IPFS_GATEWAY_URL = "https://gateway.autonolas.tech/ipfs/"
IPFS_CID_V0_PREFIX = "Qm"
IPFS_CID_V1_PREFIX = "bafy"
IPFS_HEX_PREFIX = "f01"

# Mech delivery constants
DELIVERY_MECH_INDEX = 1  # Index of mech address in Deliver event
DELIVERY_DATA_INDEX = 2  # Index of data in Deliver event


# Supported chains (marketplace enabled)
SUPPORTED_MARKETPLACE_CHAINS = [
    "gnosis",
    "base",
    "polygon",
    "optimism",
    "robinhood",
    "arbitrum",
    "celo",
    "ethereum",
]


def chain_config_help(chains: Iterable[str]) -> str:
    """
    Return the --chain-config help naming the chains a command accepts.

    :param chains: The chain configuration names
    :return: The help text
    """
    return f"Chain configuration name ({', '.join(chains)})."


CHAIN_CONFIG_HELP = chain_config_help(SUPPORTED_MARKETPLACE_CHAINS)

# Chains supporting NVM subscriptions
NVM_SUPPORTED_CHAINS = [
    "gnosis",
    "base",
]

# File paths (relative to project root)
TEMPLATES_DIR_NAME = "config"

# Private key file (default name)
DEFAULT_PRIVATE_KEY_FILE = "ethereum_private_key.txt"

# Service template file names
TEMPLATE_GNOSIS = "mech_client_gnosis.json"
TEMPLATE_BASE = "mech_client_base.json"
TEMPLATE_POLYGON = "mech_client_polygon.json"
TEMPLATE_OPTIMISM = "mech_client_optimism.json"


# Chain ids and names, defined once in infrastructure/config/constants.py
CHAIN_ID_TO_NAME = _CHAIN_ID_TO_NAME
CHAIN_NAME_TO_ID = {name: chain_id for chain_id, name in CHAIN_ID_TO_NAME.items()}
GNOSIS_CHAIN_ID = CHAIN_ID_GNOSIS
BASE_CHAIN_ID = CHAIN_ID_BASE
POLYGON_CHAIN_ID = CHAIN_ID_POLYGON
OPTIMISM_CHAIN_ID = CHAIN_ID_OPTIMISM
ROBINHOOD_CHAIN_ID = CHAIN_ID_ROBINHOOD
ARBITRUM_CHAIN_ID = CHAIN_ID_ARBITRUM
CELO_CHAIN_ID = CHAIN_ID_CELO
ETHEREUM_CHAIN_ID = CHAIN_ID_ETHEREUM

# Safe multisig constants
SAFE_VERSION = "1.3.0"
SAFE_TX_GAS_BUFFER = 1.2  # 20% buffer for gas estimation

# Marketplace request types
REQUEST_TYPE_SINGLE = "single"
REQUEST_TYPE_BATCH = "batch"

# Payment method display names
PAYMENT_METHOD_NAMES = {
    "NATIVE": "Native Token",
    "OLAS_TOKEN": "OLAS Token",  # nosec B105 — display label, not a credential
    "USDC_TOKEN": "USDC Token",  # nosec B105 — display label, not a credential
    "NATIVE_NVM": "Native Token (NVM Subscription)",
    "TOKEN_NVM_USDC": "USDC Token (NVM Subscription)",  # nosec B105 — display label
}

# Tool schema field names
TOOL_FIELD_NAME = "name"
TOOL_FIELD_DESCRIPTION = "description"
TOOL_FIELD_INPUT = "input"
TOOL_FIELD_OUTPUT = "output"
TOOL_FIELD_TOOLS = "tools"
TOOL_FIELD_TOOL_NAME = "tool"

# Metadata field names
METADATA_FIELD_HASH = "metadata"
METADATA_FIELD_SERVICE_ID = "id"
METADATA_FIELD_DELIVERIES = "totalDeliveries"

# Event names
EVENT_DELIVER = "Deliver"
EVENT_REQUEST = "Request"
EVENT_DEPOSIT = "Deposit"

# The largest amount a contract can carry: every rate, cap and deposit is a uint256.
UINT256_MAX = 2**256 - 1
