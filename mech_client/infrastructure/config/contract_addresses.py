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

"""Contract addresses for mech marketplace and payment systems.

This module provides chain ID to contract address mappings for:
- Balance tracker contracts (native, OLAS, USDC)
- Payment token contracts (OLAS, USDC)

Chain IDs:
- 100: Gnosis
- 137: Polygon
- 8453: Base
- 10: Optimism
- 4663: Robinhood (its USDC payment type uses USDG)
- 42161: Arbitrum
- 42220: Celo
- 1: Ethereum
"""

from typing import Dict

# Balance tracker contracts for native token payments
CHAIN_TO_NATIVE_BALANCE_TRACKER: Dict[int, str] = {
    100: "0x21cE6799A22A3Da84B7c44a814a9c79ab1d2A50D",  # Gnosis
    42161: "0x26Ea2dC7ce1b41d0AD0E0521535655d7a94b684c",  # Arbitrum
    137: "0xc096362fa6f4A4B1a9ea68b1043416f3381ce300",  # Polygon
    8453: "0xB3921F8D8215603f0Bd521341Ac45eA8f2d274c1",  # Base
    42220: "0x2E008211f34b25A7d7c102403c6C2C3B665a1abe",  # Celo
    1: "0x528befb0F8c6a988C9F42345DA6d053d66b3B9B6",  # Ethereum
    10: "0x4Cd816ce806FF1003ee459158A093F02AbF042a8",  # Optimism
    4663: "0x1d79e0a600B61FAC1B8F40c27347e48962Ed2f23",  # Robinhood
}

# Balance tracker contracts for OLAS token payments
CHAIN_TO_TOKEN_BALANCE_TRACKER_OLAS: Dict[int, str] = {
    100: "0x53Bd432516707a5212A70216284a99A563aAC1D1",  # Gnosis
    42161: "",  # Arbitrum (not supported)
    137: "0x1521918961bDBC9Ed4C67a7103D5999e4130E6CB",  # Polygon
    8453: "0x43fB32f25dce34EB76c78C7A42C8F40F84BCD237",  # Base
    42220: "",  # Celo (not supported)
    1: "",  # Ethereum (not supported)
    10: "0x70A0D93fb0dB6EAab871AB0A3BE279DcA37a2bcf",  # Optimism
    4663: "",  # Robinhood (not supported)
}

# Balance tracker contracts for USDC token payments
CHAIN_TO_TOKEN_BALANCE_TRACKER_USDC: Dict[int, str] = {
    100: "",  # Gnosis (not supported)
    42161: "0xa987Fe40034AaD2EbB0E01B22DFc57f20C87F949",  # Arbitrum
    137: "0x5C50ebc17d002A4484585C8fbf62f51953493c0B",  # Polygon
    8453: "0x0443C55e151dBA13fae079518F9dd01ff9c21CB2",  # Base
    42220: "0x97371B1C0cDA1D04dFc43DFb50a04645b7Bc9BEe",  # Celo
    1: "0x897aee2e6F3d37740D334C55Caea2e0caC82aa14",  # Ethereum
    10: "0xA123748Ce7609F507060F947b70298D0bde621E6",  # Optimism
    4663: "0xEB5638eefE289691EcE01943f768EDBF96258a80",  # Robinhood (USDG)
}

# OLAS token addresses by chain
CHAIN_TO_PRICE_TOKEN_OLAS: Dict[int, str] = {
    100: "0xcE11e14225575945b8E6Dc0D4F2dD4C570f79d9f",  # Gnosis
    42161: "",  # Arbitrum (not supported)
    137: "0xFEF5d947472e72Efbb2E388c730B7428406F2F95",  # Polygon
    8453: "0x54330d28ca3357F294334BDC454a032e7f353416",  # Base
    42220: "",  # Celo (not supported)
    1: "",  # Ethereum (not supported)
    10: "0xFC2E6e6BCbd49ccf3A5f029c79984372DcBFE527",  # Optimism
    4663: "",  # Robinhood (not supported)
}

# USDC token addresses by chain
CHAIN_TO_PRICE_TOKEN_USDC: Dict[int, str] = {
    100: "",  # Gnosis (not supported)
    42161: "0xaf88d065e77c8cC2239327C5EDb3A432268e5831",  # Arbitrum
    137: "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",  # Polygon
    8453: "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",  # Base
    42220: "0xcebA9300f2b948710d2653dD7B07f33A8B32118C",  # Celo
    1: "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",  # Ethereum
    10: "0x0b2C639c533813f4Aa9D7837CAf62653d097Ff85",  # Optimism
    4663: "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168",  # Robinhood (USDG)
}
