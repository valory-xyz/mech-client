"""Mech client.

Public API for using mech-client as a library.

Example usage:
    >>> from mech_client import MarketplaceService, PaymentType
    >>> from aea_ledger_ethereum import EthereumCrypto
    >>>
    >>> crypto = EthereumCrypto("ethereum_private_key.txt")
    >>>
    >>> service = MarketplaceService(
    ...     chain_config="gnosis",
    ...     agent_mode=False,
    ...     crypto=crypto,
    ... )
    >>>
    >>> result = service.send_request(
    ...     priority_mech="0x...",
    ...     tools=["openai-gpt-4"],
    ...     prompts=["What is 2+2?"],
    ...     payment_type=PaymentType.NATIVE,
    ... )

To keep the private key out of the process entirely (e.g. key custody in a
separate signer service), implement the ``Signer`` protocol and pass it
instead of ``crypto``:

    >>> from mech_client import MarketplaceService, Signer
    >>>
    >>> my_signer: Signer = MySignerImplementation()
    >>> service = MarketplaceService(
    ...     chain_config="gnosis",
    ...     agent_mode=False,
    ...     signer=my_signer,
    ... )
"""

__version__ = "0.31.0"

# Chat contract
from mech_client.domain.delivery.chat import ChatReport, chat_report, is_chat_prompt

# Delivery results
from mech_client.domain.delivery.models import (
    DeliveryResult,
    FAULT_CLIENT,
    FAULT_MECH,
    RunFailure,
)

# Delivery polling
from mech_client.domain.delivery.poll import FAST_POLL_SCHEDULE, PollSchedule

# Operator manifest
from mech_client.domain.operator import read_expected_costs

# Payment addresses
from mech_client.domain.payment.addresses import balance_tracker, payment_token

# Phase timing
from mech_client.domain.phases import (
    OnPhase,
    PHASE_POLL_ANSWERED,
    PHASE_POLL_EMPTY,
    PHASE_POSTED,
    PHASE_REQUEST_ID,
    PHASE_RESULT_FETCHED,
)

# Request id
from mech_client.domain.request_id import request_digest

# Signing
from mech_client.domain.signing import LocalSigner, Signer

# Domain models
from mech_client.domain.tools.manager import ToolManager, offchain_blocker
from mech_client.domain.tools.models import (
    MetadataRead,
    ToolInfo,
    ToolSchema,
    ToolsForMarketplaceMech,
)

# Configuration
from mech_client.infrastructure.config.loader import get_mech_config
from mech_client.infrastructure.config.payment_config import PaymentType

# Off-chain nonce allocation
from mech_client.nonces import (
    Answer,
    NonceAllocator,
    NonceRefused,
    NonceRule,
    Outcome,
    RULE_ANSWER_UNKNOWN,
    RULE_IN_FLIGHT,
    RULE_NONCE_GAP,
    RULE_NONCE_TAKEN,
    RULE_QUEUE_CLOSED,
    RULE_QUEUE_LOCKED,
    RULE_QUEUE_NOT_STALLED,
    RULE_QUEUE_UNREADABLE,
    RULE_QUEUE_UNWRITABLE,
    RULE_REQUEST_REJECTED,
    Reservation,
    is_rejected,
    is_rejected_envelope,
    outcome_of,
    send_with_nonce,
)
from mech_client.services.deposit_service import (
    DepositService,
    InsufficientDepositBalance,
)

# Services - Main entry points for library users
from mech_client.services.marketplace_service import (
    MarketplaceService,
    MechInfo,
    MechPriceExceeded,
    NonceMode,
    OffchainRequestRejected,
    OffchainRequestResult,
    OffchainTopUpFailed,
    OnchainRequestResult,
    PreSignHook,
    RequestIdMismatch,
    RequestIdRpcError,
    RequestResult,
)
from mech_client.services.setup_service import SetupService
from mech_client.services.subscription_service import SubscriptionService
from mech_client.services.tool_service import ToolService

# Exceptions
from mech_client.utils.errors.exceptions import (
    AgentModeError,
    ConfigurationError,
    ContractError,
    DeliveryTimeoutError,
    IPFSError,
    MechClientError,
    PaymentError,
    RpcError,
    SubgraphError,
    ToolError,
    TransactionError,
    ValidationError,
)

__all__ = [
    # Version
    "__version__",
    # Services
    "MarketplaceService",
    "ToolService",
    "DepositService",
    "InsufficientDepositBalance",
    "SetupService",
    "SubscriptionService",
    # Configuration
    "get_mech_config",
    "PaymentType",
    "payment_token",
    "balance_tracker",
    # Marketplace
    "MechInfo",
    "OffchainRequestResult",
    "OnchainRequestResult",
    "RequestResult",
    "request_digest",
    "NonceMode",
    # Delivery results: a failed off-chain run carries ``failure``
    "DeliveryResult",
    "RunFailure",
    "FAULT_CLIENT",
    "FAULT_MECH",
    "read_expected_costs",
    # Off-chain nonce allocation
    "NonceAllocator",
    "NonceRefused",
    "NonceRule",
    "RULE_IN_FLIGHT",
    "RULE_NONCE_GAP",
    "RULE_NONCE_TAKEN",
    "RULE_REQUEST_REJECTED",
    "RULE_ANSWER_UNKNOWN",
    "RULE_QUEUE_UNREADABLE",
    "RULE_QUEUE_UNWRITABLE",
    "RULE_QUEUE_NOT_STALLED",
    "RULE_QUEUE_CLOSED",
    "RULE_QUEUE_LOCKED",
    "Answer",
    "Outcome",
    "Reservation",
    "outcome_of",
    "is_rejected",
    "is_rejected_envelope",
    "send_with_nonce",
    "PreSignHook",
    # Phase timing
    "OnPhase",
    "PHASE_REQUEST_ID",
    "PHASE_POSTED",
    "PHASE_POLL_EMPTY",
    "PHASE_POLL_ANSWERED",
    "PHASE_RESULT_FETCHED",
    # Delivery polling
    "FAST_POLL_SCHEDULE",
    "PollSchedule",
    # Tools and off-chain capability
    "ToolManager",
    "MetadataRead",
    "offchain_blocker",
    # Chat contract
    "ChatReport",
    "chat_report",
    "is_chat_prompt",
    # Signing
    "Signer",
    "LocalSigner",
    # Domain models
    "ToolInfo",
    "ToolsForMarketplaceMech",
    "ToolSchema",
    # Exceptions
    "MechClientError",
    "RpcError",
    "SubgraphError",
    "ContractError",
    "ValidationError",
    "ConfigurationError",
    "TransactionError",
    "IPFSError",
    "ToolError",
    "AgentModeError",
    "PaymentError",
    "DeliveryTimeoutError",
    "OffchainRequestRejected",
    "OffchainTopUpFailed",
    "RequestIdMismatch",
    "RequestIdRpcError",
    "MechPriceExceeded",
]
