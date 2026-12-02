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

"""Base service class for transaction services."""

from dataclasses import asdict
from typing import Optional

from aea_ledger_ethereum import EthereumApi, EthereumCrypto
from mech_client.domain.execution import ExecutorFactory, TransactionExecutor
from mech_client.domain.signing import LocalSigner, Signer
from mech_client.infrastructure.config import MechConfig, get_mech_config
from safe_eth.eth import EthereumClient


class BaseTransactionService:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """
    Base class for services that execute blockchain transactions.

    Provides common initialization for:
    - Chain configuration and mech config loading
    - Ethereum API creation from ledger config
    - Transaction executor setup (agent mode or client mode)
    - Signer and address management

    Signing is routed through a :class:`Signer`. Pass ``signer=`` to keep the
    private key out of the mech-client process (external signer service), or
    ``crypto=`` to sign locally as before.

    Subclasses should call super().__init__() first, then add their own
    specific initialization.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        chain_config: str,
        agent_mode: bool,
        crypto: Optional[EthereumCrypto] = None,
        safe_address: Optional[str] = None,
        ethereum_client: Optional[EthereumClient] = None,
        signer: Optional[Signer] = None,
        rpc_url: Optional[str] = None,
    ):
        """
        Initialize base transaction service.

        :param chain_config: Chain configuration name (gnosis, base, polygon, optimism, robinhood, arbitrum, celo)
        :param agent_mode: True for agent mode (Safe), False for client mode (EOA)
        :param crypto: Ethereum crypto object for local signing (alternative to signer)
        :param safe_address: Safe address (required for agent mode)
        :param ethereum_client: Ethereum client (required for agent mode)
        :param signer: Signer for externalized signing (alternative to crypto)
        :param rpc_url: RPC endpoint for this service; None reads
            MECHX_CHAIN_RPC, then the operate config (agent mode), then mechs.json
        :raises ValueError: If neither crypto nor signer is provided
        """
        if crypto is None and signer is None:
            raise ValueError("Either a crypto object or a signer is required")

        self.chain_config = chain_config
        self.agent_mode = agent_mode
        self.safe_address = safe_address
        self.ethereum_client = ethereum_client
        self.rpc_url = rpc_url

        # Load configuration (pass agent_mode to load RPC from operate config in agent mode)
        self.mech_config: MechConfig = get_mech_config(
            chain_config, agent_mode=agent_mode, rpc_url=rpc_url
        )
        self.ledger_api = EthereumApi(**asdict(self.mech_config.ledger_config))

        # Resolve the signer (injected, or local default around crypto)
        if signer is None:
            signer = LocalSigner(crypto, self.ledger_api)
        self.signer: Signer = signer

        # Create executor
        self.executor: TransactionExecutor = ExecutorFactory.create(
            agent_mode=agent_mode,
            ledger_api=self.ledger_api,
            safe_address=safe_address,
            ethereum_client=ethereum_client,
            signer=self.signer,
        )
