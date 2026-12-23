# Mech Client

[![PyPI](https://img.shields.io/pypi/v/mech-client)](https://pypi.org/project/mech-client/)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/mech-client)](https://pypi.org/project/mech-client/)
[![PyPI - Wheel](https://img.shields.io/pypi/wheel/mech-client)](https://pypi.org/project/mech-client/)
[![License](https://img.shields.io/pypi/l/mech-client)](https://github.com/valory-xyz/mech-client/blob/main/LICENSE)
[![Downloads](https://img.shields.io/pypi/dm/mech-client)](https://pypi.org/project/mech-client/)

[![Sanity checks and tests](https://github.com/valory-xyz/mech-client/actions/workflows/workflow.yml/badge.svg?branch=main)](https://github.com/valory-xyz/mech-client/actions/workflows/workflow.yml)
[![Coverage](https://img.shields.io/codecov/c/github/valory-xyz/mech-client)](https://codecov.io/gh/valory-xyz/mech-client)
[![flake8](https://img.shields.io/badge/lint-flake8-yellow)](https://flake8.pycqa.org)
[![mypy](https://img.shields.io/badge/static%20check-mypy-blue)](https://github.com/python/mypy)
[![Black](https://img.shields.io/badge/code%20style-black-black)](https://github.com/psf/black)
[![bandit](https://img.shields.io/badge/security-bandit-lightgrey)](https://github.com/PyCQA/bandit)

A client to interact with Mechs - AI agents providing services - on the [Olas Marketplace](https://olas.network/mech-marketplace). It allows users to post requests for AI tasks on-chain, and get their result delivered.

## Requirements

- Python >=3.10, <3.12 (Python 3.10 or 3.11)

## Developing, running and deploying Mechs and Mech tools

The easiest way to create, run, deploy and test your own Mech and Mech tools is to follow the Mech and Mech tool docs [here](https://stack.olas.network/mech-tools-dev/). The [Mech tools dev repo](https://github.com/valory-xyz/mech-tools-dev) used in those docs greatly simplifies the development flow and dev experience.

Only continue reading this README if you know what you are doing and you are specifically interested in this repo.

## Quickstart Guide
For a fast and straightforward setup, follow the instructions provided on the website [here](https://build.olas.network/hire). 
This guide will walk you through the essential steps to get up and running without requiring an in-depth understanding of the system.

## Installation

Find the latest available release on [PyPi](https://pypi.org/project/mech-client/).

We recommend that you create a virtual Python environment using [uv](https://docs.astral.sh/uv/). Set up your virtual environment as follows:

```bash
uv init my_project
cd my_project
uv add mech-client
```

Alternatively, you can also install the Mech Client in your local Python installation:

```bash
pip install mech-client
```

If you require to use the Mech Client programmatically, please see [this section](#programmatic-usage) below.

## CLI Usage

Display the available options:

```bash
mechx --help
```

```bash
Usage: mechx [OPTIONS] COMMAND [ARGS]...

  Command-line tool for interacting with AI Mechs on-chain.

  Mech Client enables you to send AI task requests to on-chain AI agents
  (mechs) via the Olas (Mech) Marketplace. Supports multiple payment methods,
  tool discovery, and both agent mode (Safe multisig) and client mode (EOA).

Options:
  --version      Show the version and exit.
  --client-mode  Enables client mode (EOA-based). Default is agent mode (Safe-
                 based).
  --help         Show this message and exit.

Commands:
  deposit       Manage prepaid balance deposits.
  ipfs          IPFS utility operations.
  mech          Manage and query AI mechs on the marketplace.
  request       Send an AI task request to a mech on-chain.
  setup         Setup agent mode for on-chain interactions via Safe...
  subscription  Manage Nevermined (NVM) subscriptions.
  tool          Manage and query mech tools.

```

## Mech Marketplace

Learn more about mech marketplace [here](https://olas.network/mech-marketplace)

### Terms

Each Mech is run by its own operator.

Mechs operated by Valory are subject to the [Valory Mech Terms](https://www.valory.xyz/terms/mechs). When you send a request to one, `mechx request` states this before anything is signed. For a Mech run by someone else, or one the check could not identify, it shows the terms link that Mech's operator published, as published: those terms are that operator's to state, not ours. A check that could not complete is logged as a warning. The terms link a Mech publishes in the `termsUrl` field of its on-chain metadata is shown in the Terms column of `mechx mech list`, as published and not endorsed, when it is a plain `https` link.

**Checking who operates a Mech.** Valory creates one DNS record under `mech.valory.xyz` for each Mech it operates, so a Mech is operated by Valory if its own name there resolves. The name is the Mech address without `0x`, a hyphen, then the chain id:

```bash
dig +short c05e7412439bd7e91730a6880e18d5d5873f632c-100.mech.valory.xyz
```

An address back means Valory operates that Mech, and no such name means it does not. The answer does not depend on the Mech being up. If a name you make up at random also resolves, the zone is answering every name and the result tells you nothing; `mechx` checks for this and treats it as a no. A lookup that fails or times out is also a no, and `mechx` logs a warning so it is not mistaken for a real answer. `mechx mech list` runs the check for you and marks the confirmed ones in its Operator column.

The check trusts your DNS resolver. The lookup is not DNSSEC-validated, so a resolver or network that forges the answer for that one name could make a Mech look Valory operated.

### Who runs a Mech, and how it has behaved

Before paying a Mech you can ask who runs it and what its record is:

```bash
mechx mech info --chain-config gnosis --address 0xc05e7412439bd7e91730a6880e18d5d5873f632c
```

The report is built from the Mech's published manifest and the marketplace subgraph, and it fails closed: a manifest that cannot be read gives no report rather than a partial one, and anything not verified says so.

- **Operator.** The manifest may name its operator (`operator.domain` and `operator.name`). The domain is the identity: it is marked verified only when `https://<domain>/.well-known/agent-registration.json` lists the Mech's ERC-8004 agent id for the chain's identity registry. The name is never checked and is reported as `claimed_name`, the operator's own words, so a verified `valory-mechs.xyz` calling itself "Valory AG" proves only the domain. The agent id comes from the service registry subgraph; it is not the Olas service id except by coincidence. The manifest must name the exact host that serves the proof: redirects are not followed, so a domain that redirects, as `valory.xyz` does to `www.valory.xyz`, is reported as redirecting and stays unverified. A proof that cannot be fetched leaves the domain unverified, with the reason, and is fetched again next time rather than remembered as a no. The domain must be a bare lowercase hostname and every link an `https` URL with a host, or the field is treated as unpublished.
- **Benchmarks.** Each tool may carry a benchmark link (`toolMetadata.<tool>.benchmark.url`). The report passes the link on as the operator's claim. It never shows a figure, checked or not.
- **Delivery record.** `receivedRequests`, `selfDeliveredFromReceived` and `deliveredByOthersFromReceived` from the marketplace subgraph, plus the Mech's age from its creation block. The counters cover requests made on-chain and off-chain requests the Mech settled on-chain, and cannot be split by path. An off-chain request that was never delivered appears nowhere on-chain.
- **Payment.** The payment method (native, OLAS, USDC, or a subscription), with no price. The Mech contract quotes the charge at request time, and its maximum delivery rate is only a ceiling a Mech may charge less than. When the manifest publishes an expected cost per tool (`toolMetadata.<tool>.expectedCost`, with `asset` and a decimal-string `amount` in base units), the report passes it on under `payment.expected_costs` as the operator's estimate for choosing a cap; it is never a charge.

`mechx mech info` prints the report as JSON. For library users, `ToolManager.mech_report(mech_address, metadata)` returns the same report as data, a superset of `terms_report`. `ToolManager.mech_report_or_terms(mech_address, metadata)` is the one to call before paying: it falls back to the terms alone, with `report_note`, when the manifest or the Mech's record cannot be read. The subgraph reads a report makes time out after 10 seconds each, and each read of the domain proof after 5.

Gnosis, Optimism and Robinhood have registry defaults. Base and Polygon require `MECHX_REGISTRY_BASE_SQUID_URL` / `MECHX_REGISTRY_POLYGON_SQUID_URL`. `MECHX_REGISTRY_SUBGRAPH_URL` overrides the endpoint but not its configured dialect.

### Supported Chains

**Supported chains:** `gnosis`, `base`, `polygon`, `optimism`, `robinhood`, `arbitrum`, `celo`, `ethereum`

All commands require `--chain-config` with one of these chain names.

| Chain | Marketplace | Agent Mode | Native Payment | NVM Subscriptions | OLAS Payments | USDC Payments |
|-------|-------------|------------|----------------|-------------------|---------------|---------------|
| Gnosis | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| Base | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Polygon | ✅ | ✅ | ✅ | ❌ | ✅ | ✅ |
| Optimism | ✅ | ✅ | ✅ | ❌ | ✅ | ✅ |
| Robinhood | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ (USDG) |
| Arbitrum | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ |
| Celo | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ |
| Ethereum | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ |

**Notes:**
- **Marketplace**: Chains with marketplace contracts deployed. All supported chains have marketplace support.
- **Agent Mode**: Gnosis, Base, Polygon, Optimism, Robinhood, Arbitrum, Celo and Ethereum support on-chain agent registration via `setup`.
- **Native Payment**: Chains that support `deposit native` command for prepaid native token deposits.
- **NVM Subscriptions**: Chains that support `subscription purchase` command for Nevermined subscription-based payments (Gnosis, Base only).
- **OLAS/USDC Payments**: Chains that support `deposit token` command with OLAS or USDC tokens. On Robinhood the USDC payment type uses USDG, so `--token-type usdc` deposits USDG. Arbitrum, Celo and Ethereum take no OLAS yet: no OLAS mech can be created on their marketplaces.
- **Subgraph**: Gnosis, Optimism and Robinhood have default indexer URLs; Base and Polygon require `MECHX_MARKETPLACE_BASE_SQUID_URL` / `MECHX_MARKETPLACE_POLYGON_SQUID_URL`. Robinhood's is the marketplace squid (SQD), which takes a different query syntax that mech-client handles for you. Arbitrum, Celo and Ethereum have no default indexer yet: `mech list` and `mech info` there need `MECHX_SUBGRAPH_URL` (and `MECHX_REGISTRY_SUBGRAPH_URL`). On the other chains `MECHX_SUBGRAPH_URL` is optional and only overrides the default.

### Set up agent mode for on-chain interactions

There are two modes you can use the mechx for on-chain interactions. Currently `agent-mode` is supported on Gnosis, Base, Polygon, Optimism and Robinhood.

-   _agent mode_ (Recommended): This allows to register your on-chain interactions as agent on the olas protocol and allows for A2A activity to be reflected on the client
-   _client mode_: Simple on-chain interations using EOA

```bash
cp .example.env .env
```

📝 For better reliability, it is recommended to use a stable third-party RPC provider.

```bash
mechx setup --chain-config <chain_config>
```

⚠️ Note: Run `setup` for each chain you interact with, and ensure your `.env` file has the correct RPC endpoint.

### Generate Mech requests

#### List marketplace mechs

To list the top marketplace mechs based on deliveries, use the `mech list` command. You can specify the chain you want to query. Please note that only the first 20 mechs sorted by number of deliveries will be shown.

**Note:** Gnosis, Optimism and Robinhood have default indexer URLs; Base and Polygon require `MECHX_MARKETPLACE_BASE_SQUID_URL` / `MECHX_MARKETPLACE_POLYGON_SQUID_URL` (on Robinhood, the marketplace squid). You can optionally override the default by setting:

```bash
export MECHX_SUBGRAPH_URL=<your-custom-subgraph-url>
```

Supported marketplace chains: gnosis, base, polygon, optimism

```bash
mechx mech list --chain-config gnosis
```

You can also find available Mechs [here](https://marketplace.olas.network/)

#### Usage

The basic usage of the Mech Client is as follows.

```bash
mechx request --prompts <prompt> --priority-mech <priority mech address> --tools openai-gpt-3.5-turbo --chain-config <chain_config>
```

The Mech Client can also be used to send batch requests. There are couple of different ways to achieve this:

```bash
mechx request --prompts={<prompt-1>,<prompt-2>} --priority-mech <priority mech address> --tools={<tool-1>,<tool-2>} --chain-config <chain_config>
```

or <br>

```bash
mechx request --prompts <prompt-1> --prompts <prompt-2> --priority-mech <priority mech address> --tools <tool-1> --tools <tool-2> --chain-config <chain_config>
```

Additionally other options are available and their usage is listed below:

`--use-prepaid <bool>`: use the prepaid method to send requests to a Mech via the Mech Marketplace. Defaults to False. <br>
`--use-offchain <bool>`: use the off-chain method to send requests to a Mech via the Mech Marketplace. Defaults to False. <br>
`--nonce-mode <explicit|sequential>`: how off-chain requests are numbered, see [Offchain Requests](#offchain-requests). Defaults to explicit. <br>
`--max-cost <amount>`: the most to pay per request, in base units of the Mech's payment asset. See [Choosing a cap](https://github.com/valory-xyz/mech-client/blob/main/docs/index.md#choosing-a-cap) in the docs.

An off-chain request is signed with a cap you set: `--max-cost`, or by default twice the expected cost the Mech publishes for the tool in its manifest, or the Mech's advertised maximum (`maxDeliveryRate`) when it publishes none. A Mech with dynamic pricing on charges its actual cost at delivery, at or below the cap, and what it does not charge stays in your marketplace balance; a Mech with it off charges the full cap. An on-chain request pays the Mech's advertised `maxDeliveryRate`; with `--max-cost` below it the request is refused before it is sent.

#### Understanding Payment Types

**Important:** The payment type is determined by the mech's smart contract, not by the user. When you send a request, the client automatically detects the mech's payment type and handles the appropriate payment flow.

There are **5 payment types** supported:

| Payment Type | Description | Payment Method |
|--------------|-------------|----------------|
| **NATIVE** | Per-request native token payment | Sends native tokens (xDAI, ETH, MATIC) with transaction |
| **OLAS_TOKEN** | Per-request OLAS token payment | Approves & transfers OLAS tokens |
| **USDC_TOKEN** | Per-request USDC token payment | Approves & transfers USDC tokens |
| **NATIVE_NVM** | NVM subscription with native token | Validates subscription NFT (no per-request payment) |
| **TOKEN_NVM_USDC** | NVM subscription with USDC token | Validates subscription NFT (no per-request payment) |

**How it works:**

1. **Request command detects mech's payment type** - The client queries the mech's contract to determine how it accepts payment
2. **Client handles payment automatically** - Based on the payment type, the client either:
   - Sends native tokens with the transaction (NATIVE)
   - Approves and transfers ERC20 tokens (OLAS_TOKEN, USDC_TOKEN)
   - Validates your subscription NFT (NATIVE_NVM, TOKEN_NVM_USDC)
3. **You can use prepaid balance** - With `--use-prepaid` flag, the marketplace deducts from your prepaid balance instead of per-request payment (works for non-subscription mechs)

**Payment flow examples:**

```bash
# NATIVE payment mech (detected automatically)
mechx request --prompts "test" --tools openai-gpt-4 --chain-config gnosis
# → Sends xDAI with transaction

# OLAS_TOKEN payment mech (detected automatically)
mechx request --prompts "test" --tools openai-gpt-4 --chain-config gnosis
# → Approves OLAS → Sends request

# Using prepaid balance (any non-subscription mech)
mechx request --prompts "test" --tools openai-gpt-4 --use-prepaid --chain-config gnosis
# → Deducts from prepaid balance

# NVM subscription mech (detected automatically)
# First purchase subscription:
mechx subscription purchase --chain-config gnosis
# Then make unlimited requests:
mechx request --prompts "test" --tools openai-gpt-4 --chain-config gnosis
# → Validates subscription NFT
```

##### Prepaid Requests

You can deposit funds to your prepaid balance on the marketplace, then use `--use-prepaid` flag to pay from this balance instead of per-request payments. This works for non-subscription mechs only.

**Deposit native tokens (for NATIVE payment mechs):**

```bash
mechx deposit native <amount> --chain-config <chain_config>
```

**Deposit ERC20 tokens (for OLAS_TOKEN or USDC_TOKEN payment mechs):**

```bash
# Deposit OLAS tokens (amount in wei, 18 decimals)
mechx deposit token <amount> --chain-config <chain_config> --token-type olas

# Deposit USDC tokens (amount in smallest unit, 6 decimals)
mechx deposit token <amount> --chain-config <chain_config> --token-type usdc
```

**Note:** The `--token-type` parameter is required and must be explicitly specified.

**NVM Subscriptions (for NATIVE_NVM or TOKEN_NVM_USDC payment mechs):**

For mechs using NVM subscriptions, purchase a subscription upfront to enable unlimited requests during the subscription period:

```bash
mechx subscription purchase --chain-config <chain_config>
```

After purchasing, you can make requests without per-request payments. The marketplace validates your subscription NFT automatically.

⚠️ To ensure optimal performance and reliability when using `subscription purchase`, it is advisable to use a custom RPC provider as public RPC endpoints may be rate-limited or unreliable under high usage. You can configure your custom RPC URL in your environment variables using

```bash
export MECHX_CHAIN_RPC=
```

##### Offchain Requests

The offchain URL is automatically discovered from the mech's on-chain metadata. No additional configuration is required — simply use the `--use-offchain` flag:

```bash
mechx request --prompts "test" --tools openai-gpt-4 --use-offchain true --chain-config gnosis
```

The client queries the mech's `ComplementaryServiceMetadata` contract to find the `url` field published by the mech operator, then sends requests to that endpoint.

Each off-chain request is signed with a nonce, `explicit` (a random per-request nonce, the default) or `sequential` (the marketplace counter). See [Offchain Requests](https://github.com/valory-xyz/mech-client/blob/main/docs/index.md#offchain-requests) in the docs for how the two behave and when the client falls back from one to the other.

The Mech reports the charge it will settle with the delivery. The CLI prints it as `Reported charge: <amount>` under the answer, in the base units of the Mech's payment asset, and the library returns it as `DeliveryResult.actual_delivery_rate` (`None` when the Mech reports none, which is always the case for on-chain delivery). It is what the Mech reports when it answers; the Mech settles it on-chain afterwards, and a request that is never settled is not charged.

A failed run is also charged and settled on-chain. The CLI lists it under `Failed runs` as `Request <id> failed: <error>`, followed by `Fault:` and `Charged:`, and exits non-zero; the library returns it as `DeliveryResult.failure` (`RunFailure` with `error` and `fault`) with the charge in `actual_delivery_rate`. A `client` fault means the request could not be run as sent (for example an unknown tool), and the Mech charges the full signed cap. A `mech` fault means the Mech could not complete the run; what it charges depends on the Mech's settings and is shown on the `Charged:` line. Before sending, the client refuses a prompt that is not a string, an empty tool, a tool the Mech's manifest does not list, and an `--extra-attribute` that sets `prompt` or `tool`. A cap below the Mech's minimum charge is refused by the Mech with nothing charged, and the client prints the minimum to pass as `--max-cost`.

### List tools available for a mech

To list the tools available for a specific marketplace mech, use the `tool list` command. You can specify an AI Agent ID to get tools for a specific mech.

```bash
mechx tool list 1722 --chain-config gnosis
```

```bash
You will see an output like this:
+---------------------------------------------+-----------------------------------------------+
| Tool Name                                   | Unique Identifier                             |
+=============================================+===============================================+
| claude-prediction-offline                   | 1722-claude-prediction-offline                |
+---------------------------------------------+-----------------------------------------------+
| claude-prediction-online                    | 1722-claude-prediction-online                 |
+---------------------------------------------+-----------------------------------------------+
| deepmind-optimization                       | 1722-deepmind-optimization                    |
+---------------------------------------------+-----------------------------------------------+
```

### Get Tool Description

To get the description of a specific tool, use the ` tool describe` command. You need to specify the unique identifier of the tool.

```bash
mechx  tool describe <unique_identifier> --chain-config <chain_config>
```

Example usage:

```bash
mechx  tool describe 1722-openai-gpt-4 --chain-config gnosis
```

You will see an output like this:

```bash
Description for tool 1722-openai-gpt-4: Performs a request to OpenAI's GPT-4 model.
```

### Get Tool Input/Output Schema

To get the input/output schema of a specific tool, use the `tool schema` command. You need to specify the unique identifier of the tool.

```bash
mechx tool schema <unique_identifier> --chain-config <chain_config>
```

Example usage:

```bash
mechx tool schema 1722-openai-gpt-4 --chain-config gnosis
```

You will see an output like this:

```bash
Tool Details:
Tool Details:
+------------------------+---------------------------------------------+
| Tool Name              | Tool Description                            |
+========================+=============================================+
| OpenAI Request (GPT-4) | Performs a request to OpenAI's GPT-4 model. |
+------------------------+---------------------------------------------+
Input Schema:
+-------------+-----------------------------------------------+
| Field       | Value                                         |
+=============+===============================================+
| type        | text                                          |
+-------------+-----------------------------------------------+
| description | The request to relay to OpenAI's GPT-4 model. |
+-------------+-----------------------------------------------+
Output Schema:
+-----------+---------+-----------------------------------+
| Field     | Type    | Description                       |
+===========+=========+===================================+
| requestId | integer | Unique identifier for the request |
+-----------+---------+-----------------------------------+
| result    | string  | Response from OpenAI              |
+-----------+---------+-----------------------------------+
| prompt    | string  | User prompt to send to OpenAI     |
+-----------+---------+-----------------------------------+
```

### Set up the EOA and private key

To use the Mech Client using client mode, you need an EOA account and its associated private key stored in a text file `ethereum_private_key.txt`. You can set it up in two ways:

-   Use any software of your choice (e.g., [Metamask](https://metamask.io/)) and copy the private key:

    ```bash
    echo -n YOUR_PRIVATE_KEY > ethereum_private_key.txt
    ```

    Do not include any leading or trailing spaces, tabs or newlines, or any other character in the file `ethereum_private_key.txt`.

-   Alternatively, use the Open AEA command `generate-key` (you'll need to install [Open AEA](https://pypi.org/project/open-aea/) and its [Ethereum ledger plugin](https://pypi.org/project/open-aea-ledger-ethereum/)):

    ```bash
    aea generate-key ethereum
    ```

    and display the corresponding EOA:

    ```bash
    python -c "from web3 import Web3; print(Web3().eth.account.from_key(open('ethereum_private_key.txt').read()).address)"
    ```

The EOA you use must have enough funds to pay for the Mech requests, or alternatively, use a Nevermined subscription.

> **:warning: Warning** <br />
>
> -   **If the generated EOA account is for development purposes, make sure it does not contain large amounts of funds.**
>
> -   **If you store the key file in a local Git repository, we recommend that you add it to `.gitignore` in order to avoid publishing it unintentionally:**
>
>     ```bash
>     echo ethereum_private_key.txt >> .gitignore
>     ```

To use client-mode for cli commands, simply supply `--client-mode` flag before the cli commands.

```bash
mechx --client-mode <rest of the cli command>
```


> **:pencil2: Note** <br /> > **If you encounter an "Out of gas" error when executing the Mech Client, you will need to increase the gas limit, e.g.,**
>
> ```bash
> export MECHX_GAS_LIMIT=200000
> ```

### Chain configuration

Default configurations for different chains are stored in the file [configs/mechs.json](./mech_client/configs/mechs.json). If `--chain-config` parameter is not specified, the Mech Client will choose the first configuration on the JSON.

Additionally, you can override any configuration parameter by exporting any of the following environment variables:

```bash
MECHX_CHAIN_RPC
MECHX_SUBGRAPH_URL
MECHX_GAS_LIMIT
MECHX_TRANSACTION_URL

MECHX_LEDGER_CHAIN_ID
MECHX_LEDGER_POA_CHAIN
MECHX_LEDGER_DEFAULT_GAS_PRICE_STRATEGY
MECHX_LEDGER_IS_GAS_ESTIMATION_ENABLED
```

## Programmatic usage

You can also use the Mech Client as a library on your Python project.

1. Set up the private key as specified [above](#set-up-the-private-key). Store the resulting key file (e.g., `ethereum_private_key.txt`) in a convenient and secure location.

2. Create Python script `my_script.py`:

    ```bash
    touch my_script.py
    ```

3. Edit `my_script.py` as follows:

    ```python
    import json

    from mech_client.services import MarketplaceService
    from mech_client.domain.payment import PaymentType
    from mech_client.infrastructure.config import get_mech_config
    from aea_ledger_ethereum import EthereumApi, EthereumCrypto

    # Configuration
    PRIORITY_MECH_ADDRESS = "0x77af31De935740567Cf4fF1986D04B2c964A786a"
    PROMPT_TEXT = "Will Gnosis pay reach 100k cards in 2024?"
    TOOL_NAME = "openai-gpt-4o-2024-05-13"
    CHAIN_CONFIG = "gnosis"
    MODE = "client"  # Use "agent" for agent mode (Safe multisig)
    SAFE_ADDRESS = ""  # Required if MODE is "agent"

    # Setup ledger and crypto
    config = get_mech_config(CHAIN_CONFIG)
    crypto = EthereumCrypto("ethereum_private_key.txt")
    ledger_api = EthereumApi(**config.ledger_config.__dict__)

    # Create service
    service = MarketplaceService(
        chain_config=CHAIN_CONFIG,
        ledger_api=ledger_api,
        payer_address=crypto.address,
        mode=MODE,
        safe_address=SAFE_ADDRESS if MODE == "agent" else None,
    )

    # Send request
    result = service.send_request(
        priority_mech=PRIORITY_MECH_ADDRESS,
        tools=[TOOL_NAME],
        prompts=[PROMPT_TEXT],
        payment_type=PaymentType.NATIVE,  # or PaymentType.TOKEN, PaymentType.NATIVE_NVM
    )

    print(f"Transaction hash: {result['tx_hash']}")

    # `deliveries` maps each request ID to a DeliveryResult: `.data` is the
    # parsed content the mech delivered, `.url` the IPFS URL it was read from
    # and `.actual_delivery_rate` what the mech charged, when it reports it.
    # Same shape whether delivery was on-chain or off-chain.
    for request_id, delivery in result["deliveries"].items():
        print(f"Request {request_id}: {delivery.url}")
        if delivery.actual_delivery_rate is not None:
            print(f"  reported charge {delivery.actual_delivery_rate} of the signed cap")
        payload = delivery.data
        if payload is None:
            print("  result file could not be read")
            continue
        # Mechs typically put the answer in a `result` field, JSON-encoded as a
        # string. That is a convention rather than a guarantee, so fall back to
        # the payload itself for tools that do not follow it.
        answer = payload.get("result") if isinstance(payload, dict) else None
        print(f"  {json.loads(answer) if isinstance(answer, str) else payload}")
    ```

    **Note:** See [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) for architecture details and more examples.

### Using an external signer (no private key in-process)

If key custody lives outside your process (e.g., a local signer service that only exposes sign/send capabilities over an API), implement the `Signer` protocol and pass it as `signer=` instead of `crypto=`. The raw private key never enters the mech-client process:

```python
from mech_client import MarketplaceService, Signer


class MySigner:
    """Adapter for an external signer service (satisfies the Signer protocol)."""

    address = "0xYourEOA..."  # the EOA the service signs for

    def send_transaction(self, unsigned_tx: dict) -> str:
        # Forward to your signer service; it fills nonce/gas if absent,
        # signs, broadcasts, and returns the tx hash.
        ...

    def sign_message(self, message: bytes) -> bytes:
        # Sign the raw 32-byte digest directly (no EIP-191 prefix) and
        # return the 65-byte signature. See Signer.sign_message docs.
        ...


signer: Signer = MySigner()  # structural typing — no inheritance needed

service = MarketplaceService(
    chain_config="gnosis",
    agent_mode=False,  # agent mode (Safe) is supported too
    signer=signer,
)
```

This works for on-chain requests (client and agent mode), deposits (`DepositService`), and offchain prepaid requests. In agent mode the Safe transaction is approved via the pre-validated signature encoding, so only ordinary transaction signing is required from the signer. Passing `crypto=` keeps working unchanged (it wraps the key in the default `LocalSigner`).

### Choosing offchain nonces

A caller that tracks its own marketplace nonces (e.g. to keep several offchain requests from one requester in flight) can pass them, and see each request id before it is signed:

```python
from mech_client import OffchainRequestRejected

def approve(request_id: bytes, nonce: int) -> None:
    ...  # raise to stop this request before it is signed

try:
    result = await service.send_request(
        prompts=("What is 2+2?",),
        tools=("openai-gpt-4o-2024-05-13",),
        use_offchain=True,
        nonces=[next_nonce],
        on_request_id=approve,
        extra_attributes={"nonce": salt},
    )
    print(result["nonces"])
except OffchainRequestRejected as e:
    ...
```

`OffchainTopUpFailed` means the auto top-up after the mech's 402 failed on your side, so the request was not accepted. The hook gets the raw 32-byte request id; `request_ids` and `OffchainRequestRejected.request_id` are hex strings. The mech accepts only the requester's next nonce, so requests must reach it in nonce order. A transport error stays a plain `ValueError`: whether the mech stored the request is unknown.

`extra_attributes["nonce"]` is unrelated to the marketplace nonce: it fixes the metadata salt, which is otherwise random. A resend signs the same request id only with the same salt, prompt, tool, marketplace nonce, mech, rate and requester.

Passing `nonces` makes the requests sequential (`nonce_mode="sequential"`); `nonce_mode="explicit"` together with `nonces` is refused. A sequential request id that is hooked, signed and sent is always derived locally from the marketplace's `domainSeparator()` (`mech_client.request_digest`). `getRequestId` is still called over the RPC as a cross-check; if it answers anything else, `RequestIdMismatch` (a `ValueError` with `expected`, `reported` and `nonce`) is raised before `on_request_id` and before signing, so a lying RPC can only cause a refusal. An explicit request id is read from `getRequestIdWithNonce`.

### Allocating offchain nonces

`mapNonces(requester)` only moves when a delivery settles, and the mech admits only the requester's next slot (`mapNonces` + accepted + settling). `NonceAllocator` keeps that queue for you, one per requester and chain, and only one allocator may use a store at a time, across processes too (it locks `mech_nonces.lock` and refuses a second one as `mech-queue-locked` until the first is closed or its process exits; a closed allocator refuses as `mech-queue-closed` and writes nothing): one mech in flight, requests posted in nonce order, a slot held until `mapNonces` passes it. One mech in flight is forced by settlement, which rebuilds every id from one counter per requester: while one mech holds a slot, a request to another mech waits, and is refused as `mech-in-flight` when its wait runs out, so a requester whose traffic to one mech never pauses cannot reach a second mech; treat `mech-in-flight` as back off and retry. It persists its slots in `mech_nonces.json` under the directory you give it (created if missing), fsynced before each POST, so a restart never reissues a held nonce; a store that cannot be read or written refuses requests (`mech-queue-unreadable`, `mech-queue-unwritable`).

```python
import asyncio
from pathlib import Path

from mech_client import NonceAllocator, NonceRefused, is_rejected, send_with_nonce
from mech_client.domain.delivery import OffchainDeliveryWatcher

allocator = NonceAllocator(Path("~/.my-app").expanduser(), settle_timeout=1800, gap_retries=3)
contract = service.marketplace_contract()
sender = service.requester()  # the Safe in agent mode, else the signer's EOA, as send_request signs

def send(nonce: int, hook):
    # The queue lock is held until send returns, so keep the delivery wait
    # short here and watch for the delivery outside the allocator.
    return asyncio.run(service.send_request(
        prompts=(prompt,), tools=(tool,), priority_mech=mech, use_offchain=True,
        nonces=[nonce], on_request_id=hook, extra_attributes={"nonce": salt},
        max_price=cap, timeout=1,
    ))

try:
    result = send_with_nonce(
        allocator, chain="gnosis", sender=sender, mech=mech, salt=salt,
        read_map_nonces=lambda: contract.functions.mapNonces(sender).call(),
        send=send, not_sent=(), timeout=60,
    )
except NonceRefused as e:
    print(e.rule, e)  # one of the RULE_* constants, e.g. RULE_IN_FLIGHT, RULE_NONCE_GAP
else:
    # Outside the lock: the next request from this requester can go out now.
    url = service.tool_manager.get_offchain_url(service.mech_info(mech).service_id)
    deliveries = asyncio.run(OffchainDeliveryWatcher(url, timeout=300).watch(result["request_ids"]))
    settled, discarded = [], []
    for rid, n in zip(result["request_ids"], result["nonces"]):
        delivery = deliveries.get(rid)
        if delivery is None:
            continue  # nothing arrived for it: the slot stays held
        if is_rejected(delivery):
            discarded.append((n, salt))  # the mech holds nothing at that nonce
        else:
            settled.append(n)
    allocator.delivered("gnosis", sender, settled)
    allocator.rejected("gnosis", sender, discarded)  # (nonce, salt): this request's slot
```

The allocator's lock covers whatever `send` does, so `send` should only send. `send(nonce, hook)` must pass `hook` (a `PreSignHook`) to `send_request` as `on_request_id`; a caller's own pre-sign hook goes to `send_with_nonce(on_request_id=...)`, which runs it inside `hook`. `send_request` calls the hook's `mark_received()` on entry and `mark_posting()` right before the POST, after signing: a failure after it was received but before posting (an unknown tool, a missing offchain URL, an RPC error, a refused or async hook, a signer error) reached no mech and frees the nonce. If `send` never passes the hook on, nothing tells those failures apart, so a failure holds the nonce as `unknown` and is logged. A 503 resends the same nonce and id up to `gap_retries` times. `outcome_of(error)` maps `OffchainRequestRejected` / `OffchainTopUpFailed` to what the answer means for the nonce: `retry` (503), `taken` (the 401 for a stale or duplicate nonce), `not_accepted` (any other 4xx but 401, or a failed top-up) or `unknown` (any other 401, and other 5xx). A slot is freed only when nothing left the process for it: a request that was posted keeps its nonce held until `mapNonces` passes it whatever the answer, so a `not_accepted` rejection or a failed top-up after the POST is refused as `mech-request-rejected` with the nonce held as `unknown`. Three answers are the exception, each because the mech holds nothing at that nonce: a 503 that still stands after `gap_retries` resends, which admitted nothing; a 402 for the reserved nonce whose auto top-up was refused before any deposit transaction was sent, with no deposit from an earlier resend (an unsupported payment type, a shortfall above the safety cap or above `max_price`, or a wallet balance below the shortfall, which `DepositService` checks before any approval or deposit and reports as `InsufficientDepositBalance` (`from mech_client import InsufficientDepositBalance`); `OffchainTopUpFailed.deposit_sent` is `False`), since the request is never POSTed again after a failed top-up; and a delivery carrying status `rejected`, which the mech discarded without settling. A top-up that failed once a deposit or approval may have been sent (a reverted deposit, any other `DepositService` error), after an earlier resend of the request deposited, or for a nonce other than the reserved one, still holds the nonce. A rejected nonce is freed only while no later slot is held above it, since the next nonce is `mapNonces` plus the held slots. A `Reservation` you drive yourself is answered once, with a terminal outcome: answering `retry` leaves it open for the resend's answer. `answered(outcome, mech=..., salt=..., posted=...)` requires `posted`, whether the request's payload left the process, so an answer cannot free a posted slot by leaving it out: with `posted=True`, `not_accepted` holds the nonce. `rejected` is the one answer `posted` does not gate, since a delivery arrived for it. A `taken` with no slot of ours keeps the answering mech in flight at that nonce until `mapNonces` passes it. `send_with_nonce` sends a new request, never a held one: the store keeps a held slot's salt, not its prompt or tool, so a stalled queue's probe has its own id. An exception listed in `not_sent` (a failure that reached no mech) frees the nonce only when the hook is not posting; once posting, it and any other failure hold the nonce as `unknown`, a warning names the nonce and its queue, and the exception is re-raised as itself, so a caller classifying by type still can. Call `allocator.delivered(chain, sender, nonces)` when deliveries arrive, and `allocator.rejected(chain, sender, [(nonce, salt), ...])` for those whose inline payload carries status `rejected` (`is_rejected(delivery)`, exported from `mech_client`, is that rule; `is_rejected_envelope(data, url)` is the same rule for a caller that holds a delivery's `data` and `url` rather than a `DeliveryResult`); a delivery read from a result file (`url`) carries tool output, not the mech's envelope, so it is not one of them. `rejected` frees each of those nonces for the next request and leaves the queue's stall as it found it. A freed nonce is handed out again, so each pair names its request by the metadata salt it was sent with, and a slot holding another request's salt stays held: a late or repeated call for one rejection cannot free the slot that came after it. A slot held as `unknown`, and one a later slot is held above, stay held too, each logged. `send_with_nonce` answers its own `send`'s delivery `rejected` under the queue's lock, so the next request sees the freed slot; passing that delivery to `rejected` as well is one of those repeats. A slot's `settle_timeout` counts from its delivery, or, when no delivery was seen, from the end of the request's response timeout; a slot `mapNonces` has not passed by then stalls the queue, which then only probes at `mapNonces` until one is accepted. Once that probe is accepted, or answered `taken` over a slot of ours that is not itself overdue (the mech holds that request, and `mapNonces` has moved on to it), the stall clears and the later slots' settle clocks restart. A `taken` over the overdue slot `mapNonces` is stuck on leaves the stall and its clock as they are, so `hard_cancel` becomes allowed. An on-chain request from the same requester goes inside `allocator.exclusive(...)`. As a last resort, `allocator.hard_cancel(chain, sender, read_map_nonces, stalled_for=...)` yields `mapNonces` for one on-chain request once the queue has been stalled (`stalled_since`) at least that long, and restarts the stall clock (and the later slots' settle clocks) when it exits, so each cancel needs its own window; you decide who confirms that payment.

### Price cap, mech info and RPC

- `send_request(..., max_price=p)` raises `MechPriceExceeded` (`price`, `max_price`) before any deposit, signature or POST when the mech's `max_delivery_rate` times the number of prompts exceeds `p`, in the payment asset's base units. It also bounds the call's auto-deposits after a 402, on top of the ratio bound below: together they never exceed `p`, counting what earlier `send_with_nonce` resends of the same request deposited, and a shortfall that would take them past `p` raises `OffchainTopUpFailed` before that deposit is sent. With `max_price=None` an auto-deposit is bounded only by `_MAX_AUTO_DEPOSIT_RATIO` times the mech's `max_delivery_rate`.
- `service.mech_info(mech)` returns `MechInfo(mech, service_id, payment_type, max_delivery_rate)`; `service.marketplace_contract()` returns the marketplace contract, and `service.requester()` the requester of record.
- A caller that has already read the mech before sending can pass those reads to `send_request(..., mech_info=info, tools_metadata=read)`, where `info` is what `service.mech_info(mech)` returned and `read` what `service.tool_manager.read_tools_metadata(info.service_id)` returned. `send_request` then skips its own reads of them: three contract calls for `mech_info`, and a contract call plus a manifest fetch for `tools_metadata`. Left out, each is read as before. A `mech_info` for another mech than the priority mech, or a value of another type, is refused with `ValueError` before anything is read. The values are used as passed, so pass fresh ones: `max_delivery_rate` is the on-chain charge (and, for native payment, the value sent), so a rate below the mech's current one makes the transaction revert and one above it pays more; off-chain it is the cap signed when `max_cost` is not given. Only `max_price` and `max_cost` bound what a stale rate can cost, and only when they are set, so `send_request` refuses a `mech_info` passed without either (`ValueError`, before any read). Calls that pass no `mech_info` are unchanged. A failed `MetadataRead` passed in is treated as a failed read and not retried. `read_tools_metadata` records the `service_id` (and on success the metadata `uri`) in the `MetadataRead`, and `send_request` refuses a passed read whose `service_id` is missing or is not the mech's, before it is used. It does not re-verify the document: the check that it hashes to the on-chain CID happens when `read_tools_metadata` reads it (a `MetadataRead` you build yourself skips it), and a URI the operator changed since is not noticed. Everything that changes per request is still read fresh: `mapNonces`, the request-id views, the latest block for an explicit deadline, and on-chain the token balance and allowance.
- `send_request(..., terms_report=report)` skips the DNS lookups that identify a Valory-operated mech, where `report` is what `service.tool_manager.terms_report(mech, metadata)`, `mech_report` or `mech_report_or_terms` returned for this mech on this chain. Only the identification outcome is taken from it (`valory_operated` and `identification_note`). The notice is then built and logged by the same code as after a fresh check: the Valory statement, the identification warning, or the operator's terms link, which comes from the metadata this request uses, not from the report. Reports name the `mech` and `chain_id` they were made for. A report for another mech (compared in any case) or chain, one without those keys, one whose `valory_operated`, `terms` and `identification_note` do not agree as `terms_report` writes them, or one that is not a dict raises `ValueError` before anything is read; when the report has a `terms_url` and the request's metadata was read, a `terms_url` that is not the link the metadata publishes raises it before anything is signed or sent. A report without `terms_url` (such as `terms_report(mech, None)`, built with no document) or a failed metadata read is not compared. Left out, the lookups run as before.
- `payment_token(payment_type, chain)` names the token a mech is paid in (`None` for native), and `balance_tracker(chain, payment_type)` the tracker a prepaid top-up pays (`None` for NVM subscriptions). Both use the chain id payments use, `MECHX_LEDGER_CHAIN_ID` included, and raise `ValueError` for an unknown chain or a token or tracker not deployed on it.
- `MarketplaceService`, `DepositService`, `SubscriptionService`, `ToolService` and `ToolManager` take `rpc_url=...` (a blank one is refused), so a process can talk to several chains without setting the process-wide `MECHX_CHAIN_RPC`. Left out, the RPC comes from `MECHX_CHAIN_RPC`, then the operate config (agent mode), then the default.

### The phase callback

`send_request(..., on_phase=cb)`, `OffchainDeliveryWatcher(..., on_phase=cb)` and `OnchainDeliveryWatcher(..., on_phase=cb)` take an optional `OnPhase`: `cb(event, monotonic_seconds)`, called with each event of a request and the `time.monotonic()` it happened at, so you can time each phase. Left out, nothing changes. The events, exported as `PHASE_*` from `mech_client`, in the order a request reaches them:

| Event | Means |
|---|---|
| `request_id` | the request id was signed |
| `posted` | the POST returned, whatever its status (on-chain: the transaction was sent) |
| `poll_empty` | a delivery poll came back with no answer yet |
| `poll_answered` | a delivery poll came back with the answer |
| `result_fetched` | the result was read, or given up on unread (its `DeliveryResult` then has no data; on-chain, a delivery whose event was never found has no `DeliveryResult` at all) |

Which events fire for which flow, which fire more than once, and when, is stated in `mech_client/domain/phases.py`. The callback must be synchronous: an `async def` one is never run, and a warning says so. One that raises is logged at debug and ignored, so it never fails the request. The callback runs inline on the request's path, so keep it fast; it never changes retries or return values.

### Poll schedule

`send_request(..., poll_schedule=s)`, `OffchainDeliveryWatcher(..., poll_schedule=s)` and `OnchainDeliveryWatcher(..., poll_schedule=s)` take the waits between delivery polls, e.g. `FAST_POLL_SCHEDULE` (`0.5, 1, 2, 3`, exported from `mech_client`), which sees a quick delivery sooner and then polls at the default rate. What a schedule may hold is stated in `mech_client/domain/delivery/poll.py`; one that breaks it raises `ValueError` before anything is read. Left out, the watchers poll every 3 seconds, as before.

### Offchain capability and chat

`ToolManager.read_tools_metadata(service_id)` returns `MetadataRead(document, error)` and never raises for an unreadable document (a gateway error status, or a chain with no metadata contract, is a cause too; causes are redacted). A `MetadataRead` holds exactly one of the two (`MetadataRead.ok(document)`, `MetadataRead.failed(error)`). `offchain_blocker(read)` gives a short reason, naming the cause, why a mech cannot take offchain requests, or `None`.

For chat tools the prompt is an OpenAI-style messages list as JSON (`is_chat_prompt(prompt)`), and `chat_report(delivery)` returns `{"completion", "usage"}` from a delivery, or `None`; `None` also covers a delivery that could not be fetched, so check `delivery.data` first to tell the two apart. The usage is the one the message reports, or else the token counts of the mech's `cost_dict` in the delivery.

You can also use the Mech Client to programmatically fetch tools for marketplace mechs in your Python project, as well as retrieve descriptions and input/output schemas for specific tools given their unique identifier.

1. Set up the private key as specified [above](#set-up-the-private-key). Store the resulting key file (e.g., `ethereum_private_key.txt`) in a convenient and secure location.

2. Create a Python script `fetch_tools_script.py`:

    ```bash
    touch fetch_tools_script.py
    ```

3. Edit `fetch_tools_script.py` as follows:

    ```python
    from mech_client.services import ToolService
    from mech_client.infrastructure.config import get_mech_config
    from aea_ledger_ethereum import EthereumApi

    # Configuration
    service_id = 1722  # Specify the service ID
    chain_config = "gnosis"  # Specify the chain configuration

    # Setup ledger API
    config = get_mech_config(chain_config)
    ledger_api = EthereumApi(**config.ledger_config.__dict__)

    # Create tool service
    tool_service = ToolService(
        chain_config=chain_config,
        ledger_api=ledger_api,
    )

    # Fetch tools for a specific marketplace mech
    tools = tool_service.list_tools(service_id=service_id)
    print(f"Tools for marketplace mech {service_id}:")
    for tool_name, tool_id in tools:
        print(f"  {tool_name}: {tool_id}")

    # Get description for a specific tool
    tool_name = "openai-gpt-4o-2024-05-13"  # Example tool name
    unique_identifier = f"{service_id}-{tool_name}"  # Format: serviceId-toolName

    description = tool_service.get_description(unique_identifier)
    print(f"\nDescription for {unique_identifier}:")
    print(f"  {description}")

    # Get input/output schema for a specific tool
    tools_info = tool_service.get_tools_info(service_id)
    input_schema = tool_service.format_input_schema(tools_info["input"])
    output_schema = tool_service.format_output_schema(tools_info["output"])

    print(f"\nInput schema: {input_schema}")
    print(f"Output schema: {output_schema}")
    ```

    **Note:** This example demonstrates the service-based API introduced in v0.17.0.

## Architecture & Documentation

### Architecture Overview

Version 0.17.0 introduced a comprehensive architectural refactoring that separates concerns into distinct layers:

```
┌──────────────────────────────────────┐
│         CLI Layer                    │  User interface & command routing
├──────────────────────────────────────┤
│         Service Layer                │  Business workflow orchestration
├──────────────────────────────────────┤
│         Domain Layer                 │  Core business logic & strategies
├──────────────────────────────────────┤
│      Infrastructure Layer            │  External system adapters
└──────────────────────────────────────┘
```

**Key improvements:**
- ✅ **Separation of concerns**: Each layer has a specific responsibility
- ✅ **Strategy pattern**: Flexible payment, execution, and delivery strategies
- ✅ **Dependency injection**: Better testability and modularity
- ✅ **Type safety**: Comprehensive type hints throughout
- ✅ **Comprehensive tests**: 288 unit tests with ~50% coverage

### Documentation

For detailed information about the architecture and development:

- **[docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)** - Comprehensive architecture guide
  - Layer descriptions and responsibilities
  - Data flow diagrams
  - Key patterns (Factory, Strategy, Repository)
  - Component reference
  - Best practices

- **[docs/TESTING.md](./docs/TESTING.md)** - Testing guide for contributors
  - Test structure and organization
  - Running tests and coverage reports
  - Writing tests (patterns, fixtures, mocking)
  - Testing async components
  - Best practices

- **[CLAUDE.md](./CLAUDE.md)** - Development guidelines for Claude Code
  - Command dependency diagrams
  - Common issues and solutions
  - Environment variables reference
  - Development commands

### For Library Users

If you use mech-client as a library (not just the CLI), see:
- [Programmatic usage](#programmatic-usage) - Basic usage examples
- [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) - Understanding the architecture

### For Contributors

If you want to contribute to mech-client development:
1. Read [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) to understand the structure
2. Follow [docs/TESTING.md](./docs/TESTING.md) for writing tests
3. Review [CLAUDE.md](./CLAUDE.md) for development guidelines
4. See [Developer installation](#developer-installation) below

## Developer installation

To setup the development environment for this project, clone the repository and run the following commands:

```bash
uv sync
source .venv/bin/activate
```

## Release guide

- Bump versions in `pyproject.toml`.`mech_client/__init__.py` and `SECURITY.md`
- `uv lock`
- `rm -rf dist`
- `autonomy packages sync --update-packages`
- `make dist`
- Then, create a release PR and tag the release.

## FAQ

<details>

<summary><b>On which chains are AI Mechs deployed?</b></summary>

The [Mech repository](https://github.com/valory-xyz/mech?tab=readme-ov-file#examples-of-deployed-mechs) contains the latest information on deployed Mechs.

</details>

<details>

<summary><b>Are AI Mechs deployed on testnets?</b></summary>

No. AI Mechs are currently deployed only on mainnets.

</details>

<details>

<summary><b>Where can I find the agent blueprint ID?</b></summary>

You can find the agent blueprint IDs for each chain on the [Marketplace](https://marketplace.olas.network) or on the [Mech repository](https://github.com/valory-xyz/mech?tab=readme-ov-file#examples-of-deployed-mechs).

</details>

<details>

<summary><b>How do I access an AI Mech on a different chain?</b></summary>

Use the `--chain-config <name>` parameter together with a valid `--priority-mech` address, for example:

```bash
mechx request --prompts "write a short poem" --priority-mech 0x77af31De935740567Cf4fF1986D04B2c964A786a --key ./ethereum_private_key.txt --tools openai-gpt-4o-2024-05-13 --chain-config gnosis
```

</details>

### Base and Polygon Marketplace squid configuration

Set `MECHX_MARKETPLACE_BASE_SQUID_URL` and
`MECHX_MARKETPLACE_POLYGON_SQUID_URL` in the runtime environment. Both chains
now use the squid query dialect. `MECHX_SUBGRAPH_URL` remains the explicit
per-process override and must point to a compatible squid on these chains.
Registry endpoints retain their independently configured dialect. Release
this package before upgrading downstream clients such as Connect.

Base and Polygon registry reads also use squids. Set
`MECHX_REGISTRY_BASE_SQUID_URL` and `MECHX_REGISTRY_POLYGON_SQUID_URL`;
the ERC-8004 service lookup uses the existing `serviceById` adapter.
Marketplace and registry endpoints/dialects stay independent.
`MECHX_REGISTRY_SUBGRAPH_URL` remains a per-process endpoint override,
and must use the chain's configured registry dialect.

Base/Polygon indexer endpoints are supplied by your deployment operator. Ask the Olas deployment maintainer for the Marketplace and service-registry squid URLs before using these chains; no default endpoints are bundled.
