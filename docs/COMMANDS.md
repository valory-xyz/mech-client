# Command Reference

This document provides detailed information about each CLI command, including external dependencies and environment variables.

## Overview

**Total commands: 11** (10 with detailed diagrams - utility commands have minimal dependencies)

### Legend

```
[Command] → External Resource (Environment Variable if configurable)
├─ Resource Type: description
└─ Contract: contract name
```

## Commands

### 1. setup

```
mechx setup
├─ HTTP RPC (MECHX_CHAIN_RPC)
│  └─ Blockchain queries for Safe setup
├─ Olas Operate Middleware
│  └─ Service configuration and deployment
└─ Local Files
   ├─ ~/.operate_mech_client/ (service configs)
   └─ .env (OPERATE_PASSWORD)

ENV VARS:
  MECHX_CHAIN_RPC (optional, uses default from mechs.json)
  OPERATE_PASSWORD (loaded from .env or prompted)
```

### 2. request

```
mechx request --priority-mech 0x... --tools tool1 --prompts "..."
├─ HTTP RPC (MECHX_CHAIN_RPC) ← PRIMARY DEPENDENCY
│  ├─ Send transaction (approve, request)
│  ├─ Wait for transaction receipt ← TIMES OUT HERE IF RPC SLOW
│  └─ Poll for Deliver events
├─ IPFS Gateway (https://gateway.autonolas.tech/ipfs/)
│  ├─ Upload: prompt + tool metadata
│  └─ Download: mech response data
├─ Smart Contracts (on-chain)
│  ├─ MechMarketplace: request(), requestBatch()
│  ├─ IMech: paymentType(), serviceId(), maxDeliveryRate()
│  ├─ BalanceTracker: mapRequesterBalances() (if prepaid)
│  ├─ ERC20 Token: approve(), balanceOf() (if token payment)
│  └─ ERC1155: balanceOf() (if NVM subscription)
└─ [If Agent Mode]
   ├─ Safe Multisig (via safe-eth-py)
   └─ Olas Operate Middleware (fetch safe address)

OPTIONAL:
├─ Offchain Mech HTTP (auto-discovered from on-chain metadata)
│  ├─ If --use-offchain flag set
│  ├─ POST /send_signed_requests (signed maximum, nonce, nonce_mode)
│  └─ GET /fetch_offchain_info (answer and the charge the mech reports)
└─ MechMarketplace views (offchain only)
   ├─ getRequestIdWithNonce() (--nonce-mode explicit, default; the disabled-path 503 falls back to sequential)
   └─ mapNonces(), getRequestId() (--nonce-mode sequential)

ENV VARS:
  MECHX_CHAIN_RPC (required for reliable operation) ← SET THIS

NOTES:
  - NO WebSocket (WSS) used for marketplace mechs
  - Delivery watched via HTTP RPC polling only
  - If HTTP RPC is slow/unavailable, command times out at "Waiting for transaction receipt..."
```

### 3. deposit native

```
mechx deposit native <amount> --chain-config gnosis
├─ HTTP RPC (MECHX_CHAIN_RPC)
│  ├─ Check native balance
│  ├─ Send native transfer to balance tracker (triggers receive())
│  └─ Wait for receipt
└─ Smart Contracts
   ├─ BalanceTrackerFixedPriceNative: receive() (via native transfer)
   └─ [If Agent Mode] Safe: execTransaction()

ENV VARS:
  MECHX_CHAIN_RPC (required)

NOTES:
  - Prepaid balance for marketplace requests
  - Supports both agent mode (Safe) and client mode (EOA)
```

### 4. deposit token

```
mechx deposit token --chain-config gnosis --token-type olas --amount 1000000000000000000
├─ HTTP RPC (MECHX_CHAIN_RPC)
│  ├─ Check ERC20 balance
│  ├─ Send approve() transaction
│  ├─ Send deposit() transaction
│  └─ Wait for receipts
└─ Smart Contracts
   ├─ ERC20 Token: approve(), balanceOf()
   ├─ BalanceTrackerFixedPriceToken: deposit()
   └─ [If Agent Mode] Safe: execTransaction()

ENV VARS:
  MECHX_CHAIN_RPC (required)

SUPPORTED TOKENS:
  - olas: OLAS token (chain-specific address)
  - usdc: USDC token (not available on gnosis)
```

### 5. subscription purchase

```
mechx subscription purchase --chain-config gnosis --mech-type native_nvm
├─ HTTP RPC (MECHX_CHAIN_RPC)
│  └─ Send NVM subscription transaction
├─ Nevermined Network
│  └─ Subscription plan management
└─ Smart Contracts
   ├─ NVM Subscription contracts
   └─ [If Agent Mode] Safe: execTransaction()

ENV VARS:
  MECHX_CHAIN_RPC (required)
  PLAN_DID (from mech_client/infrastructure/nvm/resources/envs/{chain}.env)
  NETWORK_NAME (from envs)
  CHAIN_ID (from envs)
```

### 6. mech list

```
mechx mech list --chain-config gnosis
├─ Subgraph GraphQL API (MECHX_SUBGRAPH_URL) ← Override; required on arbitrum/celo/ethereum
│  └─ Query: MechsOrderedByServiceDeliveries
│     ├─ Returns: service IDs, addresses, delivery counts
│     └─ Filters: totalDeliveries > 0
└─ [Output references]
   └─ IPFS Gateway links (metadata URLs)

ENV VARS:
  MECHX_MARKETPLACE_BASE_SQUID_URL / MECHX_MARKETPLACE_POLYGON_SQUID_URL (required for the corresponding chain)
  MECHX_SUBGRAPH_URL (required on arbitrum, celo and ethereum; on any chain it replaces the endpoint, a squid variable included; must speak the configured dialect)

NOTES:
  - Read-only command, no transactions
  - Does NOT use HTTP RPC
  - Which chains have a default indexer: see the Subgraph bullet under the chain table
  - On base, polygon and robinhood, an override must also be a squid
```

### 6b. mech info

```
mechx mech info --chain-config gnosis --address 0x...
├─ Subgraph GraphQL API (MECHX_SUBGRAPH_URL) ← Override; required on arbitrum/celo/ethereum
│  └─ Query: MechRecord (delivery record, payment type, creation block, manifest hash)
├─ IPFS Gateway
│  └─ Fetch the mech's manifest
├─ Registry subgraph (MECHX_REGISTRY_SUBGRAPH_URL) ← Override; no default on arbitrum/celo/ethereum
│  └─ Query: ServiceAgentId (only when the manifest names an operator)
├─ Operator domain
│  └─ Fetch https://<domain>/.well-known/agent-registration.json (no redirects)
└─ DNS
   └─ Resolve <address>-<chain id>.mech.valory.xyz (terms)

ENV VARS:
  MECHX_MARKETPLACE_BASE_SQUID_URL / MECHX_MARKETPLACE_POLYGON_SQUID_URL (required for the corresponding chain)
  MECHX_REGISTRY_BASE_SQUID_URL / MECHX_REGISTRY_POLYGON_SQUID_URL (registry for the corresponding chain; without it the operator domain is unverified)
  MECHX_SUBGRAPH_URL (required on arbitrum, celo and ethereum; on any chain it replaces the endpoint, a squid variable included; must speak the configured dialect)
  MECHX_REGISTRY_SUBGRAPH_URL (no default on arbitrum, celo and ethereum, where without it the operator domain is unverified; on any chain it replaces the registry endpoint; must speak the configured dialect)

NOTES:
  - Read-only command, no transactions; does NOT use HTTP RPC
  - Prints ToolManager.mech_report as JSON
  - Fails closed: no manifest, or one that cannot be read, means no report
  - Benchmark links are the operator's claim and are not checked; no price is shown
```

### 7. tool list

```
mechx tool list --agent-id <service_id> --chain-config gnosis
├─ HTTP RPC (MECHX_CHAIN_RPC)
│  └─ Query: ComplementaryMetadataHash contract
└─ External HTTP
   └─ Fetch metadata from tokenURI(service_id)

ENV VARS:
  MECHX_CHAIN_RPC (required)

NOTES:
  - For marketplace mechs only
  - Uses service_id (passed as --agent-id parameter)
```

### 8. tool describe

```
mechx tool describe <tool_id> --chain-config gnosis
├─ HTTP RPC (MECHX_CHAIN_RPC)
│  └─ Query: ComplementaryMetadataHash.tokenURI(service_id)
└─ External HTTP
   └─ Fetch and parse tool metadata

ENV VARS:
  MECHX_CHAIN_RPC (required)

NOTES:
  - tool_id format: "service_id-tool_name"
  - Example: "1-openai-gpt-3.5-turbo"
```

### 9. tool schema

```
mechx tool schema <tool_id> --chain-config gnosis
├─ HTTP RPC (MECHX_CHAIN_RPC)
│  └─ Query: ComplementaryMetadataHash.tokenURI(service_id)
└─ External HTTP
   └─ Fetch and parse tool metadata

ENV VARS:
  MECHX_CHAIN_RPC (required)

NOTES:
  - tool_id format: "service_id-tool_name"
  - Returns input/output schema for the tool
```

### 10. ipfs upload-prompt & ipfs upload

```
mechx ipfs upload-prompt "prompt" "tool"
mechx ipfs upload /path/to/file
└─ IPFS Gateway (https://gateway.autonolas.tech/ipfs/)
   └─ Upload file/metadata

ENV VARS:
  None (uses hardcoded IPFS gateway)

NOTES:
  - Utility commands, no blockchain interaction
  - No RPC or WSS needed
```

## Quick Reference: Environment Variables by Command

| Command | MECHX_CHAIN_RPC | MECHX_SUBGRAPH_URL | OPERATE_PASSWORD |
|---------|----------------|--------------------| ------------------|
| setup | ○ | | ✓ |
| request | ✓ | | |
| deposit native | ✓ | | |
| deposit token | ✓ | | |
| subscription purchase | ✓ | | |
| mech list | | ○ | |
| mech info | | ○ | |
| tool list | ✓ | | |
| tool describe | ✓ | | |
| tool schema | ✓ | | |
| ipfs upload-prompt | | | |
| ipfs upload | | | |

**Legend:**
- ✓ = Required for command to work
- ○ = Optional where mechs.json has a default (for `MECHX_SUBGRAPH_URL`: required on Arbitrum, Celo and Ethereum; see Subgraph under the chain table)
- Empty = Not used

## Chain Support Matrix

**Supported chains:** `gnosis`, `base`, `polygon`, `optimism`, `robinhood`, `arbitrum`, `celo`, `ethereum`

All commands require `--chain-config` with one of these eight chain names. Arbitrum, Celo and Ethereum have no default indexer yet.

| Chain | Chain ID | Marketplace | Agent Mode | Native Payment | NVM Subscriptions | OLAS Token | USDC Token | Subgraph |
|-------|----------|-------------|------------|----------------|-------------------|------------|------------|----------|
| Gnosis | 100 | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ | ✅ |
| Base | 8453 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Polygon | 137 | ✅ | ✅ | ✅ | ❌ | ✅ | ✅ | ✅ |
| Optimism | 10 | ✅ | ✅ | ✅ | ❌ | ✅ | ✅ | ✅ |
| Robinhood | 4663 | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ (USDG) | ✅ (squid) |
| Arbitrum | 42161 | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ | ❌ |
| Celo | 42220 | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ | ❌ |
| Ethereum | 1 | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ | ❌ |

**Feature Definitions:**
- **Marketplace**: Chain has `mech_marketplace_contract` deployed (non-zero address in `mechs.json`)
- **Agent Mode**: Supports `setup` command and Safe-based agent operations (Gnosis, Base, Polygon, Optimism, Robinhood, Arbitrum, Celo, Ethereum)
- **Native Payment**: Supports `deposit native` command for prepaid native token deposits (Gnosis, Base, Polygon, Optimism, Robinhood, Arbitrum, Celo, Ethereum)
- **NVM Subscriptions**: Supports `subscription purchase` command for Nevermined subscription-based payments (Gnosis, Base)
- **OLAS/USDC Token**: Payment token addresses configured in `infrastructure/config/contract_addresses.py`. On Robinhood the USDC payment type uses USDG, so `--token-type usdc` deposits USDG. Arbitrum, Celo and Ethereum take no OLAS yet: no OLAS mech can be created on their marketplaces
- **Subgraph**: Default URLs are provided for Gnosis, Optimism and Robinhood. Base/Polygon require their `MECHX_MARKETPLACE_*_SQUID_URL` variables from the deployment operator. Robinhood's is the marketplace squid (SQD), marked `"subgraph_dialect": "squid"` so `mech list` sends the squid's query syntax. Base, Polygon and Robinhood read squids, so an override there must also point at a squid. Arbitrum, Celo and Ethereum have no default: `mech list` and `mech info` there require `MECHX_SUBGRAPH_URL`, and without `MECHX_REGISTRY_SUBGRAPH_URL` `mech info` reports the operator domain as unverified (on Base/Polygon, likewise without `MECHX_REGISTRY_*_SQUID_URL`). On any chain, `MECHX_SUBGRAPH_URL` and `MECHX_REGISTRY_SUBGRAPH_URL` replace the endpoints, the Base/Polygon squid variables included.

**Command Requirements:**
- `mech list`: Requires marketplace + a subgraph (see Subgraph above)
- `request`: Requires marketplace contract and standard Olas service registry
- `deposit native`: Requires marketplace + native payment support (Gnosis, Base, Polygon, Optimism, Robinhood, Arbitrum, Celo, Ethereum)
- `deposit token`: Requires marketplace + token addresses in config (Gnosis, Base, Polygon, Optimism; USDC type only on Arbitrum, Celo, Ethereum and Robinhood, with USDG on Robinhood)
- `subscription purchase`: Requires marketplace + NVM subscription support (Gnosis, Base)
- `setup`: Gnosis, Base, Polygon, Optimism, Robinhood, Arbitrum, Celo, Ethereum
