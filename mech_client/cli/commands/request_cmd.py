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

"""Request command for sending AI task requests to mechs."""

import asyncio
import json
from typing import Any, Dict, List, Optional, cast, get_args

import click
from click import ClickException
from mech_client.cli.common import common_wallet_options, setup_wallet_command
from mech_client.cli.validators import (
    validate_amount,
    validate_chain_config,
    validate_ethereum_address,
)
from mech_client.domain.delivery import (
    FAULT_CLIENT,
    FAULT_MECH,
    RunFailure,
)
from mech_client.services.marketplace_service import (
    EXPLICIT_NONCE_DEADLINE_SECONDS,
    MarketplaceService,
    NONCE_MODE_EXPLICIT,
    NonceMode,
)
from mech_client.utils.errors.handlers import handle_cli_errors
from mech_client.utils.types import JSONValue
from mech_client.utils.validators import (
    validate_batch_sizes_match,
    validate_extra_attributes,
    validate_timeout,
)


def _dump(value: JSONValue) -> str:
    """
    Render a value parsed out of a delivered result file for CLI output.

    :param value: A value decoded from JSON, so always JSON-serialisable.
    :return: Indented JSON.
    """
    return json.dumps(value, ensure_ascii=True, indent=2, sort_keys=True)


def _format_delivery_output(delivery_data: JSONValue) -> str:
    """
    Format delivery data for CLI output with parity across delivery modes.

    :param delivery_data: Parsed content of the delivered result file.
    :return: The mech's answer, ready to print.
    """
    if delivery_data is None:
        return "unavailable — could not read the result file"

    if isinstance(delivery_data, dict) and "result" in delivery_data:
        result = delivery_data["result"]
        # Mechs store `result` as a JSON-encoded string; decode it so the
        # answer prints as itself rather than as an escaped blob.
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                return result
        return result if isinstance(result, str) else _dump(result)

    if isinstance(delivery_data, (dict, list)):
        return _dump(delivery_data)

    return str(delivery_data)


_FAULT_DESCRIPTIONS = {
    FAULT_CLIENT: (
        "client (the request could not be run as sent, so the mech charges the "
        "full signed cap)"
    ),
    FAULT_MECH: "mech (the mech could not complete the run)",
}


def _format_failed_delivery(
    request_id: str, failure: RunFailure, charged_rate: Optional[int]
) -> List[str]:
    """
    Describe a failed off-chain run: the mech's error, who caused it, the charge.

    :param request_id: The request the run was for.
    :param failure: The failure the mech reported.
    :param charged_rate: What the mech reported charging, if anything.
    :return: The lines to print.
    """
    charged = (
        "not reported"
        if charged_rate is None
        else f"{charged_rate} (base units of the mech's payment asset; the mech "
        "settles it on-chain later)"
    )
    fault = _FAULT_DESCRIPTIONS.get(failure.fault or "", "not reported")
    return [
        f"  Request {request_id} failed: {failure.error}",
        f"    Fault: {fault}",
        f"    Charged: {charged}",
    ]


@click.command()
@click.option(
    "--prompts",
    type=str,
    multiple=True,
    required=True,
    help="One or more prompts to send as AI task requests.",
)
@click.option(
    "--priority-mech",
    type=str,
    help="Priority mech address to use for the request (0x...).",
)
@click.option(
    "--use-prepaid",
    type=bool,
    help="Use prepaid balance instead of per-request payment.",
)
@click.option(
    "--use-offchain",
    type=bool,
    help="Use offchain mech (URL discovered from on-chain metadata).",
)
@click.option(
    "--auto-deposit",
    is_flag=True,
    default=False,
    help=(
        "On an offchain HTTP 402, top up the prepaid balance and retry. "
        "Trusts the mech's reported shortfall, capped at 10x the signed "
        "max_delivery_rate; above that the request is refused so the user "
        "can deposit manually."
    ),
)
@click.option(
    "--nonce-mode",
    type=click.Choice(list(get_args(NonceMode))),
    default=NONCE_MODE_EXPLICIT,
    show_default=True,
    help=(
        "How offchain requests are numbered; see 'Offchain Requests' in the "
        "docs. Offchain only."
    ),
)
@click.option(
    "--deadline-seconds",
    type=click.IntRange(min=1),
    default=EXPLICIT_NONCE_DEADLINE_SECONDS,
    show_default=True,
    help=(
        "How long an explicit-nonce request stays settleable, from the latest "
        "block. Offchain explicit only."
    ),
)
@click.option(
    "--max-cost",
    type=str,
    default=None,
    help=(
        "The most to pay per request, in base units of the Mech's payment "
        "asset. Off-chain it is the cap signed into the request; on-chain the "
        "Mech's fixed charge must be at or below it. See 'Choosing a cap' in "
        "the docs."
    ),
)
@click.option(
    "--tools",
    type=str,
    multiple=True,
    help="One or more tool identifiers (must match number of prompts).",
)
@click.option(
    "--extra-attribute",
    type=str,
    multiple=True,
    help="Extra attribute (key=value) to be included in request metadata.",
    metavar="KEY=VALUE",
)
@click.option(
    "--retries",
    type=int,
    help="Number of retries for sending a transaction.",
)
@click.option(
    "--timeout",
    type=float,
    help="Timeout in seconds to wait for the transaction.",
)
@click.option(
    "--sleep",
    type=float,
    help="Sleep duration in seconds before retrying the transaction.",
)
@common_wallet_options
@click.pass_context
@handle_cli_errors
# pylint: disable=too-many-arguments,too-many-locals,too-many-statements,unused-argument
def request(
    ctx: click.Context,
    prompts: tuple,
    priority_mech: str,
    chain_config: str,
    use_prepaid: bool,
    use_offchain: bool,
    auto_deposit: bool,
    nonce_mode: str,
    deadline_seconds: int,
    max_cost: Optional[str],
    key: Optional[str],
    tools: Optional[tuple],
    extra_attribute: Optional[List[str]] = None,
    retries: Optional[int] = None,
    timeout: Optional[float] = None,
    sleep: Optional[float] = None,
) -> None:
    r"""Send an AI task request to a mech on-chain.

    Sends one or more prompts to AI mechs via the Mech Marketplace contract.
    Supports batch requests (multiple prompts/tools), various payment methods
    (native, token, prepaid, NVM subscription), and both on-chain and
    off-chain delivery.

    Examples:
      # Single request with native payment
      mechx request --prompts "Summarize this" --tools openai-gpt-4 \
        --chain-config gnosis

      # Batch request with prepaid balance
      mechx request --prompts "Prompt 1" --prompts "Prompt 2" \
        --tools tool1 --tools tool2 --use-prepaid --chain-config gnosis

    :param ctx: Click context (carries client_mode flag from the parent group).
    :param prompts: One or more prompt strings to send (one per request in a batch).
    :param priority_mech: Address of the mech to prioritise for the request.
    :param chain_config: Chain configuration name (gnosis, base, polygon, optimism, robinhood, arbitrum, celo).
    :param use_prepaid: Use the marketplace prepaid balance instead of per-request payment.
    :param use_offchain: Route delivery off-chain (auto-discovered URL); implies prepaid.
    :param auto_deposit: On an offchain HTTP 402, top up the prepaid balance and retry.
    :param nonce_mode: ``explicit`` or ``sequential``, see :data:`NonceMode`.
    :param deadline_seconds: Settlement window of an explicit request, from the latest block.
    :param max_cost: The most to pay per request, in base units of the Mech's payment asset.
    :param key: Optional path to a private-key file (required in client mode).
    :param tools: One or more tool names matching ``prompts`` positionally.
    :param extra_attribute: Optional ``key=value`` extras attached to each request.
    :param retries: Number of retries when sending a transaction.
    :param timeout: Per-request timeout (seconds) waiting for delivery.
    :param sleep: Sleep duration (seconds) between retry attempts.
    """
    # Validate chain config
    validated_chain = validate_chain_config(chain_config)

    # Validate and parse extra attributes
    extra_attributes_dict: Dict[str, Any] = {}
    if extra_attribute:
        for pair in extra_attribute:
            if "=" not in pair:
                raise ClickException(
                    f"Invalid extra attribute format: {pair!r}\n"
                    f"Expected format: key=value"
                )
            k, v = pair.split("=", 1)
            extra_attributes_dict[k] = v
        # Validate extra attributes structure
        extra_attributes_dict = validate_extra_attributes(extra_attributes_dict)

    # Validate timeout if provided
    if timeout is not None:
        timeout = validate_timeout(timeout)

    max_cost_units = (
        validate_amount(max_cost, "max-cost") if max_cost is not None else None
    )

    # Process flags
    use_offchain = use_offchain or False
    use_prepaid = use_prepaid or use_offchain

    # Validate tools
    if not tools:
        raise ClickException(
            "Tools are required. Use --tools flag to specify one or more tools."
        )

    # Validate batch sizes match
    validate_batch_sizes_match(list(prompts), list(tools))

    # Validate priority_mech address
    if priority_mech:
        validate_ethereum_address(priority_mech, "Priority mech address")

    # Setup wallet command (agent mode detection, key loading, etc.)
    wallet_ctx = setup_wallet_command(ctx, validated_chain, key)

    # Create marketplace service
    service = MarketplaceService(
        chain_config=validated_chain,
        agent_mode=wallet_ctx.agent_mode,
        crypto=wallet_ctx.crypto,
        safe_address=wallet_ctx.safe_address,
        ethereum_client=wallet_ctx.ethereum_client,
    )

    # Send request
    click.echo("\nSending marketplace request...")
    result = asyncio.run(
        service.send_request(
            prompts=prompts,
            tools=tools,  # type: ignore
            priority_mech=priority_mech,
            use_prepaid=use_prepaid,
            use_offchain=use_offchain,
            auto_deposit=auto_deposit,
            extra_attributes=extra_attributes_dict,
            timeout=timeout,
            nonce_mode=cast(NonceMode, nonce_mode),
            deadline_seconds=deadline_seconds,
            max_cost=max_cost_units,
        )
    )

    # Display results
    click.echo(f"\n✓ Transaction hash: {result['tx_hash']}")
    click.echo(f"✓ Request IDs: {result['request_ids']}")
    deliveries = result.get("deliveries") or {}
    delivered = {rid: d for rid, d in deliveries.items() if d.failure is None}
    failed = {rid: d for rid, d in deliveries.items() if d.failure is not None}
    if delivered:
        click.echo("\n✓ Delivery results:")
        for request_id, delivery in delivered.items():
            click.echo(
                f"  Request {request_id}: {_format_delivery_output(delivery.data)}"
            )
            if delivery.url:
                click.echo(f"    Result file: {delivery.url}")
            if delivery.actual_delivery_rate is not None:
                click.echo(
                    f"    Reported charge: {delivery.actual_delivery_rate} (base "
                    f"units of the mech's payment asset, at or below the signed "
                    f"cap; the mech settles it on-chain later)"
                )
    if failed:
        click.echo("\n✗ Failed runs:")
        for request_id, delivery in failed.items():
            for line in _format_failed_delivery(
                request_id,
                cast(RunFailure, delivery.failure),
                delivery.actual_delivery_rate,
            ):
                click.echo(line)
        raise ClickException(
            f"{len(failed)} of {len(deliveries)} request(s) failed; see the "
            f"failed runs above."
        )
