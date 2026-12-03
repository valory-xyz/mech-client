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

"""Tests for the shared chain constants."""

from mech_client.utils.constants import (
    CHAIN_CONFIG_HELP,
    SUPPORTED_MARKETPLACE_CHAINS,
    chain_config_help,
)


def test_supported_marketplace_chains_include_arbitrum_celo_and_ethereum() -> None:
    """Test every marketplace chain is listed, in the order the help shows them."""
    assert SUPPORTED_MARKETPLACE_CHAINS == [
        "gnosis",
        "base",
        "polygon",
        "optimism",
        "robinhood",
        "arbitrum",
        "celo",
        "ethereum",
    ]


def test_chain_config_help_names_every_chain() -> None:
    """Test the --chain-config help lists the chains it is given."""
    assert chain_config_help(["gnosis", "celo"]) == (
        "Chain configuration name (gnosis, celo)."
    )
    assert CHAIN_CONFIG_HELP == (
        "Chain configuration name "
        "(gnosis, base, polygon, optimism, robinhood, arbitrum, celo, ethereum)."
    )
