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

"""Marketplace service for orchestrating mech requests."""

import functools
import inspect
import logging
import secrets
from dataclasses import dataclass
from typing import (
    Any,
    Callable,
    Dict,
    FrozenSet,
    List,
    Literal,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
    TypedDict,
    Union,
    cast,
    get_args,
)

import requests
from aea_ledger_ethereum import EthereumCrypto
from eth_account import Account
from mech_client.domain.delivery import (
    DeliveryResult,
    OffchainDeliveryWatcher,
    OnchainDeliveryWatcher,
)
from mech_client.domain.delivery.poll import PollSchedule, validate_poll_schedule
from mech_client.domain.identification import Identification
from mech_client.domain.operator import read_expected_costs
from mech_client.domain.payment import PaymentStrategyFactory
from mech_client.domain.payment.addresses import DEPOSIT_PAYMENT_TYPES
from mech_client.domain.phases import (
    OnPhase,
    PHASE_POSTED,
    PHASE_REQUEST_ID,
    notify_phase,
)
from mech_client.domain.request_id import explicit_request_digest, request_digest
from mech_client.domain.signing import Signer
from mech_client.domain.tools import ToolManager
from mech_client.domain.tools.manager import identification_of, payment_asset
from mech_client.domain.tools.models import MetadataRead
from mech_client.infrastructure.blockchain.abi_loader import get_abi
from mech_client.infrastructure.blockchain.contracts import get_contract
from mech_client.infrastructure.blockchain.receipt_waiter import (
    wait_for_receipt,
    watch_for_marketplace_request_ids,
)
from mech_client.infrastructure.config import PaymentType
from mech_client.infrastructure.ipfs import IPFSClient, push_metadata_to_ipfs
from mech_client.services.base_service import BaseTransactionService
from mech_client.utils.constants import UINT256_MAX
from mech_client.utils.errors.exceptions import RpcError
from mech_client.utils.redaction import redacted, redacted_cause
from mech_client.utils.validators import ensure_checksummed_address
from safe_eth.eth import EthereumClient
from web3.contract import Contract as Web3Contract
from web3.exceptions import Web3Exception
from web3.types import TxReceipt

logger = logging.getLogger(__name__)

# HTTP status the offchain mech returns when the requester's prepaid balance is
# insufficient (structured 402 challenge, see mech task_execution handlers).
HTTP_PAYMENT_REQUIRED = 402
# HTTP status and verbatim ``reason`` a mech sends when the signed cap is below
# the least it charges for a run; the body carries that least as
# ``minimum_cap``. A deposit cannot fix it, only a higher cap can.
HTTP_BAD_REQUEST = 400
MINIMUM_CAP_REASON = "signed cap below the mech's minimum charge"
# The mech's answers to a stale or duplicate nonce (401, with a reason), to a
# nonce gap (503), and the client-error range the rest of its refusals fall in.
# A 503 with ``EXPLICIT_NONCE_DISABLED_REASON`` is the one an explicit-nonce
# request is resent sequentially for.
HTTP_UNAUTHORIZED = 401
HTTP_SERVICE_UNAVAILABLE = 503
HTTP_CLIENT_ERRORS = range(400, 500)
# The responseTimeout written into every request, in seconds: past it the
# mech is out of time by the request's own terms.
RESPONSE_TIMEOUT_SECONDS = 300
# Outbound HTTP timeout (seconds) for the offchain request POST.
OFFCHAIN_HTTP_TIMEOUT = 30

# How an offchain request is numbered, ``explicit`` or ``sequential``; see
# "Offchain Requests" in the docs.
NonceMode = Literal["explicit", "sequential"]
NONCE_MODE_EXPLICIT: NonceMode = "explicit"
NONCE_MODE_SEQUENTIAL: NonceMode = "sequential"
# Verbatim ``reason`` a mech sends with its 503 when explicit-nonce requests
# are not enabled on it.
EXPLICIT_NONCE_DISABLED_REASON = "explicit-nonce requests are not enabled on this mech"
# How long, from the latest block, an explicit-nonce authorisation stays
# settleable. The marketplace reverts a settlement past the signed deadline, so
# the window must cover the mech's execution and settlement, not only the
# answer; a mech refuses a request whose deadline is closer than its own floor.
EXPLICIT_NONCE_DEADLINE_SECONDS = 15 * 60
# The longest settlement window accepted: added to any block timestamp
# (which fits in 64 bits) it still fits the signed uint256 deadline.
MAX_DEADLINE_SECONDS = UINT256_MAX - 2**64
# Width of a requester-chosen nonce: random, so ids do not depend on ``mapNonces``.
EXPLICIT_NONCE_BITS = 256
# Without a chosen cap, an off-chain request signs this multiple of the
# expected cost the mech publishes for the tool.
DEFAULT_CAP_FACTOR = 2
# A cap derived from the manifest above this many times the mech's advertised
# maximum is refused unless the requester passes their own.
MAX_DERIVED_CAP_FACTOR = 10
# Hard cap on auto-deposit: refuse to top up more than this multiple of the
# requester's signed ``max_delivery_rate`` in a single retry. The mech URL is
# auto-discovered from on-chain metadata, so without a cap a compromised or
# buggy mech could return a huge ``required`` and drain the user's wallet
# into their own balance tracker. Funds aren't stolen (they sit in the user's
# tracker, bounded by ``check_balance``) but they're locked up and the user's
# wallet drained. 10x is generous for legitimate price moves between
# signature and request, tight enough that catastrophic drain stays bounded.
_MAX_AUTO_DEPOSIT_RATIO = 10
# What handle_cli_errors answers with its MECHX_CHAIN_RPC hint
_RPC_TRANSPORT_ERRORS = (
    requests.exceptions.HTTPError,
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
)


def _accepted_note(accepted_ids: List[str], request_nonces: List[int]) -> str:
    """Name the requests accepted earlier in a failed call, if any.

    :param accepted_ids: Hex ids accepted earlier in the call, in order
    :param request_nonces: Nonces of every request in the call
    :return: The note to append to the error message, or ""
    """
    if not accepted_ids:
        return ""
    accepted = ", ".join(
        f"{rid} (nonce {n})" for rid, n in zip(accepted_ids, request_nonces)
    )
    return f" Accepted earlier in this call, not watched: {accepted}."


def _derivation_failed(
    e: Exception, nonce: Optional[int], note: str = ""
) -> ValueError:
    """Log a failed request-id derivation and build the error a caller sees.

    A library error's text can carry the RPC URL and its key, so the log gets
    it redacted and the error names only its type.

    :param e: The RPC or transport failure
    :param nonce: The nonce whose id was being derived, None if not yet chosen
    :param note: Appended to the message, e.g. the requests accepted earlier
    :return: The ValueError to raise from ``e``
    """
    which = "the next nonce" if nonce is None else f"nonce {nonce}"
    logger.warning(f"Request id derivation failed for {which}: {redacted_cause(e)}")
    message = (
        f"Failed to derive the request id for {which} ({type(e).__name__}); "
        "see the log or the chained cause." + note
    )
    if isinstance(e, _RPC_TRANSPORT_ERRORS):
        return RequestIdRpcError(message)
    return ValueError(message)


# Request fields the metadata builders set; an extra attribute may not replace
# them. ``nonce`` is not one: it is the metadata salt, which a caller may pin
# so a resend signs the same request id.
RESERVED_REQUEST_KEYS: FrozenSet[str] = frozenset({"prompt", "tool"})


def validate_request_shape(
    prompts: Tuple[str, ...],
    tools: Tuple[str, ...],
    extra_attributes: Optional[Dict[str, Any]],
) -> None:
    """
    Refuse a request every mech would fail, before anything is read or sent.

    A mech charges the full signed cap for a run that fails because of the
    request, so these are checked locally. An empty prompt is allowed: a tool
    may read its inputs from extra attributes. Only the arguments are read; the
    tool list is checked against the mech's already fetched manifest by
    ``MarketplaceService._validate_tools``.

    :param prompts: The prompt of each request
    :param tools: The tool of each request
    :param extra_attributes: Extra attributes merged into each request
    :raises ValueError: If a prompt is not a string, a tool is empty, or an extra attribute
        replaces a field the request sets itself
    """
    for index, prompt in enumerate(prompts):
        if not isinstance(prompt, str):
            raise ValueError(f"Prompt {index + 1} is not a string")
    for index, tool in enumerate(tools):
        if not isinstance(tool, str) or not tool.strip():
            raise ValueError(f"Tool {index + 1} is empty")
    clobbered = sorted((extra_attributes or {}).keys() & RESERVED_REQUEST_KEYS)
    if clobbered:
        raise ValueError(
            f"Extra attributes may not set {', '.join(clobbered)}; the request "
            f"sets these itself"
        )


def _safe_int(value: Any, default: int = 0) -> int:
    """Coerce ``value`` to ``int`` with a numeric fallback.

    The 402 challenge body comes from an untrusted source (the mech). A buggy
    or hostile mech can send ``"required": "N/A"`` or similar non-numeric
    strings; ``int(...)`` would raise ``ValueError`` and surface as a raw
    traceback to the requester. Falling back to ``default`` here turns a
    malformed field into an actionable "insufficient balance" message
    downstream instead.

    :param value: the value to coerce.
    :param default: the value to return when ``value`` is None or not coercible.
    :return: an int.
    """
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class OnchainRequestResult(TypedDict):
    """What :meth:`MarketplaceService.send_request` returns on the on-chain path.

    The shape is a documented public contract, so spell it out: a key typo at
    a call site is then a mypy error rather than a runtime ``KeyError``.

    ``receipt`` is web3's ``TxReceipt``, an ``AttributeDict`` — a dict subclass
    that also allows attribute access, which a plain ``Dict[str, Any]`` would
    have hidden from consumers.
    """

    tx_hash: str
    request_ids: List[str]
    receipt: TxReceipt
    deliveries: Dict[str, DeliveryResult]


class OffchainRequestResult(TypedDict):
    """What :meth:`MarketplaceService.send_request` returns on the offchain path.

    There is no transaction to report, so ``tx_hash`` and ``receipt`` are
    always ``None`` — typed as such rather than ``Optional`` so that the two
    cannot be described independently. ``request_ids`` is populated here too.
    """

    tx_hash: None
    request_ids: List[str]
    nonces: List[int]
    receipt: None
    deliveries: Dict[str, DeliveryResult]


class _FieldsError(ValueError):
    """A ``ValueError`` whose keyword-only fields survive pickle and copy."""

    def __reduce__(self) -> Tuple[Any, ...]:
        """Rebuild with the keyword-only fields, which ``args`` lacks.

        :return: The callable and arguments that rebuild this exception
        """
        fields = {k: v for k, v in vars(self).items() if not k.startswith("_")}
        return functools.partial(type(self), str(self), **fields), ()


class _OffchainRequestError(_FieldsError):
    """An error about one request of an offchain call."""


class OffchainRequestRejected(_OffchainRequestError):
    """The mech answered an offchain request with an HTTP error."""

    def __init__(  # pylint: disable=too-many-arguments  # the spec's fields, kw-only
        self,
        message: str,
        *,
        request_id: str,
        nonce: int,
        status: int,
        reason: str,
        unsent: List[int],
        deposited: int = 0,
    ) -> None:
        """
        Initialize the rejection.

        :param message: Human-readable error message
        :param request_id: Hex id of the rejected request, as in ``request_ids``
        :param nonce: Marketplace nonce of the rejected request
        :param status: HTTP status the mech answered with
        :param reason: The mech's ``reason`` as a string, else the HTTP reason
        :param unsent: Nonces of this call after the rejected one, not sent
        :param deposited: Amount auto-deposited for this request before the
            mech answered 402 again, else 0
        """
        super().__init__(message)
        self.request_id = request_id
        self.nonce = nonce
        self.status = status
        self.reason = reason
        self.unsent = unsent
        self.deposited = deposited

    @property
    def retryable(self) -> bool:
        """True for HTTP 503; the mech uses it mostly, not only, for transient failures."""
        return self.status == HTTP_SERVICE_UNAVAILABLE


class OffchainTopUpFailed(_OffchainRequestError):
    """The auto top-up after the mech's HTTP 402 failed; the request was not accepted.

    It is raised before the request is POSTed again, so the mech only ever
    answered 402 to it. ``deposit_sent`` is False only when the top-up was
    refused before any deposit transaction (approval or deposit) could be
    sent: an unsupported payment type, a shortfall above the safety cap or
    above ``max_price``, or a wallet balance below the shortfall.
    """

    def __init__(  # pylint: disable=too-many-arguments  # the spec's fields, kw-only
        self,
        message: str,
        *,
        request_id: str,
        nonce: int,
        unsent: List[int],
        deposit_sent: bool = True,
    ) -> None:
        """
        Initialize the failure.

        :param message: Human-readable error message, naming the top-up's cause
        :param request_id: Hex id of the request, as in ``request_ids``
        :param nonce: Marketplace nonce of the request
        :param unsent: Nonces of this call after this one, not sent
        :param deposit_sent: Whether a deposit transaction may have been sent;
            True unless the top-up was refused before any could be
        """
        super().__init__(message)
        self.request_id = request_id
        self.nonce = nonce
        self.unsent = unsent
        self.deposit_sent = deposit_sent


class RequestIdMismatch(_FieldsError):
    """The RPC's ``getRequestId`` disagrees with the locally derived request id.

    Raised before ``on_request_id`` and before signing: nothing of this
    request was signed or sent.
    """

    def __init__(
        self, message: str, *, expected: str, reported: str, nonce: int
    ) -> None:
        """
        Initialize the mismatch.

        :param message: Human-readable error message
        :param expected: Hex id derived locally, unprefixed as in ``request_ids``
        :param reported: Hex id the RPC's ``getRequestId`` answered
        :param nonce: Marketplace nonce of the request
        """
        super().__init__(message)
        self.expected = expected
        self.reported = reported
        self.nonce = nonce


class RequestIdRpcError(RpcError, ValueError):
    """The RPC could not be reached while deriving an off-chain request id.

    A ``ValueError``, as every derivation failure is, and an ``RpcError``, so
    the CLI points at the RPC.
    """


class MechPriceExceeded(_FieldsError):
    """The mech's price for the call is above the caller's ``max_price``.

    Raised before any deposit, signature or POST.
    """

    def __init__(self, message: str, *, price: int, max_price: int) -> None:
        """
        Initialize the refusal.

        :param message: Human-readable error message
        :param price: The mech's ``max_delivery_rate`` times the request count
        :param max_price: The caller's cap
        """
        super().__init__(message)
        self.price = price
        self.max_price = max_price


class MechInfo(NamedTuple):
    """What the mech contract says about a mech."""

    mech: str
    service_id: int
    payment_type: PaymentType
    # per request, in the payment asset's base units
    max_delivery_rate: int


def _check_prior_reads(
    mech_address: str,
    mech_info: Optional[MechInfo],
    tools_metadata: Optional[MetadataRead],
    terms_report: Optional[Dict[str, Any]],
    capped: bool,
    chain_id: Optional[int],
) -> Optional[Identification]:
    """Refuse reads passed to ``send_request`` that are not what it would read.

    :param mech_address: The priority mech the request goes to
    :param mech_info: The caller's :class:`MechInfo`, or None
    :param tools_metadata: The caller's :class:`MetadataRead`, or None
    :param terms_report: The caller's earlier terms report, or None
    :param capped: Whether ``max_price`` or ``max_cost`` was given
    :param chain_id: The request's chain, which a terms report must name;
        None when no report was passed
    :return: The identification outcome the terms report records, or None
    :raises ValueError: for a value of another kind, mech info for another
        mech, or mech info with neither cap to bound a stale rate
    """
    _check_metadata_kind(tools_metadata)
    if mech_info is not None:
        if not capped:
            raise ValueError(
                "mech_info needs max_price or max_cost: its rate is used as "
                "passed, and only a cap bounds what a stale one can cost"
            )
        if not isinstance(mech_info, MechInfo):
            raise ValueError(
                f"mech_info must be the MechInfo that mech_info() returns, "
                f"got {type(mech_info).__name__}"
            )
        _, service_id, payment_type, rate = mech_info
        if (
            not isinstance(payment_type, PaymentType)
            or not all(
                isinstance(n, int) and not isinstance(n, bool)
                for n in (service_id, rate)
            )
            or not 0 <= rate <= UINT256_MAX
            or service_id < 0
        ):
            raise ValueError(
                f"mech_info {mech_info!r} is not a MechInfo as mech_info() reads it"
            )
        if str(mech_info.mech).lower() != str(mech_address).lower():
            raise ValueError(
                f"mech_info is for mech {mech_info.mech}, not the priority mech "
                f"{mech_address}"
            )
    if terms_report is None:
        return None
    return identification_of(terms_report, mech_address, cast(int, chain_id))


def _check_metadata_kind(tools_metadata: Optional[MetadataRead]) -> None:
    """Refuse a passed metadata read that is not one read_tools_metadata made.

    :param tools_metadata: The caller's :class:`MetadataRead`, or None
    :raises ValueError: if it is of another type or names no service id
    """
    if tools_metadata is None:
        return
    if not isinstance(tools_metadata, MetadataRead):
        raise ValueError(
            f"tools_metadata must be the MetadataRead that read_tools_metadata() "
            f"returns, got {type(tools_metadata).__name__}"
        )
    read_for = tools_metadata.service_id
    if not isinstance(read_for, int) or isinstance(read_for, bool):
        raise ValueError(
            "tools_metadata names no service_id: pass the MetadataRead that "
            "read_tools_metadata(service_id) returns, which records it"
        )


def _check_read_matches(
    tools_metadata: Optional[MetadataRead],
    service_id: int,
    terms_report: Optional[Dict[str, Any]],
    metadata: Any,
) -> None:
    """Refuse passed reads that belong to another service or document.

    :param tools_metadata: The caller's read, already checked by ``_check_prior_reads``
    :param service_id: The mech's service id, as read or passed
    :param terms_report: The caller's terms report, or None
    :param metadata: The metadata document this request uses
    :raises ValueError: if the read was made for another service, or the
        report's ``terms_url`` differs from the one the document publishes
    """
    if tools_metadata is not None and tools_metadata.service_id != service_id:
        raise ValueError(
            f"tools_metadata was read for service {tools_metadata.service_id}, "
            f"not the mech's service {service_id}"
        )
    # a report built without a document, or a request whose read failed, has
    # nothing to compare; the notice is rebuilt from this request's document
    if (
        terms_report is None
        or terms_report.get("terms_url") is None
        or not isinstance(metadata, dict)
    ):
        return
    published = ToolManager.extract_terms_url(metadata)
    if terms_report.get("terms_url") != published:
        raise ValueError(
            f"terms_report gives terms_url {terms_report.get('terms_url')!r}, but "
            f"the mech's metadata publishes {published!r}: it was made from "
            f"another document"
        )


_HOOK_NEW, _HOOK_RECEIVED, _HOOK_POSTING = range(3)


class PreSignHook:
    """An ``on_request_id`` that records how far ``send_request`` got with it.

    ``received`` is set as soon as ``send_request`` is handed the hook, and
    ``posting`` just before a request is POSTed to the mech, after it was
    signed. A caller can then tell a failure that reached no mech (received,
    not posting) from one that may have (posting), and both from a hook that
    never reached ``send_request`` at all.

    ``deposited`` is what the request's 402 auto-deposits have moved so far.
    A resend of the same request is handed a new hook that starts from it,
    so the request's deposits, across every resend, stay within one
    ``max_price``.
    """

    def __init__(
        self,
        inner: Optional[Callable[[bytes, int], Any]] = None,
        *,
        deposited: int = 0,
    ) -> None:
        """
        Initialize the hook.

        :param inner: The caller's own ``on_request_id``, run when called
        :param deposited: What earlier sends of the same request deposited
        """
        self._inner = inner
        self._stage = _HOOK_NEW
        self._deposited = deposited

    @property
    def deposited(self) -> int:
        """What the request's auto-deposits have moved, earlier resends included."""
        return self._deposited

    def record_deposit(self, amount: int) -> None:
        """Count a confirmed auto-deposit (``send_request`` calls this).

        :param amount: The amount the deposit moved
        """
        self._deposited += amount

    @property
    def received(self) -> bool:
        """Whether ``send_request`` was handed the hook."""
        return self._stage >= _HOOK_RECEIVED

    @property
    def posting(self) -> bool:
        """Whether ``send_request`` reached the POST of a request."""
        return self._stage >= _HOOK_POSTING

    def mark_received(self) -> None:
        """Mark that ``send_request`` was handed the hook (it calls this).

        :raises ValueError: If the hook was already handed to a send
        """
        if self.received:
            raise ValueError("a PreSignHook serves one send_request; make a new one")
        self._stage = _HOOK_RECEIVED

    def mark_posting(self) -> None:
        """Mark that a request is about to be POSTed (``send_request`` calls this).

        :raises ValueError: If the hook was never marked received
        """
        if not self.received:
            raise ValueError("a PreSignHook cannot be posting before it is received")
        self._stage = _HOOK_POSTING

    def __call__(self, request_id: bytes, nonce: int) -> Any:
        """
        Run the wrapped hook.

        :param request_id: The raw 32-byte request id about to be signed
        :param nonce: Its marketplace nonce
        :return: What the wrapped hook returned, so ``send_request`` refuses
            an awaitable before signing
        """
        return None if self._inner is None else self._inner(request_id, nonce)


@dataclass
class _DepositBudget:
    """What one ``send_request`` call's 402 auto-deposits may move together.

    The deposits of one call never exceed its ``max_price`` in total, and a
    call made with a ``PreSignHook`` starts from what earlier resends of the
    same request deposited; with ``max_price=None`` only
    ``_MAX_AUTO_DEPOSIT_RATIO`` bounds each deposit.
    """

    max_price: Optional[int]
    deposited: int = 0
    hook: Optional["PreSignHook"] = None

    def record(self, amount: int) -> None:
        """Count a confirmed deposit here and on the request's hook.

        :param amount: The amount the deposit moved
        """
        self.deposited += amount
        if self.hook is not None:
            self.hook.record_deposit(amount)

    def allows(self, amount: int) -> bool:
        """Whether ``amount`` more fits within the call's ``max_price``.

        :param amount: the deposit about to be sent
        :return: True when it fits, or when there is no ``max_price``
        """
        return self.max_price is None or self.deposited + amount <= self.max_price


class _MechRefusal(ValueError):
    """A 402 path the offchain request could not get past."""

    def __init__(
        self, message: str, response: requests.Response, deposited: int = 0
    ) -> None:
        """
        Initialize the refusal.

        :param message: Human-readable error message
        :param response: The mech's last HTTP response
        :param deposited: Amount auto-deposited before that response
        """
        super().__init__(message)
        self.response = response
        self.deposited = deposited


class _DepositRefused(ValueError):
    """An auto-deposit refused before any approval or deposit transaction was sent."""


class _TopUpFailure(ValueError):
    """An auto top-up that failed on the requester's side.

    It is raised before the request is POSTed again, so the mech only ever
    answered 402 to it.
    """

    def __init__(self, message: str, *, deposit_sent: bool) -> None:
        """
        Initialize the failure.

        :param message: Human-readable error message
        :param deposit_sent: False only when the top-up was refused before
            any deposit transaction (approval or deposit) could be sent
        """
        super().__init__(message)
        self.deposit_sent = deposit_sent


#: The two are a discriminated union rather than one shape with optional
#: fields: `tx_hash` and `receipt` are set together or absent together, and
#: `Optional` on both would admit the two states where only one is filled in.
RequestResult = Union[OnchainRequestResult, OffchainRequestResult]


@dataclass(frozen=True)
class PaymentChallenge:
    """Typed view of the structured 402 challenge the mech returns.

    Keeping this typed (rather than a bare ``Dict[str, Any]``) means a key
    typo at a call site is a mypy error rather than a runtime ``KeyError``,
    and the ``shortfall`` math lives in one place instead of being
    re-computed at every consumer.
    """

    required: int
    current_balance: int
    pay_to: str
    asset: str
    chain_id: int
    error: str

    @property
    def shortfall(self) -> int:
        """The deficit the requester needs to top up. Never negative.

        ``current_balance`` is net of in-flight reservations and may be
        negative, which raises the deficit above ``required``.

        :return: ``required`` less ``current_balance``, floored at zero.
        """
        return max(0, self.required - self.current_balance)


class MarketplaceService(
    BaseTransactionService
):  # pylint: disable=too-many-instance-attributes,too-few-public-methods
    """Service for orchestrating mech marketplace requests.

    Composes payment strategies, execution strategies, tool management,
    and delivery watching to provide high-level marketplace operations.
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
        Initialize marketplace service.

        :param chain_config: Chain configuration name (gnosis, base, etc.)
        :param agent_mode: True for agent mode (Safe), False for client mode (EOA)
        :param crypto: Ethereum crypto object for local signing (alternative to signer)
        :param safe_address: Safe address (required for agent mode)
        :param ethereum_client: Ethereum client (required for agent mode)
        :param signer: Signer for externalized signing (alternative to crypto)
        :param rpc_url: RPC endpoint for this service; None keeps the
            MECHX_CHAIN_RPC / operate config / mechs.json lookup
        """
        super().__init__(
            chain_config=chain_config,
            agent_mode=agent_mode,
            crypto=crypto,
            safe_address=safe_address,
            ethereum_client=ethereum_client,
            signer=signer,
            rpc_url=rpc_url,
        )

        # Create tool manager
        self.tool_manager = ToolManager(chain_config, rpc_url=rpc_url)

        # Create IPFS client
        self.ipfs_client = IPFSClient()

    def _log_terms_notice(
        self,
        mech_address: str,
        metadata: Any,
        identification: Optional[Identification] = None,
    ) -> None:
        """
        State whose terms apply before the request is signed.

        A Valory mech gets the approved Valory notice. Any other mech, or one
        the check could not identify, gets the terms link its operator
        published, passed on as published: this client states no terms on
        that operator's behalf. A check that could not complete is logged as
        a warning.

        :param mech_address: The address of the mech about to be called
        :param metadata: The mech's already fetched metadata document, or None
        :param identification: The identification outcome read from the
            caller's earlier terms report, or None to look it up
        """
        if identification is None:
            report = self.tool_manager.terms_report(mech_address, metadata)
        else:
            report = self.tool_manager.terms_report(
                mech_address, metadata, identification=identification
            )
        if report["valory_operated"]:
            logger.info(report["terms"])
            return
        note = report.get("identification_note")
        if note:
            logger.warning(note)
        terms_url = report.get("terms_url")
        if terms_url:
            logger.info(f"The operator of this Mech publishes terms at {terms_url}")

    async def send_request(  # pylint: disable=too-many-arguments,too-many-locals
        self,
        prompts: Tuple[str, ...],
        tools: Tuple[str, ...],
        priority_mech: Optional[str] = None,
        use_prepaid: bool = False,
        use_offchain: bool = False,
        auto_deposit: bool = False,
        extra_attributes: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        nonce_mode: Optional[NonceMode] = None,
        deadline_seconds: int = EXPLICIT_NONCE_DEADLINE_SECONDS,
        max_cost: Optional[int] = None,
        nonces: Optional[Sequence[int]] = None,
        on_request_id: Optional[Callable[[bytes, int], None]] = None,
        max_price: Optional[int] = None,
        on_phase: Optional[OnPhase] = None,
        mech_info: Optional[MechInfo] = None,
        tools_metadata: Optional[MetadataRead] = None,
        poll_schedule: Optional[PollSchedule] = None,
        terms_report: Optional[Dict[str, Any]] = None,
    ) -> RequestResult:
        """
        Send marketplace request(s) to mech(s).

        Off-chain, the requester sets the cap signed into each request and the
        mech charges its actual cost at delivery, at or below it; what it does
        not charge stays in the requester's balance. The cap is ``max_cost``
        when given, else :data:`DEFAULT_CAP_FACTOR` times the expected cost the
        mech's manifest publishes for the tool, else the mech's advertised
        ``maxDeliveryRate``. On-chain the marketplace records the advertised
        ``maxDeliveryRate`` as the charge, so that is what is signed, and a
        ``max_cost`` below it refuses the request before anything is sent.

        :param prompts: Tuple of prompt strings
        :param tools: Tuple of tool identifiers
        :param priority_mech: Priority mech address (optional)
        :param use_prepaid: Use prepaid balance instead of per-request payment
        :param use_offchain: Use offchain mech (URL discovered from metadata)
        :param auto_deposit: On an offchain HTTP 402, top up the prepaid balance
            with the shortfall and retry once (only applies to the offchain path)
        :param extra_attributes: Extra attributes for metadata. An
            ``extra_attributes["nonce"]`` replaces the random metadata salt,
            so the same inputs sign the same request id.
        :param timeout: Timeout for delivery watching
        :param nonce_mode: ``explicit`` or ``sequential``, see :data:`NonceMode`.
            None picks ``sequential`` when ``nonces`` is given, else
            ``explicit``. ``nonces`` are marketplace counter values, so
            ``explicit`` with ``nonces`` is refused. On-chain requests take
            their nonce from the marketplace and ignore this.
        :param deadline_seconds: How long from the latest block an explicit
            request stays settleable, see :data:`EXPLICIT_NONCE_DEADLINE_SECONDS`.
            Sequential and on-chain requests ignore this.
        :param max_cost: The most to pay per request, in base units of the
            mech's payment asset. Off-chain it is the signed cap; on-chain
            the advertised charge must be at or below it.
        :param nonces: Offchain only: the marketplace nonce for each prompt,
            instead of ``mapNonces(sender) + i``. Integers, strictly
            increasing, none below ``mapNonces(sender)``. Sequential only.
        :param on_request_id: Offchain only, synchronous: called with each raw
            32-byte request id and its nonce just before the request is
            signed. A sequential id is first derived locally from
            ``domainSeparator()`` and checked against ``getRequestId``; an
            explicit id is read from ``getRequestIdWithNonce``. An explicit
            request resent sequentially calls it again with the new id and
            nonce. If it raises, that
            request and the rest of the call are neither signed nor sent;
            earlier ones were already sent.
        :param max_price: The most the requests may cost, in the payment
            asset's base units. When the mech's ``max_delivery_rate`` times
            the number of prompts exceeds it, :class:`MechPriceExceeded` is
            raised before any deposit, signature or POST. It also bounds the
            call's auto-deposits after an HTTP 402: together they never
            exceed it, and a shortfall that would take them past it is
            refused (:class:`OffchainTopUpFailed`) before that deposit is
            sent. ``None`` sets no cap; each auto-deposit keeps its
            ``_MAX_AUTO_DEPOSIT_RATIO`` bound either way.
        :param on_phase: Phase callback, see :mod:`mech_client.domain.phases`.
        :param mech_info: The priority mech's :class:`MechInfo` as
            :meth:`mech_info` returned it, to skip reading it again (three
            contract calls). Its ``mech`` must be the priority mech. None
            reads it, as before. Its ``max_delivery_rate`` is used as read:
            on-chain it is the charge signed and, for native payment, the
            value sent, so a rate below the mech's current one makes the
            transaction revert and one above it pays more; off-chain it is the
            cap signed when ``max_cost`` is None. Only ``max_price`` and
            ``max_cost`` bound what a stale rate can cost, so a ``mech_info``
            passed without either is refused. Pass a fresh read.
        :param tools_metadata: The :class:`MetadataRead` that
            ``tool_manager.read_tools_metadata(service_id)`` returned for the
            mech's service, to skip reading it again (a contract call and a
            manifest fetch). The tool check, the derived cap, the terms link
            and the off-chain URL come from it. Re-checked here: its type and
            its ``service_id``, which must be the mech's (a read with none is
            refused). Not re-checked: that the document still hashes to the
            CID (``read_tools_metadata`` checked that when it read it, and a
            caller-built read skips it) and that the service's on-chain
            metadata URI has not changed since. A failed read passed here is
            treated as a failed read. None reads it, as before.
        :param poll_schedule: The delivery watcher's poll schedule, see
            :mod:`mech_client.domain.delivery.poll`
        :param terms_report: A ``tool_manager.terms_report`` (or
            ``mech_report``) result for this mech and chain, to skip the
            identification DNS lookups; see "Price cap, mech info and RPC"
            in the README for what is checked. None looks it up.
        :return: A :class:`RequestResult` with ``tx_hash`` and ``receipt``
            (both ``None`` on the offchain path, which has no transaction),
            ``request_ids``, and ``deliveries`` mapping each request ID to a
            :class:`DeliveryResult` carrying the parsed content the mech
            delivered, the gateway URL it was read from and, for offchain
            delivery, what the mech charged. ``deliveries`` has the same shape
            regardless of whether delivery was on-chain or offchain. The
            offchain result also lists the ``nonces`` used.
            A mech's HTTP error raises :class:`OffchainRequestRejected`, a
            failed auto top-up after its 402 :class:`OffchainTopUpFailed`, a
            price above ``max_price`` :class:`MechPriceExceeded`, and an RPC
            whose ``getRequestId`` disagrees with the local derivation
            :class:`RequestIdMismatch` before signing.
        """
        if isinstance(on_request_id, PreSignHook):
            on_request_id.mark_received()
        # Validate inputs
        if len(prompts) != len(tools):
            raise ValueError(
                f"Number of prompts ({len(prompts)}) must match number of tools ({len(tools)})"
            )
        validate_request_shape(prompts, tools, extra_attributes)
        if nonce_mode is None:
            nonce_mode = (
                NONCE_MODE_SEQUENTIAL if nonces is not None else NONCE_MODE_EXPLICIT
            )
        if nonce_mode not in get_args(NonceMode):
            raise ValueError(
                f"Unknown nonce_mode {nonce_mode!r}; expected one of {get_args(NonceMode)}"
            )
        if nonces is not None and nonce_mode != NONCE_MODE_SEQUENTIAL:
            raise ValueError(
                "nonces are marketplace counter values and need "
                f"nonce_mode={NONCE_MODE_SEQUENTIAL!r}"
            )
        if (
            not isinstance(deadline_seconds, int)
            or isinstance(deadline_seconds, bool)
            or not 0 < deadline_seconds <= MAX_DEADLINE_SECONDS
        ):
            raise ValueError(
                f"deadline_seconds must be a whole number of seconds from 1 to "
                f"{MAX_DEADLINE_SECONDS}, got {deadline_seconds!r}"
            )
        if max_cost is not None and not 0 < max_cost <= UINT256_MAX:
            raise ValueError(
                f"max_cost must be a positive amount no larger than a contract "
                f"can carry (2**256 - 1), got {max_cost}"
            )
        if not use_offchain and (nonces is not None or on_request_id is not None):
            raise ValueError("nonces and on_request_id apply only to offchain requests")
        if nonces is not None:
            if len(nonces) != len(prompts):
                raise ValueError(
                    f"Number of nonces ({len(nonces)}) must match number of prompts ({len(prompts)})"
                )
            if not all(isinstance(n, int) and not isinstance(n, bool) for n in nonces):
                raise ValueError(f"Nonces {list(nonces)} must be integers")
            if any(b <= a for a, b in zip(nonces, nonces[1:])):
                raise ValueError(f"Nonces {list(nonces)} must be strictly increasing")

        if max_price is not None and (
            not isinstance(max_price, int) or isinstance(max_price, bool)
        ):
            raise ValueError(f"max_price {max_price!r} must be an integer")
        poll_schedule = validate_poll_schedule(poll_schedule)

        marketplace_contract = self.marketplace_contract()

        priority_mech_address = priority_mech or self.mech_config.priority_mech_address
        if not priority_mech_address:
            raise ValueError("No priority mech address specified")
        identification = _check_prior_reads(
            priority_mech_address,
            mech_info,
            tools_metadata,
            terms_report,
            capped=max_price is not None or max_cost is not None,
            chain_id=(
                None
                if terms_report is None
                else self.mech_config.ledger_config.chain_id
            ),
        )
        info = self.mech_info(priority_mech_address) if mech_info is None else mech_info
        _, service_id, payment_type, advertised_max = info

        # One metadata read per request: the tool check, the terms notice, the
        # expected costs and the offchain URL lookup all derive from this document.
        read = (
            self.tool_manager.read_tools_metadata(service_id)
            if tools_metadata is None
            else tools_metadata
        )
        metadata = read.document
        # a passed read was not fetched: these run before it is used
        _check_read_matches(tools_metadata, service_id, terms_report, metadata)
        self._validate_tools(tools, service_id, metadata)
        max_delivery_rate = self._resolve_signed_rate(
            tools=tools,
            metadata=metadata,
            payment_type=payment_type,
            advertised_max=advertised_max,
            max_cost=max_cost,
            use_offchain=use_offchain,
        )
        # the rate signed into each request, which bounds what the mech can charge
        price = max_delivery_rate * len(prompts)
        if max_price is not None and price > max_price:
            raise MechPriceExceeded(
                f"Mech {info.mech} charges up to {price} for {len(prompts)} "
                f"request(s) ({max_delivery_rate} each), above max_price "
                f"{max_price}. Nothing was paid, signed or sent.",
                price=price,
                max_price=max_price,
            )

        response_timeout = RESPONSE_TIMEOUT_SECONDS

        self._log_terms_notice(priority_mech_address, metadata, identification)

        # Branch between on-chain and off-chain flows
        if use_offchain:
            offchain_url = self.tool_manager.offchain_url_from_metadata(
                service_id, read
            )
            logger.info(f"Discovered offchain URL for the mech: {offchain_url}")

            return await self._send_offchain_request(
                marketplace_contract=marketplace_contract,
                prompts=prompts,
                tools=tools,
                priority_mech_address=priority_mech_address,
                max_delivery_rate=max_delivery_rate,
                payment_type=payment_type,
                response_timeout=response_timeout,
                mech_offchain_url=offchain_url,
                extra_attributes=extra_attributes,
                timeout=timeout or 300.0,
                auto_deposit=auto_deposit,
                nonce_mode=nonce_mode,
                deadline_seconds=deadline_seconds,
                nonces=nonces,
                on_request_id=on_request_id,
                max_price=max_price,
                fallback_rate=advertised_max if max_cost is None else None,
                on_phase=on_phase,
                poll_schedule=poll_schedule,
            )

        # On-chain flow
        # Create payment strategy
        payment_strategy = PaymentStrategyFactory.create(
            payment_type=payment_type,
            ledger_api=self.ledger_api,
            chain_id=self.mech_config.ledger_config.chain_id,
        )

        # Prepare metadata and upload to IPFS
        logger.info("Uploading metadata to IPFS...")
        data_hashes = []
        for prompt, tool in zip(prompts, tools):
            data_hash, _ = push_metadata_to_ipfs(prompt, tool, extra_attributes or {})
            data_hashes.append(data_hash)
        logger.info(f"Uploaded {len(data_hashes)} metadata hash(es) to IPFS")

        # Handle payment (approval if needed)
        # `is_token()` also matches TOKEN_NVM_USDC, which the factory routes
        # to NVMPaymentStrategy (no ERC20 approve) — gate on the exact types
        # that resolve to TokenPaymentStrategy, mirroring factory.py:59.
        if not use_prepaid and payment_type in (
            PaymentType.OLAS_TOKEN,
            PaymentType.USDC_TOKEN,
        ):
            balance_tracker = payment_strategy.get_balance_tracker_address()
            # The marketplace pulls up to `price` via
            # `BalanceTracker.checkAndRecordDeliveryRates`, so approve that much.
            # Check balance
            logger.info(f"Checking {payment_type.name} token balance...")
            sender = self.executor.get_sender_address()
            if not payment_strategy.check_balance(sender, price):
                raise ValueError(
                    f"Insufficient balance for token payment. Required: {price} wei. "
                    f"Please check your token balance for address: {sender}"
                )

            # Approve. TokenPaymentStrategy.approve_if_needed always returns
            # the hash of a sent transaction or raises; the base signature is
            # Optional[str] only because NativePaymentStrategy is a no-op.
            logger.info(
                f"Approving {price} wei ({max_delivery_rate} per request "
                f"x {len(prompts)}) for spender {balance_tracker}..."
            )
            approval_tx_hash = cast(
                str,
                payment_strategy.approve_if_needed(
                    payer_address=sender,
                    spender_address=balance_tracker,
                    amount=price,
                    executor=self.executor,
                ),
            )
            # Wait for the approval to be mined before submitting the request.
            # Otherwise the request transaction is built on the pre-approval
            # ("latest") nonce while the approval is still pending, so both grab
            # the same nonce -> "replacement transaction underpriced", and the
            # allowance may not yet be on-chain when the request pulls payment.
            approval_receipt = wait_for_receipt(approval_tx_hash, self.ledger_api)
            if approval_receipt.get("status") != 1:
                raise ValueError(
                    f"Token approval transaction reverted. Hash: {approval_tx_hash}. "
                    f"The request was not sent. This often means the approval ran "
                    f"out of gas; check the transaction on the block explorer."
                )
            logger.info("Token approval complete")

        logger.info("Submitting marketplace request transaction...")
        tx_hash = self._send_marketplace_request(
            marketplace_contract=marketplace_contract,
            data_hashes=data_hashes,
            max_delivery_rate=max_delivery_rate,
            payment_type=payment_type,
            priority_mech=priority_mech_address,
            response_timeout=response_timeout,
            use_prepaid=use_prepaid,
        )
        for _ in data_hashes:
            notify_phase(on_phase, PHASE_POSTED)
        tx_url = self.mech_config.transaction_url.format(transaction_digest=tx_hash)
        logger.info(f"Transaction submitted: {tx_url}")

        # Wait for receipt and check success
        receipt = wait_for_receipt(tx_hash, self.ledger_api)
        if receipt.get("status") != 1:
            raise ValueError(
                f"Transaction reverted. Hash: {tx_hash}. "
                f"This may indicate insufficient gas or a contract error. "
                f"Check the transaction on the block explorer: "
                f"{tx_url}"
            )
        request_ids = watch_for_marketplace_request_ids(
            marketplace_contract, self.ledger_api, tx_hash, tx_receipt=receipt
        )
        logger.info(f"Transaction confirmed: {tx_url}")

        # Watch for on-chain delivery (scan from tx block to catch all Deliver events)
        logger.info("Waiting for mech delivery...")
        watcher = OnchainDeliveryWatcher(
            marketplace_contract,
            self.ledger_api,
            timeout,
            on_phase=on_phase,
            poll_schedule=poll_schedule,
        )
        tx_block = receipt.get("blockNumber")
        results = await watcher.watch(request_ids, from_block=tx_block)

        return {
            "tx_hash": tx_hash,
            "request_ids": request_ids,
            "deliveries": results,
            "receipt": receipt,
        }

    def _resolve_signed_rate(  # pylint: disable=too-many-arguments
        self,
        tools: Tuple[str, ...],
        metadata: Any,
        payment_type: PaymentType,
        advertised_max: int,
        max_cost: Optional[int],
        use_offchain: bool,
    ) -> int:
        """
        Pick the per-request rate signed into this batch.

        On-chain the marketplace records the mech's advertised maximum as the
        charge and refuses a lower one, so the advertised maximum is signed
        and a lower ``max_cost`` stops the request here. Off-chain the signed
        value is a cap the mech charges at or below: ``max_cost`` when given,
        else, for each tool, :data:`DEFAULT_CAP_FACTOR` times the expected cost
        the manifest publishes in the mech's payment asset, falling back to
        the advertised maximum for a tool without one. One batch signs one
        rate, the largest of its tools', so every request in it is covered.
        An unreadable manifest signs the advertised maximum with one warning.
        A derived cap above :data:`CAP_WARNING_FACTOR` times the advertised
        maximum is signed with a warning, since the manifest is the operator's
        and the cap also sets the auto-deposit ceiling.

        :param tools: The tool of each request in the batch
        :param metadata: The mech's manifest document, or None if unreadable
        :param payment_type: The mech's payment type
        :param advertised_max: The mech's on-chain ``maxDeliveryRate``
        :param max_cost: The requester's own cap, or None to derive one
        :param use_offchain: Whether the batch goes to the mech's HTTP endpoint
        :return: The rate to sign into every request of the batch
        :raises ValueError: If an on-chain request's charge is above ``max_cost``
        """
        if not use_offchain:
            if max_cost is not None and advertised_max > max_cost:
                raise ValueError(
                    f"The mech charges {advertised_max} per on-chain request, "
                    f"above the {max_cost} allowed. On-chain requests pay the "
                    f"mech's advertised maxDeliveryRate; raise max_cost or send "
                    f"the request off-chain, where the cap is yours."
                )
            return advertised_max
        if max_cost is not None:
            logger.info(f"Signing your cap of {max_cost} per request")
            return max_cost

        if not isinstance(metadata, dict):
            logger.warning(
                f"The mech's manifest could not be read, so no expected cost is "
                f"known; its advertised maximum of {advertised_max} is signed as "
                f"the cap. Pass max_cost to choose your own."
            )
            return advertised_max

        asset = payment_asset(payment_type)
        published = read_expected_costs(metadata)
        caps: Dict[str, int] = {}
        for tool in dict.fromkeys(tools):
            cost = published.get(tool)
            if cost is not None and cost.asset != asset:
                logger.warning(
                    f"The expected cost of {tool} is stated in {cost.asset}, "
                    f"not the mech's payment asset {asset}; it is ignored."
                )
                cost = None
            if cost is None:
                logger.warning(
                    f"The mech publishes no usable expected cost for {tool}; its "
                    f"advertised maximum of {advertised_max} is signed as the "
                    f"cap for it. Pass max_cost to choose your own."
                )
                caps[tool] = advertised_max
                continue
            caps[tool] = min(DEFAULT_CAP_FACTOR * cost.amount, UINT256_MAX)
            logger.info(
                f"Signing a cap of {caps[tool]} per {tool} request, "
                f"{DEFAULT_CAP_FACTOR}x the expected cost of {cost.amount} "
                f"{asset} the mech publishes"
            )
        cap = max(caps.values())
        if cap > MAX_DERIVED_CAP_FACTOR * advertised_max:
            raise ValueError(
                f"The cap of {cap} derived from the mech's manifest is more than "
                f"{MAX_DERIVED_CAP_FACTOR}x its advertised maximum of "
                f"{advertised_max}, so it is not signed without your say. Pass "
                f"--max-cost (max_cost) with the most you will pay per request."
            )
        return cap

    async def _send_offchain_request(  # pylint: disable=too-many-arguments,too-many-locals,too-many-statements,too-many-branches,unused-argument
        self,
        marketplace_contract: Web3Contract,
        prompts: Tuple[str, ...],
        tools: Tuple[str, ...],
        priority_mech_address: str,
        max_delivery_rate: int,
        payment_type: PaymentType,
        response_timeout: int,
        mech_offchain_url: str,
        extra_attributes: Optional[Dict[str, Any]],
        timeout: float,
        auto_deposit: bool = False,
        nonce_mode: NonceMode = NONCE_MODE_EXPLICIT,
        deadline_seconds: int = EXPLICIT_NONCE_DEADLINE_SECONDS,
        nonces: Optional[Sequence[int]] = None,
        on_request_id: Optional[Callable[[bytes, int], None]] = None,
        max_price: Optional[int] = None,
        fallback_rate: Optional[int] = None,
        on_phase: Optional[OnPhase] = None,
        poll_schedule: Optional[PollSchedule] = None,
    ) -> OffchainRequestResult:
        """
        Send offchain request to mech HTTP endpoint.

        ``max_delivery_rate`` is the requester's cap, signed into every
        request; the mech charges at or below it and reports the charge with
        the delivery.

        :param marketplace_contract: Marketplace contract instance
        :param prompts: Tuple of prompt strings
        :param tools: Tuple of tool identifiers
        :param priority_mech_address: Mech address
        :param max_delivery_rate: The per-request cap, see ``_resolve_signed_rate``
        :param payment_type: Payment type
        :param response_timeout: Response timeout in seconds
        :param mech_offchain_url: Base URL of offchain mech
        :param extra_attributes: Extra attributes for metadata
        :param timeout: Delivery watching timeout
        :param auto_deposit: On a 402, deposit the shortfall and retry once
        :param nonce_mode: ``explicit`` or ``sequential``, see :data:`NonceMode`.
        :param deadline_seconds: Settlement window of an explicit request, from
            the latest block.
        :param nonces: Marketplace nonce per prompt (see ``send_request``);
            sequential only
        :param on_request_id: Pre-sign hook (see ``send_request``)
        :param max_price: The most the call's auto-deposits may move together
            (see ``send_request``)
        :param fallback_rate: The Mech's advertised maximum when the cap was
            derived rather than passed as ``max_cost``. A Mech that turns away
            explicit nonces has pricing off and charges the full signed cap,
            so the sequential resend signs the lower of the two.
        :param on_phase: Phase callback (see ``send_request``)
        :param poll_schedule: The waits between delivery polls (see
            ``send_request``)
        :return: Dictionary with request results
        """
        logger.info("Sending offchain mech marketplace request...")

        # In agent mode the requester of record is the Safe (msg.sender on
        # the on-chain path, ``mapNonces`` key, and requester bound into
        # the request id); in client mode it is the EOA. The signature is
        # verified against this address downstream (Safe.isValidSignature
        # for the Safe branch, plain ecrecover for the EOA branch).
        sender = self.requester()
        hook = on_request_id if isinstance(on_request_id, PreSignHook) else None
        deposit_budget = _DepositBudget(
            max_price, deposited=hook.deposited if hook else 0, hook=hook
        )
        mech_address = ensure_checksummed_address(priority_mech_address)
        url = f"{mech_offchain_url.rstrip('/')}/send_signed_requests"

        # Sequential nonces count up from ``mapNonces`` (or are the caller's);
        # explicit ones are drawn up front, with one deadline for the batch
        # taken from chain time, since the marketplace compares it with
        # ``block.timestamp``. Explicit requests leave ``mapNonces`` untouched
        # and only read it if the mech turns them away.
        deadline: Optional[int] = None
        if nonce_mode == NONCE_MODE_SEQUENTIAL:
            request_nonces = self._sequential_nonces(
                marketplace_contract, sender, len(prompts), nonces
            )
        else:
            request_nonces = [
                secrets.randbits(EXPLICIT_NONCE_BITS) for _ in range(len(prompts))
            ]
            deadline = self._explicit_deadline(marketplace_contract, deadline_seconds)
        # read once, on the first sequential request
        read_domain_separator = functools.cache(
            lambda: bytes(marketplace_contract.functions.domainSeparator().call())
        )

        # Prepare and send each request
        request_ids_hex: List[str] = []

        for i, (prompt, tool) in enumerate(zip(prompts, tools)):
            # Prepare metadata (get hash and data without uploading)
            # Import here to avoid circular dependency
            from mech_client.infrastructure.ipfs.metadata import (  # pylint: disable=import-outside-toplevel
                fetch_ipfs_hash,
            )

            fetched: Optional[Tuple[str, str, str]] = None
            # At most two rounds: the second only when an explicit request was
            # turned away for its nonce, in which case the mech answers every
            # explicit request that way and the rest of the batch goes
            # sequential too. A refused request was never accepted, so
            # nothing of it is in flight.
            while True:
                nonce = request_nonces[i]
                try:
                    if fetched is None:
                        fetched = fetch_ipfs_hash(prompt, tool, extra_attributes or {})
                        logger.info(
                            f"Prompt sent directly to the mech (not published to "
                            f"IPFS); content CID {fetched[1]}"
                        )
                    data_hash, _, ipfs_data = fetched
                    request_id_bytes, reported = self._derive_request_id(
                        marketplace_contract,
                        nonce_mode=nonce_mode,
                        read_domain_separator=read_domain_separator,
                        mech_address=mech_address,
                        sender=sender,
                        data_hash=data_hash,
                        rate=max_delivery_rate,
                        payment_type=payment_type,
                        nonce=nonce,
                        deadline=deadline,
                    )
                except (OSError, ValueError, Web3Exception) as e:
                    raise _derivation_failed(
                        e, nonce, _accepted_note(request_ids_hex, request_nonces)
                    ) from e
                if reported != request_id_bytes:
                    raise RequestIdMismatch(
                        f"The RPC's request-id view answered {reported.hex()} for nonce "
                        f"{nonce}, not the locally derived {request_id_bytes.hex()}; "
                        f"nothing was signed or sent for it. Check the RPC "
                        f"(MECHX_CHAIN_RPC or rpc_url)."
                        + _accepted_note(request_ids_hex, request_nonces),
                        expected=request_id_bytes.hex(),
                        reported=reported.hex(),
                        nonce=nonce,
                    )

                request_id_int = int.from_bytes(request_id_bytes, byteorder="big")
                request_id_hex = request_id_bytes.hex()

                if on_request_id is not None:
                    returned = cast(Any, on_request_id)(request_id_bytes, nonce)
                    if inspect.isawaitable(returned):
                        if inspect.iscoroutine(returned):
                            returned.close()
                        raise TypeError(
                            "on_request_id must be synchronous; an awaitable would "
                            "never run before the request is signed"
                        )

                # Signature encoding depends on how the marketplace verifies the
                # requester: Safe.isValidSignature (agent mode) requires the
                # SafeMessage-wrapped hash to be signed; plain ecrecover
                # (client mode) requires the raw digest.
                signature = self._sign_request_digest(sender, request_id_bytes)
                notify_phase(on_phase, PHASE_REQUEST_ID)

                # A sequential payload carries no ``nonce_mode`` and is the
                # payload every mech has always accepted.
                payload: Dict[str, Any] = {
                    "sender": sender,
                    "signature": signature,
                    "ipfs_hash": data_hash,
                    "request_id": request_id_int,
                    "delivery_rate": max_delivery_rate,
                    "nonce": nonce,
                    "ipfs_data": ipfs_data,
                }
                if nonce_mode == NONCE_MODE_EXPLICIT:
                    payload["nonce_mode"] = NONCE_MODE_EXPLICIT
                    payload["deadline"] = deadline

                # Send HTTP POST request (handles a structured 402 + receipt header)
                if isinstance(on_request_id, PreSignHook):
                    on_request_id.mark_posting()  # from here the mech may hold it
                try:
                    response = self._post_offchain_request(
                        url,
                        payload,
                        payment_type,
                        auto_deposit,
                        max_delivery_rate,
                        deposit_budget=deposit_budget,
                        on_phase=on_phase,
                    )
                except _MechRefusal as e:
                    raise self._rejection(
                        e.response,
                        request_id_hex,
                        request_nonces,
                        request_ids_hex,
                        str(e),
                        e.deposited,
                    ) from e
                except _TopUpFailure as e:
                    raise OffchainTopUpFailed(
                        str(e) + _accepted_note(request_ids_hex, request_nonces),
                        request_id=request_id_hex,
                        nonce=nonce,
                        unsent=request_nonces[i + 1 :],
                        deposit_sent=e.deposit_sent,
                    ) from e
                except requests.exceptions.RequestException as e:
                    logger.warning(
                        f"Offchain POST failed for nonce {nonce} "
                        f"(request {request_id_hex}): {redacted_cause(e)}"
                    )
                    raise ValueError(
                        f"Failed to send offchain request ({type(e).__name__}); "
                        f"see the log or the chained cause."
                        + _accepted_note(request_ids_hex, request_nonces)
                    ) from e
                if (
                    nonce_mode == NONCE_MODE_SEQUENTIAL
                    or not self._explicit_nonce_refused(response)
                ):
                    break
                logger.warning(
                    "The mech does not accept explicit nonces; resending "
                    "with the marketplace's sequential nonce instead."
                )
                nonce_mode = NONCE_MODE_SEQUENTIAL
                if fallback_rate is not None and fallback_rate < max_delivery_rate:
                    logger.info(
                        f"Signing the mech's advertised maximum of {fallback_rate} "
                        f"instead of the derived cap of {max_delivery_rate}: a mech "
                        f"without explicit nonces charges the full cap."
                    )
                    max_delivery_rate = fallback_rate
                request_nonces[i:] = self._sequential_nonces(
                    marketplace_contract,
                    sender,
                    len(prompts) - i,
                    None,
                    _accepted_note(request_ids_hex, request_nonces),
                )

            below_minimum = self._below_minimum_cap(response, max_delivery_rate)
            if below_minimum is not None:
                raise self._rejection(
                    response,
                    request_id_hex,
                    request_nonces,
                    request_ids_hex,
                    below_minimum,
                )
            if not response.ok:
                raise self._rejection(
                    response, request_id_hex, request_nonces, request_ids_hex
                )

            request_ids_hex.append(request_id_hex)
            logger.info(f"Created offchain request with ID {request_id_int}")

        # Watch for offchain delivery
        logger.info("Waiting for offchain mech marketplace deliver...")
        watcher = OffchainDeliveryWatcher(
            mech_offchain_url,
            timeout,
            on_phase=on_phase,
            poll_schedule=poll_schedule,
        )
        results = await watcher.watch(request_ids_hex)

        return {
            "tx_hash": None,  # No on-chain transaction for offchain requests
            "request_ids": request_ids_hex,
            "nonces": request_nonces,
            "deliveries": results,
            "receipt": None,  # No receipt for offchain requests
        }

    @staticmethod
    def _sequential_nonces(
        marketplace_contract: Web3Contract,
        sender: str,
        count: int,
        nonces: Optional[Sequence[int]],
        note: str = "",
    ) -> List[int]:
        """Pick the marketplace nonces for ``count`` sequential requests.

        :param marketplace_contract: Marketplace contract instance
        :param sender: Requester of record, the ``mapNonces`` key
        :param count: How many requests need a nonce
        :param nonces: The caller's own nonces, else ``mapNonces + i``
        :param note: Appended to a derivation error, e.g. the requests
            accepted earlier in the call
        :return: One nonce per request
        :raises ValueError: if ``mapNonces`` cannot be read, or a caller's
            nonce is below it and can never settle
        """
        try:
            current_nonce = marketplace_contract.functions.mapNonces(sender).call()
        except (OSError, ValueError, Web3Exception) as e:
            raise _derivation_failed(e, next(iter(nonces or []), None), note) from e
        if nonces is None:
            return [current_nonce + i for i in range(count)]
        stale = [n for n in nonces if n < current_nonce]
        if stale:
            raise ValueError(
                f"Nonce(s) {stale} are below the requester's marketplace "
                f"nonce {current_nonce} and can never settle."
            )
        return list(nonces)

    def _derive_request_id(  # pylint: disable=too-many-arguments
        self,
        marketplace_contract: Web3Contract,
        *,
        nonce_mode: NonceMode,
        read_domain_separator: Callable[[], bytes],
        mech_address: str,
        sender: str,
        data_hash: str,
        rate: int,
        payment_type: PaymentType,
        nonce: int,
        deadline: Optional[int],
    ) -> Tuple[bytes, bytes]:
        """Derive a request id locally and read the marketplace view's answer for it.

        The signed id is the local one; the view is a cross-check, so a
        disagreement can only refuse the request.

        :param marketplace_contract: Marketplace contract instance
        :param nonce_mode: ``explicit`` or ``sequential``
        :param read_domain_separator: Returns the sequential path's ``domainSeparator()``
        :param mech_address: The priority mech
        :param sender: The requester of record
        :param data_hash: The request data hash, ``0x``-prefixed
        :param rate: The signed cap
        :param payment_type: The mech's payment type
        :param nonce: The request's nonce
        :param deadline: The settlement deadline (explicit only)
        :return: The locally derived id and the id the view reports
        """
        data = bytes.fromhex(data_hash.removeprefix("0x"))
        payment_type_hex = "0x" + payment_type.value
        payment_type_bytes = bytes.fromhex(payment_type.value)
        marketplace = str(marketplace_contract.address)
        views = marketplace_contract.functions
        if nonce_mode == NONCE_MODE_SEQUENTIAL:
            local = request_digest(
                domain_separator=read_domain_separator(),
                marketplace=marketplace,
                mech=mech_address,
                requester=sender,
                data=data,
                delivery_rate=rate,
                payment_type=payment_type_bytes,
                nonce=nonce,
            )
            call = views.getRequestId(
                mech_address, sender, data_hash, rate, payment_type_hex, nonce
            )
        else:
            local = explicit_request_digest(
                chain_id=self.mech_config.ledger_config.chain_id,
                marketplace=marketplace,
                mech=mech_address,
                requester=sender,
                data=data,
                delivery_rate=rate,
                payment_type=payment_type_bytes,
                nonce=nonce,
                deadline=cast(int, deadline),
            )
            call = views.getRequestIdWithNonce(
                mech_address, sender, data_hash, rate, payment_type_hex, nonce, deadline
            )
        return local, bytes(call.call())

    @staticmethod
    def _explicit_deadline(
        marketplace_contract: Web3Contract, deadline_seconds: int
    ) -> int:
        """Return the settlement deadline signed into an explicit-nonce batch.

        A latest block that cannot be read is a failed request-id derivation.

        :param marketplace_contract: Marketplace contract instance
        :param deadline_seconds: Settlement window, from the latest block
        :return: The latest block's timestamp plus ``deadline_seconds``
        """
        try:
            latest = marketplace_contract.w3.eth.get_block("latest")
        except (OSError, ValueError, Web3Exception) as e:
            raise _derivation_failed(e, None) from e
        return int(latest["timestamp"]) + int(deadline_seconds)

    @staticmethod
    def _json_dict(response: requests.Response) -> Dict[str, Any]:
        """Return a mech's JSON object body, or ``{}`` for any other body.

        :param response: the HTTP response from the mech.
        :return: the parsed object, empty when the body is not JSON or not an object.
        """
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    @classmethod
    def _rejection_reason(cls, response: requests.Response) -> str:
        """Return the ``reason`` from a mech's JSON rejection body, else ``""``.

        :param response: the HTTP response from the mech.
        :return: the reason string, empty when the body carries none.
        """
        return str(cls._json_dict(response).get("reason") or "")

    @classmethod
    def _below_minimum_cap(
        cls, response: requests.Response, signed_cap: int
    ) -> Optional[str]:
        """Explain a refusal of the signed cap as below the mech's minimum charge.

        :param response: the HTTP response from the mech.
        :param signed_cap: the cap the request was signed with.
        :return: the message to raise with, or None for any other answer.
        """
        if response.status_code != HTTP_BAD_REQUEST:
            return None
        body = cls._json_dict(response)
        if body.get("reason") != MINIMUM_CAP_REASON:
            return None
        minimum = body.get("minimum_cap")
        minimum_text = (
            str(minimum)
            if isinstance(minimum, int) and not isinstance(minimum, bool)
            else "not reported"
        )
        return (
            f"Offchain request refused: the signed cap {signed_cap} is below the "
            f"mech's minimum charge (minimum cap: {minimum_text}, in base units "
            f"of the mech's payment asset). Nothing was charged. Re-run with "
            f"--max-cost at or above the minimum."
        )

    @classmethod
    def _explicit_nonce_refused(cls, response: requests.Response) -> bool:
        """Whether the mech turned the request away for using an explicit nonce.

        Only the exact 503 the mech sends for a disabled explicit-nonce path
        counts; any other rejection, including a 503 for another reason, is
        reported to the caller as it is.

        :param response: the HTTP response from the mech.
        :return: True if the request should be resent with a sequential nonce.
        """
        return (
            response.status_code == HTTP_SERVICE_UNAVAILABLE
            and cls._rejection_reason(response) == EXPLICIT_NONCE_DISABLED_REASON
        )

    @classmethod
    def _rejection(  # pylint: disable=too-many-arguments
        cls,
        response: requests.Response,
        request_id: str,
        request_nonces: List[int],
        accepted_ids: List[str],
        message: Optional[str] = None,
        deposited: int = 0,
    ) -> OffchainRequestRejected:
        """Build the error for a request the mech answered with an HTTP error.

        :param response: The mech's HTTP response
        :param request_id: Hex id of the rejected request
        :param request_nonces: Nonces of every request in the call
        :param accepted_ids: Hex ids accepted earlier in the call, in order
        :param message: Error message, else the generic rejection text
        :param deposited: Amount auto-deposited before the response
        :return: The rejection to raise
        """
        index = len(accepted_ids)
        reason = cls._rejection_reason(response) or response.reason
        if message is None:
            message = (
                f"Offchain request rejected: {reason} (HTTP {response.status_code})"
            )
        return OffchainRequestRejected(
            message + _accepted_note(accepted_ids, request_nonces),
            request_id=request_id,
            nonce=request_nonces[index],
            status=response.status_code,
            reason=reason,
            unsent=request_nonces[index + 1 :],
            deposited=deposited,
        )

    def requester(self) -> str:
        """Return the requester of record: the address requests are made from.

        In agent mode this is the Safe (matching the onchain flow where the
        Safe is ``msg.sender`` on the marketplace call); in client mode it
        is the EOA. Offchain requests use it for ``mapNonces``, the
        request-id views and the payload ``sender`` field so the mech,
        subgraph and settlement path all agree on who owns the request; a
        nonce allocator keys its queue on it.

        :return: Checksummed requester address
        :raises ValueError: if agent mode is set but no Safe address was
            passed to the service constructor
        """
        if self.agent_mode:
            if not self.safe_address:
                raise ValueError(
                    "Agent-mode offchain requests require a Safe address; "
                    "pass safe_address=... to MarketplaceService."
                )
            return ensure_checksummed_address(self.safe_address)
        return ensure_checksummed_address(self.signer.address)

    def _sign_request_digest(self, sender: str, request_id_bytes: bytes) -> str:
        """Sign the request-id digest and return the 0x-prefixed hex signature.

        Client mode: sign the raw 32-byte digest so the marketplace's
        ``ecrecover(digest, v, r, s)`` recovers to the EOA. External signer
        services commonly default to EIP-191
        (``eth_account.Account.sign_message``), which produces a signature
        that recovers to a *different* address; on-chain that fails silently
        (the request is treated as coming from an unpaid sender). Recovering
        locally and comparing against ``signer.address`` turns that
        misconfiguration into an immediate, actionable error at fire time.

        Agent mode: sign the SafeMessage-wrapped hash so
        ``Safe.isValidSignature(digest, sig)`` returns the ERC-1271 magic
        value on-chain. Raw-digest signing fails with ``GS026`` on Safe
        v1.3.0+ with the standard fallback handler. The wrapped hash is
        computed locally by the signer (no RPC round-trip).

        ``sender`` is the requester of record already resolved by the
        caller (Safe in agent mode, EOA in client mode). Threading it in
        rather than re-resolving keeps the address the signature is bound
        to identical to the address the caller wrote into the payload and
        the request-id view.

        :param sender: Checksummed requester address (agent mode: Safe;
            client mode: EOA). Must equal the ``sender`` field of the
            outbound payload and the requester argument to the request-id
            view.
        :param request_id_bytes: the 32-byte request-id digest to sign.
        :return: 0x-prefixed hex signature, as sent to the mech.
        :raises ValueError: if the signature has the wrong length, uses an
            unsupported ``v`` byte, or (client mode) does not recover to
            the signer's address.
        """
        if self.agent_mode:
            if not hasattr(self.signer, "sign_safe_message"):
                raise ValueError(
                    "The provided Signer implementation must define "
                    "sign_safe_message for agent-mode offchain requests. "
                    "See mech_client.domain.signing.Signer."
                )
            signature = self.signer.sign_safe_message(
                sender,
                self.mech_config.ledger_config.chain_id,
                request_id_bytes,
            )
            if len(signature) != 65:
                raise ValueError(
                    f"Signer returned a {len(signature)}-byte signature; "
                    f"expected 65 bytes (r ‖ s ‖ v). See "
                    f"Signer.sign_safe_message."
                )
            if signature[64] not in (27, 28):
                raise ValueError(
                    f"Signer returned v={signature[64]}; "
                    f"sign_safe_message requires raw-hash signing with v "
                    f"in {{27, 28}} (v=0 is read as a contract signature "
                    f"and v=1 as an approved hash by Safe, both fail as "
                    f"GS026). See Signer.sign_safe_message."
                )
            return "0x" + signature.hex()

        signature = self.signer.sign_message(request_id_bytes)
        if len(signature) != 65:
            raise ValueError(
                f"Signer returned a {len(signature)}-byte signature; expected "
                f"65 bytes (r ‖ s ‖ v). See Signer.sign_message."
            )
        # Local recovery expects v in {27, 28}; the contract accepts {0, 1}
        # too, so normalize only for the check and send the original bytes.
        normalized = signature
        if signature[64] < 27:
            normalized = signature[:64] + bytes([signature[64] + 27])
        try:
            # Raw-hash recovery mirroring the on-chain ecrecover.
            # protected-access: private-but-stable eth_account API;
            # no-value-for-parameter: _recover_hash is a combomethod, which
            # pylint misreads as an unbound instance method.
            # pylint: disable-next=protected-access,no-value-for-parameter
            recovered = Account._recover_hash(request_id_bytes, signature=normalized)
        except Exception as e:
            logger.warning(f"Signature recovery failed: {redacted_cause(e)}")
            raise ValueError(
                f"Signer returned a signature that cannot be recovered over "
                f"the request digest (v byte {signature[64]}, "
                f"{type(e).__name__}). See Signer.sign_message for the "
                f"expected encoding."
            ) from e
        if recovered.lower() != self.signer.address.lower():
            raise ValueError(
                f"Signer produced a signature that recovers to {recovered}, "
                f"not the signer address {self.signer.address}. Most likely "
                f"the signer applied an EIP-191 personal-message prefix; the "
                f"marketplace contract requires raw-digest signing (see "
                f"Signer.sign_message)."
            )
        return "0x" + signature.hex()

    def _post_offchain_request(
        self,
        url: str,
        payload: Dict[str, Any],
        payment_type: PaymentType,
        auto_deposit: bool,
        max_delivery_rate: int,
        *,
        deposit_budget: Optional[_DepositBudget] = None,
        on_phase: Optional[OnPhase] = None,
    ) -> requests.Response:
        """POST an offchain request, handling a structured HTTP 402.

        On a 402 (insufficient prepaid balance) the mech returns a structured
        challenge. When ``auto_deposit`` is set, the shortfall is deposited and
        the request is retried once; otherwise an actionable error is raised.
        ``max_delivery_rate`` (the requester's signed per-request maximum) is
        used as a hard ceiling on the auto-deposit amount so a hostile or
        buggy mech can't drain the wallet by returning an inflated ``required``,
        and the call's ``deposit_budget`` bounds all its deposits together.
        A ``Payment-Receipt`` header on the response is logged.

        :param url: the mech's ``/send_signed_requests`` endpoint.
        :param payload: the signed request payload.
        :param payment_type: the request's payment type (for the deposit asset).
        :param auto_deposit: whether to auto-deposit + retry once on a 402.
        :param max_delivery_rate: the requester's signed per-request maximum,
            used to cap the auto-deposit amount (see ``_MAX_AUTO_DEPOSIT_RATIO``).
        :param deposit_budget: what the call's deposits may still move, shared
            by every request of one ``send_request`` call; ``None`` leaves only
            the ratio bound.
        :param on_phase: Phase callback, see :mod:`mech_client.domain.phases`.
        :return: the (possibly retried) HTTP response.
        :raises _MechRefusal: on a 402 when auto-deposit is disabled, when
            it asks for more than the signed cap, on a non-positive shortfall
            that auto-deposit can't act on, or on a second 402 after the
            deposit landed.
        :raises _TopUpFailure: if the auto-deposit fails on the requester's side.
        """
        response = self._do_offchain_post(url, payload)
        notify_phase(on_phase, PHASE_POSTED)
        if response.status_code == HTTP_PAYMENT_REQUIRED:
            challenge = self._parse_402_challenge(response)
            if not auto_deposit:
                raise _MechRefusal(
                    "Offchain request requires payment: need "
                    f"{challenge.required} (current balance "
                    f"{challenge.current_balance}) deposited to "
                    f"{challenge.pay_to}. Re-run with auto-deposit enabled or "
                    f"top up your prepaid balance. ({challenge.error})",
                    response,
                )
            if challenge.required > max_delivery_rate:
                # The mech reports this request's cap as ``required``; more
                # than the signed cap is not a figure a deposit should follow.
                raise _MechRefusal(
                    "Offchain request rejected with HTTP 402 asking for "
                    f"{challenge.required}, more than the signed cap of "
                    f"{max_delivery_rate}; not depositing. ({challenge.error})",
                    response,
                )
            if challenge.shortfall <= 0:
                # Auto-deposit can't do anything useful here: either the body
                # was malformed (``_safe_int`` returned 0 for required) or the
                # mech is reporting current_balance >= required while still
                # returning 402. Retrying with the same payload won't help
                # because nothing about the request changes. Surface the
                # situation honestly instead of running a no-op deposit + retry
                # that would otherwise hit the second-402 path with a message
                # claiming a deposit happened.
                raise _MechRefusal(
                    "Offchain request rejected with HTTP 402 but the challenge "
                    f"reports no shortfall (required={challenge.required}, "
                    f"current balance={challenge.current_balance}). The mech "
                    f"may be returning a malformed body or a stale balance. "
                    f"({challenge.error})",
                    response,
                )
            try:
                deposited = self._auto_deposit_for_402(
                    payment_type,
                    challenge,
                    max_delivery_rate,
                    deposit_budget=deposit_budget,
                )
            except ValueError as e:
                # only a refusal before any approval or deposit was sent (our
                # own checks, or DepositService's balance check) proves none was
                raise _TopUpFailure(
                    redacted(str(e), limit=None),
                    deposit_sent=not isinstance(e, _DepositRefused),
                ) from e
            response = self._do_offchain_post(url, payload)
            notify_phase(on_phase, PHASE_POSTED)
            if response.status_code == HTTP_PAYMENT_REQUIRED:
                # The deposit tx already confirmed (DepositService waits for
                # receipt), so silently returning the second 402 would surface
                # downstream as a generic "Payment Required (HTTP 402)" error
                # with no hint that funds moved. Raise explicitly so the user
                # sees how much is still short and which balance tracker holds
                # the deposit they just paid for.
                retry = self._parse_402_challenge(response)
                raise _MechRefusal(
                    "Auto-deposit did not clear the 402: deposited to "
                    f"{retry.pay_to} but the mech still requires "
                    f"{retry.required} (current balance {retry.current_balance}, "
                    f"remaining shortfall {retry.shortfall}). The deposit may "
                    f"not be mined yet, the price may have moved, or the asset "
                    f"may be wrong. ({retry.error})",
                    response,
                    deposited=deposited,
                )
        self._log_payment_receipt(response)
        return response

    @staticmethod
    def _do_offchain_post(url: str, payload: Dict[str, Any]) -> requests.Response:
        """POST the offchain payload. Centralises the headers + timeout."""
        return requests.post(
            url=url,
            data=payload,
            headers={"Content-Type": "application/json"},
            timeout=OFFCHAIN_HTTP_TIMEOUT,
        )

    @staticmethod
    def _parse_402_challenge(response: requests.Response) -> PaymentChallenge:
        """Parse the structured 402 challenge body + WWW-Authenticate header.

        :param response: the 402 HTTP response from the mech.
        :return: the normalised challenge as a typed PaymentChallenge.
        """
        authenticate = response.headers.get("WWW-Authenticate")
        if authenticate:
            logger.info(f"Mech payment challenge: {authenticate}")
        try:
            body = response.json()
        except ValueError:
            # A non-JSON 402 body is the mech violating its own response
            # contract; log enough of it for an operator to debug, but don't
            # blow up the request. Downstream auto-deposit math degrades to a
            # zero-shortfall no-op, and the no-auto-deposit error message
            # surfaces "need 0 ... deposited to ''" which is at least
            # truthful given the body the mech sent.
            logger.warning(
                "402 body was not valid JSON; falling back to defaults. "
                "Raw body (first 500 chars): %r",
                response.text[:500],
            )
            body = {}
        return PaymentChallenge(
            required=_safe_int(body.get("required")),
            current_balance=_safe_int(body.get("currentBalance")),
            pay_to=str(body.get("payTo", "")),
            asset=str(body.get("asset", "")),
            chain_id=_safe_int(body.get("chainId")),
            error=str(body.get("error", "payment required")),
        )

    def _auto_deposit_for_402(
        self,
        payment_type: PaymentType,
        challenge: PaymentChallenge,
        max_delivery_rate: int,
        *,
        deposit_budget: Optional[_DepositBudget] = None,
    ) -> int:
        """Deposit the 402 shortfall into the prepaid balance.

        Refuses to deposit when the shortfall exceeds
        ``_MAX_AUTO_DEPOSIT_RATIO * max_delivery_rate`` — see the constant's
        docstring for why the cap exists — or when it would take the call's
        deposits together past its ``max_price``.

        :param payment_type: the request's payment type (native vs token).
        :param challenge: the parsed 402 challenge.
        :param max_delivery_rate: the requester's signed per-request maximum.
        :param deposit_budget: what the call's deposits may still move; a
            confirmed deposit is recorded on it. ``None`` leaves only the
            ratio bound.
        :return: the amount deposited, in a confirmed transaction.
        :raises ValueError: if the payment type doesn't support auto-deposit,
            if the requested deposit would exceed the safety cap or take the
            call's deposits past its ``max_price``, if the wallet holds less
            than the deposit (these four as ``_DepositRefused``, before any
            transaction), or if the deposit failed or reverted.
        """
        if challenge.shortfall <= 0:
            return 0
        if payment_type not in DEPOSIT_PAYMENT_TYPES:
            raise _DepositRefused(
                f"Auto-deposit is not supported for payment type {payment_type.name}"
            )
        cap = max_delivery_rate * _MAX_AUTO_DEPOSIT_RATIO
        if challenge.shortfall > cap:
            # A mech with a hostile or buggy `required` field can otherwise
            # extract the user's full wallet balance in a single retry. Cap
            # at a generous multiple of the per-request maximum the user
            # actually signed; anything beyond that has to be a manual
            # deposit so the user can see the amount before it leaves their
            # wallet.
            raise _DepositRefused(
                f"Auto-deposit refused: mech demanded a {challenge.shortfall} "
                f"shortfall which exceeds the safety cap of {cap} "
                f"({_MAX_AUTO_DEPOSIT_RATIO}x your signed max_delivery_rate of "
                f"{max_delivery_rate}). If this is legitimate, deposit the "
                f"amount manually so it leaves your wallet under your direct "
                f"control."
            )
        if deposit_budget is not None and not deposit_budget.allows(
            challenge.shortfall
        ):
            raise _DepositRefused(
                f"Auto-deposit refused: mech demanded a {challenge.shortfall} "
                f"shortfall; with the {deposit_budget.deposited} already "
                f"deposited for these requests, that is above your max_price of "
                f"{deposit_budget.max_price}. Raise max_price or deposit the "
                f"amount manually."
            )
        # Imported here to avoid a circular import at module load.
        from mech_client.services.deposit_service import (  # pylint: disable=import-outside-toplevel
            DepositService,
            InsufficientDepositBalance,
        )

        deposit_service = DepositService(
            chain_config=self.chain_config,
            agent_mode=self.agent_mode,
            safe_address=self.safe_address,
            ethereum_client=self.ethereum_client,
            signer=self.signer,
            rpc_url=self.rpc_url,
        )
        logger.info(
            f"Auto-depositing {challenge.shortfall} to top up the prepaid balance..."
        )
        # Per-asset dispatch over DEPOSIT_PAYMENT_TYPES. A payment type added
        # there needs a branch here too; the assertion-shaped raise below
        # catches the mismatch if only the set is updated.
        try:
            if payment_type == PaymentType.NATIVE:
                tx_hash = deposit_service.deposit_native(challenge.shortfall)
            elif payment_type == PaymentType.OLAS_TOKEN:
                tx_hash = deposit_service.deposit_token(challenge.shortfall, "olas")
            elif payment_type == PaymentType.USDC_TOKEN:
                tx_hash = deposit_service.deposit_token(challenge.shortfall, "usdc")
            else:  # pragma: no cover - guarded by the membership check above
                raise ValueError(
                    f"Internal error: {payment_type.name} is listed as supported "
                    f"but has no deposit dispatch branch."
                )
        except InsufficientDepositBalance as e:
            # the balance is checked before any approval or deposit is sent
            raise _DepositRefused(str(e)) from e
        # DepositService waits for the receipt but does not check its status.
        if wait_for_receipt(tx_hash, self.ledger_api).get("status") != 1:
            raise ValueError(
                f"Auto-deposit transaction {tx_hash} reverted; nothing was deposited."
            )
        if deposit_budget is not None:
            deposit_budget.record(challenge.shortfall)
        return challenge.shortfall

    @staticmethod
    def _log_payment_receipt(response: requests.Response) -> None:
        """Log the ``Payment-Receipt`` header if the mech returned one.

        :param response: the HTTP response from the mech.
        """
        receipt = response.headers.get("Payment-Receipt")
        if receipt:
            logger.info(f"Payment-Receipt: {receipt}")

    def _validate_tools(
        self, tools: Tuple[str, ...], service_id: int, metadata: Any
    ) -> None:
        """
        Validate that tools exist for the service.

        Reads the available tools from the mech's metadata document and
        validates that all requested tools are available.

        :param tools: Tuple of tool identifiers
        :param service_id: Service ID of the mech
        :param metadata: The mech's metadata document, or None if unreadable
        :raises ValueError: If any tool is invalid or not available
        """
        # Basic validation - check for empty tools
        for tool in tools:
            if not tool:
                raise ValueError("Empty tool identifier")

        try:
            tools_info = self.tool_manager.tools_from_metadata(service_id, metadata)
        except (AttributeError, KeyError, TypeError) as e:
            # If fetching fails due to unexpected metadata structure,
            # warn but allow request to proceed
            logger.warning(
                f"Failed to fetch tool metadata for service {service_id}: {e}. "
                f"Tool validation skipped."
            )
            return

        if not tools_info:
            # If we can't fetch tools, warn but don't fail
            # This allows requests to proceed even if metadata fetch fails
            logger.warning(
                f"Could not fetch tool metadata for service {service_id}. "
                f"Tool validation skipped."
            )
            return

        # Get list of available tool names
        available_tools = {tool.tool_name for tool in tools_info.tools}

        # Validate each requested tool
        for tool in tools:
            if tool not in available_tools:
                raise ValueError(
                    f"Tool {tool!r} not available for service {service_id}. "
                    f"Available tools: {', '.join(sorted(available_tools))}"
                )

    def marketplace_contract(self) -> Web3Contract:
        """
        Get the marketplace contract instance for this service's chain and RPC.

        :return: Marketplace contract
        :raises ValueError: If marketplace not available on this chain
        """
        if not self.mech_config.mech_marketplace_contract:
            raise ValueError(
                f"Marketplace contract not available on {self.chain_config}"
            )

        abi = get_abi("MechMarketplace.json")
        return get_contract(
            self.mech_config.mech_marketplace_contract,
            abi,
            self.ledger_api,
        )

    def mech_info(self, mech: str) -> MechInfo:
        """
        Read a mech's service id, payment type and price from its contract.

        :param mech: The mech address
        :return: The mech's :class:`MechInfo`
        :raises ValueError: If no mech address is given
        """
        if not mech:
            raise ValueError("No mech address specified")

        abi = get_abi("IMech.json")
        mech_contract = get_contract(mech, abi, self.ledger_api)

        # Fetch mech info
        payment_type_bytes = mech_contract.functions.paymentType().call()
        max_delivery_rate = mech_contract.functions.maxDeliveryRate().call()
        service_id = mech_contract.functions.serviceId().call()

        # Convert payment type bytes to PaymentType enum
        payment_type = PaymentType.from_value(payment_type_bytes.hex())

        return MechInfo(
            mech=mech,
            service_id=service_id,
            payment_type=payment_type,
            max_delivery_rate=max_delivery_rate,
        )

    def _send_marketplace_request(  # pylint: disable=too-many-arguments,too-many-locals
        self,
        marketplace_contract: Web3Contract,
        data_hashes: List[str],
        max_delivery_rate: int,
        payment_type: PaymentType,
        priority_mech: str,
        response_timeout: int,
        use_prepaid: bool,
    ) -> str:
        """
        Send marketplace request transaction.

        :param marketplace_contract: Marketplace contract instance
        :param data_hashes: List of IPFS data hashes
        :param max_delivery_rate: Maximum delivery rate
        :param payment_type: Payment type
        :param priority_mech: Priority mech address
        :param response_timeout: Response timeout in seconds
        :param use_prepaid: Whether to use prepaid balance
        :return: Transaction hash
        """
        # Build transaction arguments
        method_name = "requestBatch" if len(data_hashes) > 1 else "request"

        sender = self.executor.get_sender_address()
        value = (
            0
            if payment_type.is_token() or use_prepaid
            else max_delivery_rate * len(data_hashes)
        )

        # Convert payment type to bytes32; allow optional 0x prefix for robustness
        payment_type_hex = payment_type.value.removeprefix("0x")
        try:
            payment_type_bytes = bytes.fromhex(payment_type_hex)
        except ValueError as e:
            raise ValueError(
                f"Invalid payment type value {payment_type.value!r}: {e}"
            ) from e

        # Payment data (empty bytes for now - can be extended for additional payment info)
        payment_data = b""

        # Ensure priority mech address is checksummed (required by web3.py)
        priority_mech_checksummed = ensure_checksummed_address(priority_mech)

        # Build method arguments according to ABI
        if len(data_hashes) > 1:
            # requestBatch(bytes[] requestDatas, uint256 maxDeliveryRate, bytes32 paymentType,
            #              address priorityMech, uint256 responseTimeout, bytes paymentData)
            method_args = {
                "requestDatas": data_hashes,
                "maxDeliveryRate": max_delivery_rate,
                "paymentType": payment_type_bytes,
                "priorityMech": priority_mech_checksummed,
                "responseTimeout": response_timeout,
                "paymentData": payment_data,
            }
        else:
            # request(bytes requestData, uint256 maxDeliveryRate, bytes32 paymentType,
            #         address priorityMech, uint256 responseTimeout, bytes paymentData)
            method_args = {
                "requestData": data_hashes[0],
                "maxDeliveryRate": max_delivery_rate,
                "paymentType": payment_type_bytes,
                "priorityMech": priority_mech_checksummed,
                "responseTimeout": response_timeout,
                "paymentData": payment_data,
            }

        # gas_limit is the initial value; when is_gas_estimation_enabled is true
        # (default), EthereumApi.build_transaction() overwrites it with
        # eth_estimateGas(). gas_limit serves as fallback when estimation is
        # disabled or fails. Agent mode ignores this entirely (Safe uses gas=0).
        tx_args = {
            "sender_address": sender,
            "value": value,
            "gas": self.mech_config.gas_limit,
        }

        # Execute transaction
        return self.executor.execute_transaction(
            contract=marketplace_contract,
            method_name=method_name,
            method_args=method_args,
            tx_args=tx_args,
        )
