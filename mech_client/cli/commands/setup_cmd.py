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

"""Setup command for agent mode configuration."""

from pathlib import Path

import click
from click import ClickException
from mech_client.cli.validators import validate_chain_config
from mech_client.services.setup_service import SetupService
from mech_client.utils.constants import chain_config_help
from mech_client.utils.errors.handlers import handle_cli_errors

CURR_DIR = Path(__file__).resolve().parent.parent.parent
CHAIN_TO_TEMPLATE = {
    "gnosis": CURR_DIR / "templates" / "mech_client_gnosis.json",
    "base": CURR_DIR / "templates" / "mech_client_base.json",
    "polygon": CURR_DIR / "templates" / "mech_client_polygon.json",
    "optimism": CURR_DIR / "templates" / "mech_client_optimism.json",
    "robinhood": CURR_DIR / "templates" / "mech_client_robinhood.json",
    "arbitrum": CURR_DIR / "templates" / "mech_client_arbitrum.json",
    "celo": CURR_DIR / "templates" / "mech_client_celo.json",
    "ethereum": CURR_DIR / "templates" / "mech_client_ethereum.json",
}


@click.command()
@click.option(
    "--chain-config",
    type=str,
    required=True,
    help=chain_config_help(CHAIN_TO_TEMPLATE),
)
@handle_cli_errors
def setup(chain_config: str) -> None:
    """Setup agent mode for on-chain interactions via Safe multisig.

    Agent mode registers your interactions as an Olas protocol agent and uses
    a Safe multisig wallet for enhanced security. This is the recommended mode
    for all chains.

    Example: mechx setup --chain-config gnosis

    :param chain_config: Chain configuration name.
    """
    # Validate chain config
    validated_chain = validate_chain_config(chain_config)

    # Get template path
    template = CHAIN_TO_TEMPLATE.get(validated_chain)
    if template is None:
        supported_chains = ", ".join(CHAIN_TO_TEMPLATE.keys())
        raise ClickException(
            f"Agent mode not supported for chain: {validated_chain!r}\n\n"
            f"Supported chains: {supported_chains}"
        )

    # Create setup service and run setup
    setup_service = SetupService(validated_chain, template)

    click.echo(f"Setting up agent mode for {validated_chain}...")
    setup_service.setup()

    # Display wallet information
    if setup_service.display_wallets() is None:
        raise ClickException(
            f"Agent mode setup ran for {validated_chain}, but the wallet summary "
            "could not be read (see the error above). Check the Safe and agent "
            "addresses before funding them."
        )
