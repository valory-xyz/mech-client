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

"""send_request with reads the caller already made, and with a poll schedule."""

import socket
from typing import Any, Dict, Iterator, List, Optional, Tuple
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from mech_client.domain.delivery import FAST_POLL_SCHEDULE
from mech_client.domain.identification import (
    VALORY_TERMS_NOTICE,
    identification_name,
)
from mech_client.domain.tools.manager import IDENTIFICATION_NOTE, ToolManager
from mech_client.domain.tools.models import MetadataRead
from mech_client.infrastructure.config import PaymentType
from mech_client.infrastructure.config.chain_config import LedgerConfig
from mech_client.services.marketplace_service import MarketplaceService, MechInfo
from tests.unit.services.test_marketplace_service import (
    _honest,
    _mock_http_response,
    _real_signing_signer,
)

SERVICE = "mech_client.services.marketplace_service"
MANAGER = "mech_client.domain.tools.manager"
# a max_price far above any rate here: passing mech_info needs a cap
LOOSE_CAP = 10**30
MECH = "0x" + "9" * 40
OFFCHAIN_URL = "https://mech.example"
INFO = MechInfo(MECH, 7, PaymentType.NATIVE, 10**15)
READ = MetadataRead.ok({"url": OFFCHAIN_URL}, 7, "https://gateway/ipfs/f017012200")


def _mech_config() -> MagicMock:
    """A mech config naming the priority mech, with a real LedgerConfig."""
    config = MagicMock()
    config.ledger_config = LedgerConfig(
        address="https://rpc.example.com",
        chain_id=100,
        poa_chain=False,
        default_gas_price_strategy="eip1559",
        is_gas_estimation_enabled=True,
    )
    config.priority_mech_address = MECH
    config.gas_limit = 500000
    config.transaction_url = "https://explorer.example/tx/{transaction_digest}"
    return config


@pytest.fixture(name="service")
def _service() -> Iterator[MarketplaceService]:
    """A client-mode service with no RPC, no signer and no metadata reads of its own."""
    with (
        patch(
            "mech_client.services.base_service.get_mech_config",
            return_value=_mech_config(),
        ),
        patch("mech_client.services.base_service.EthereumApi"),
        patch("mech_client.services.base_service.ExecutorFactory"),
        patch(f"{SERVICE}.EthereumCrypto"),
        patch(f"{SERVICE}.ToolManager"),
        patch(f"{SERVICE}.IPFSClient"),
    ):
        service = MarketplaceService(
            chain_config="gnosis", agent_mode=False, crypto=MagicMock()
        )
    service.tool_manager = MagicMock()
    service.tool_manager.read_tools_metadata.return_value = READ
    service.tool_manager.terms_report.return_value = {"valory_operated": False}
    service.tool_manager.tools_from_metadata.return_value = None
    service.tool_manager.offchain_url_from_metadata = (
        ToolManager.offchain_url_from_metadata
    )
    yield service


def _mech_contract() -> MagicMock:
    """A mech contract whose three views answer like the chain, counting each call."""
    contract = MagicMock()
    views = contract.functions
    views.paymentType.return_value.call.return_value = bytes.fromhex(
        PaymentType.NATIVE.value
    )
    views.maxDeliveryRate.return_value.call.return_value = 10**15
    views.serviceId.return_value.call.return_value = 7
    return contract


async def _send_offchain(
    service: MarketplaceService, mech_contract: MagicMock, **kwargs: Any
) -> AsyncMock:
    """Send one off-chain prompt through the real mech_info; return the send stub."""
    if "mech_info" in kwargs and "max_cost" not in kwargs:
        kwargs.setdefault("max_price", LOOSE_CAP)
    with (
        patch.object(service, "marketplace_contract"),
        patch(f"{SERVICE}.get_contract", return_value=mech_contract),
        patch.object(
            service, "_send_offchain_request", new_callable=AsyncMock
        ) as send,
    ):
        await service.send_request(
            prompts=("a",), tools=("t",), use_offchain=True, **kwargs
        )
    return send


def _view_calls(contract: MagicMock) -> Dict[str, int]:
    """Count the eth_calls made on each of the mech's views."""
    views = contract.functions
    return {
        name: getattr(views, name).return_value.call.call_count
        for name in ("paymentType", "maxDeliveryRate", "serviceId")
    }


class TestPriorReads:
    """Reads passed in are used instead of read again; left out, they are read."""

    @pytest.mark.asyncio
    async def test_without_prior_reads_everything_is_read(
        self, service: MarketplaceService
    ) -> None:
        """The default reads the mech's three views and its metadata, as before."""
        contract = _mech_contract()

        send = await _send_offchain(service, contract)

        assert _view_calls(contract) == {
            "paymentType": 1,
            "maxDeliveryRate": 1,
            "serviceId": 1,
        }
        service.tool_manager.read_tools_metadata.assert_called_once_with(7)
        assert send.call_args.kwargs["mech_offchain_url"] == OFFCHAIN_URL
        assert send.call_args.kwargs["poll_schedule"] is None

    @pytest.mark.asyncio
    async def test_prior_reads_skip_every_read(
        self, service: MarketplaceService
    ) -> None:
        """With both passed in, no view is called and no metadata is fetched."""
        contract = _mech_contract()

        await _send_offchain(service, contract, mech_info=INFO, tools_metadata=READ)

        assert _view_calls(contract) == {
            "paymentType": 0,
            "maxDeliveryRate": 0,
            "serviceId": 0,
        }
        service.tool_manager.read_tools_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_mech_info_alone_skips_only_the_views(
        self, service: MarketplaceService
    ) -> None:
        """The metadata is still read, for the service id mech_info names."""
        contract = _mech_contract()

        await _send_offchain(
            service, contract, mech_info=INFO._replace(service_id=11)
        )

        assert sum(_view_calls(contract).values()) == 0
        service.tool_manager.read_tools_metadata.assert_called_once_with(11)

    @pytest.mark.asyncio
    async def test_metadata_alone_skips_only_the_fetch(
        self, service: MarketplaceService
    ) -> None:
        """The mech's views are still read."""
        contract = _mech_contract()

        await _send_offchain(service, contract, tools_metadata=READ)

        assert sum(_view_calls(contract).values()) == 3
        service.tool_manager.read_tools_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_values_passed_are_the_ones_used(
        self, service: MarketplaceService
    ) -> None:
        """The URL, payment type and fallback cap come from what was passed."""
        info = MechInfo(MECH, 7, PaymentType.USDC_TOKEN, 1234)
        read = MetadataRead.ok({"url": "https://passed.example"}, 7)

        send = await _send_offchain(
            service, _mech_contract(), mech_info=info, tools_metadata=read
        )

        kwargs = send.call_args.kwargs
        assert kwargs["mech_offchain_url"] == "https://passed.example"
        assert kwargs["payment_type"] is PaymentType.USDC_TOKEN
        # no expected cost published and no max_cost: the advertised rate is the cap
        assert kwargs["max_delivery_rate"] == 1234
        assert kwargs["fallback_rate"] == 1234

    @pytest.mark.asyncio
    async def test_a_failed_read_passed_in_fails_like_a_fresh_one(
        self, service: MarketplaceService
    ) -> None:
        """A failed MetadataRead is not retried: it names its cause, as a fresh one does."""
        with pytest.raises(ValueError, match="metadata unreadable"):
            await _send_offchain(
                service,
                _mech_contract(),
                mech_info=INFO,
                tools_metadata=MetadataRead.failed("Timeout: slow", 7),
            )
        service.tool_manager.read_tools_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_max_price_still_binds_a_passed_rate(
        self, service: MarketplaceService
    ) -> None:
        """A passed rate above max_price is refused before anything is sent."""
        with pytest.raises(ValueError, match="above max_price"):
            await _send_offchain(
                service,
                _mech_contract(),
                mech_info=INFO,
                tools_metadata=READ,
                max_price=INFO.max_delivery_rate - 1,
            )

    @pytest.mark.asyncio
    async def test_mech_info_matches_the_address_in_any_case(
        self, service: MarketplaceService
    ) -> None:
        """A checksummed and a lower-case address name the same mech."""
        await _send_offchain(
            service,
            _mech_contract(),
            priority_mech=MECH.upper().replace("0X", "0x"),
            mech_info=INFO,
            tools_metadata=READ,
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"mech_info": tuple(INFO)}, "must be the MechInfo"),
            ({"mech_info": INFO._replace(mech="0x" + "8" * 40)}, "not the priority"),
            ({"mech_info": INFO._replace(payment_type="native")}, "not a MechInfo"),
            ({"mech_info": INFO._replace(service_id=True)}, "not a MechInfo"),
            ({"mech_info": INFO._replace(service_id="7")}, "not a MechInfo"),
            ({"mech_info": INFO._replace(max_delivery_rate=-1)}, "not a MechInfo"),
            ({"mech_info": INFO._replace(max_delivery_rate=2**256)}, "not a MechInfo"),
            ({"mech_info": INFO._replace(service_id=-1)}, "not a MechInfo"),
            ({"tools_metadata": {"url": OFFCHAIN_URL}}, "must be the MetadataRead"),
            (
                {"tools_metadata": MetadataRead.ok({"url": OFFCHAIN_URL})},
                "names no service_id",
            ),
            (
                {"tools_metadata": MetadataRead.failed("Timeout: slow")},
                "names no service_id",
            ),
            (
                {
                    "mech_info": INFO,
                    "tools_metadata": MetadataRead.ok({"url": OFFCHAIN_URL}, 8),
                },
                "read for service 8, not the mech's service 7",
            ),
        ],
    )
    async def test_values_of_another_kind_are_refused_before_any_read(
        self, service: MarketplaceService, kwargs: Dict[str, Any], message: str
    ) -> None:
        """A value send_request would not have read itself stops it before any read."""
        contract = _mech_contract()

        with pytest.raises(ValueError, match=message):
            await _send_offchain(service, contract, **kwargs)

        assert sum(_view_calls(contract).values()) == 0
        service.tool_manager.read_tools_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_mech_info_without_a_cap_is_refused_before_any_read(
        self, service: MarketplaceService
    ) -> None:
        """Neither max_price nor max_cost: nothing would bound a stale rate."""
        contract = _mech_contract()

        with (
            patch.object(service, "marketplace_contract"),
            patch(f"{SERVICE}.get_contract", return_value=contract),
            pytest.raises(ValueError, match="needs max_price or max_cost"),
        ):
            await service.send_request(
                prompts=("a",), tools=("t",), use_offchain=True, mech_info=INFO
            )

        assert sum(_view_calls(contract).values()) == 0
        service.tool_manager.read_tools_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_max_cost_alone_is_cap_enough(
        self, service: MarketplaceService
    ) -> None:
        """max_cost alone satisfies the guard, and is the cap signed off-chain."""
        send = await _send_offchain(
            service, _mech_contract(), mech_info=INFO, tools_metadata=READ, max_cost=5
        )

        assert send.call_args.kwargs["max_delivery_rate"] == 5

    @pytest.mark.asyncio
    async def test_a_read_for_another_service_than_the_fresh_one_is_refused(
        self, service: MarketplaceService
    ) -> None:
        """Without mech_info, the read is checked against the freshly read service."""
        contract = _mech_contract()  # serviceId() answers 7

        with (
            patch.object(service, "_validate_tools") as validate,
            pytest.raises(ValueError, match="read for service 8, not the mech's service 7"),
        ):
            await _send_offchain(
                service, contract, tools_metadata=MetadataRead.ok(READ.document, 8)
            )

        assert sum(_view_calls(contract).values()) == 3
        validate.assert_not_called()

    def test_read_tools_metadata_records_the_service_and_uri(self) -> None:
        """A real read carries its service id and URI; failed reads their service id."""
        manager = ToolManager.__new__(ToolManager)
        manager.chain_config = "gnosis"
        manager.mech_config = _mech_config()
        manager.mech_config.complementary_metadata_hash_address = "0x" + "1" * 40
        manager.ledger_api = MagicMock()
        body = b'{"url": "https://mech.example"}'
        response = MagicMock(content=body)
        contract = MagicMock()
        contract.functions.tokenURI.return_value.call.return_value = "ipfs://x"

        with (
            patch(f"{MANAGER}.get_contract", return_value=contract),
            patch(f"{MANAGER}.requests.get", return_value=response),
            patch(f"{MANAGER}.manifest_matches_uri", return_value=True),
        ):
            read = manager.read_tools_metadata(7)
        with (
            patch(f"{MANAGER}.get_contract", return_value=contract),
            patch(f"{MANAGER}.requests.get", return_value=response),
            patch(f"{MANAGER}.manifest_matches_uri", return_value=False),
            patch(f"{MANAGER}.logger"),
        ):
            mismatch = manager.read_tools_metadata(7)

        assert (read.service_id, read.uri) == (7, "ipfs://x")
        assert read.document == {"url": "https://mech.example"}
        assert (mismatch.service_id, mismatch.document) == (7, None)


class TestPriorReadsEndToEnd:
    """With prior reads, the per-request reads and checks still run, unmocked."""

    @pytest.mark.asyncio
    async def test_nonce_and_request_id_reads_still_run(
        self, service: MarketplaceService
    ) -> None:
        """mapNonces and getRequestId are read; the POST goes to the passed URL."""
        service.signer = _real_signing_signer()
        marketplace = _honest(MagicMock())
        marketplace.functions.mapNonces.return_value.call.return_value = 5
        mech_contract = _mech_contract()
        watcher = MagicMock()
        watcher.return_value.watch = AsyncMock(return_value={})

        with (
            patch.object(service, "marketplace_contract", return_value=marketplace),
            patch(f"{SERVICE}.get_contract", return_value=mech_contract),
            patch(
                "mech_client.infrastructure.ipfs.metadata.fetch_ipfs_hash",
                return_value=("0x" + "b" * 64, "full-hash", '{"prompt":"a"}'),
            ),
            patch(
                f"{SERVICE}.requests.post", return_value=_mock_http_response(200)
            ) as post,
            patch(f"{SERVICE}.OffchainDeliveryWatcher", watcher),
        ):
            result = await service.send_request(
                prompts=("a",),
                tools=("t",),
                use_offchain=True,
                nonces=[5],
                mech_info=INFO,
                tools_metadata=READ,
                max_price=LOOSE_CAP,
            )

        views = marketplace.functions
        views.mapNonces.return_value.call.assert_called_once_with()
        assert views.getRequestId.call_count == 1
        assert views.getRequestId.call_args.args[3] == INFO.max_delivery_rate
        assert sum(_view_calls(mech_contract).values()) == 0
        service.tool_manager.read_tools_metadata.assert_not_called()
        posted_to = post.call_args.kwargs.get("url") or post.call_args.args[0]
        assert posted_to == f"{OFFCHAIN_URL}/send_signed_requests"
        assert post.call_args.kwargs["data"]["nonce"] == 5
        assert result["nonces"] == [5]
        # the terms notice is built from the document passed in
        service.tool_manager.terms_report.assert_called_once_with(
            MECH, READ.document
        )

    @pytest.mark.asyncio
    async def test_the_terms_check_uses_the_fresh_document_when_none_is_passed(
        self, service: MarketplaceService
    ) -> None:
        """Without tools_metadata, the notice is built from the document just read."""
        fresh = MetadataRead.ok({"url": OFFCHAIN_URL, "termsUrl": "https://f.test"}, 7)
        service.tool_manager.read_tools_metadata.return_value = fresh

        await _send_offchain(service, _mech_contract(), mech_info=INFO)

        service.tool_manager.terms_report.assert_called_once_with(
            MECH, fresh.document
        )


class TestPriorReadsOnchain:
    """On-chain, a passed rate is the charge: the caps bind it and it is what is paid."""

    async def _send(
        self, service: MarketplaceService, info: MechInfo, prompts: int, **kwargs: Any
    ) -> Tuple[MagicMock, MagicMock]:
        """Send on-chain with prior reads; return the executor and payment strategy."""
        kwargs.setdefault("max_price", LOOSE_CAP)
        executor = MagicMock()
        executor.get_sender_address.return_value = "0x" + "a" * 40
        executor.execute_transaction.return_value = "0x" + "1" * 64
        service.executor = executor
        strategy = MagicMock()
        strategy.check_balance.return_value = True
        strategy.approve_if_needed.return_value = "0x" + "2" * 64
        watcher = MagicMock()
        watcher.return_value.watch = AsyncMock(return_value={})
        with (
            patch.object(service, "marketplace_contract"),
            patch(f"{SERVICE}.PaymentStrategyFactory.create", return_value=strategy),
            patch(f"{SERVICE}.push_metadata_to_ipfs", return_value=("0x2", "x")),
            patch(f"{SERVICE}.wait_for_receipt", return_value={"status": 1}),
            patch(f"{SERVICE}.watch_for_marketplace_request_ids", return_value=[]),
            patch(f"{SERVICE}.OnchainDeliveryWatcher", watcher),
        ):
            await service.send_request(
                prompts=("a",) * prompts,
                tools=("t",) * prompts,
                mech_info=info,
                tools_metadata=READ,
                **kwargs,
            )
        return executor, strategy

    @pytest.mark.asyncio
    async def test_native_value_is_the_passed_rate_times_prompts(
        self, service: MarketplaceService
    ) -> None:
        """The transaction signs the passed rate and sends rate x n."""
        executor, _ = await self._send(service, INFO, 3)

        kwargs = executor.execute_transaction.call_args.kwargs
        assert kwargs["method_args"]["maxDeliveryRate"] == INFO.max_delivery_rate
        assert kwargs["tx_args"]["value"] == 3 * INFO.max_delivery_rate

    @pytest.mark.asyncio
    async def test_token_approval_is_the_passed_rate_times_prompts(
        self, service: MarketplaceService
    ) -> None:
        """A token mech is approved exactly rate x n, and no value is sent."""
        info = INFO._replace(payment_type=PaymentType.USDC_TOKEN, max_delivery_rate=250)

        executor, strategy = await self._send(service, info, 2)

        assert strategy.approve_if_needed.call_args.kwargs["amount"] == 500
        assert executor.execute_transaction.call_args.kwargs["tx_args"]["value"] == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"max_cost": INFO.max_delivery_rate - 1}, "above the"),
            ({"max_price": 2 * INFO.max_delivery_rate - 1}, "above max_price"),
        ],
        ids=["max_cost", "max_price"],
    )
    async def test_the_caps_refuse_a_passed_rate_before_approve_or_tx(
        self, service: MarketplaceService, kwargs: Dict[str, Any], message: str
    ) -> None:
        """A passed rate over max_cost or max_price stops before any approve or tx."""
        info = INFO._replace(payment_type=PaymentType.USDC_TOKEN)
        executor = MagicMock()
        service.executor = executor
        strategy = MagicMock()

        with (
            patch.object(service, "marketplace_contract"),
            patch(f"{SERVICE}.PaymentStrategyFactory.create", return_value=strategy),
            pytest.raises(ValueError, match=message),
        ):
            await service.send_request(
                prompts=("a", "b"),
                tools=("t", "t"),
                mech_info=info,
                tools_metadata=READ,
                **kwargs,
            )

        strategy.approve_if_needed.assert_not_called()
        executor.execute_transaction.assert_not_called()


IDENTIFICATION = "mech_client.domain.identification"
OPERATOR_TERMS = "https://operator.test/terms"
BOUND = {"mech": MECH, "chain_id": 100}
TERMS_READ = MetadataRead.ok({"url": OFFCHAIN_URL, "termsUrl": OPERATOR_TERMS}, 7)


def _resolver(outcome: str) -> MagicMock:
    """A getaddrinfo stand-in for one identification outcome, counting lookups."""
    own_name = identification_name(MECH, 100)

    def getaddrinfo(name: str, _port: Any) -> list:
        if outcome == "broken":
            raise OSError("network unreachable")
        if outcome == "valory" and name == own_name:
            return [("ok",)]
        raise socket.gaierror(socket.EAI_NONAME, "not known")

    return MagicMock(side_effect=getaddrinfo)


def _real_terms(service: MarketplaceService) -> ToolManager:
    """Give the service's tool manager the real terms report; return that manager."""
    manager = ToolManager.__new__(ToolManager)
    manager.mech_config = service.mech_config
    service.tool_manager.terms_report = manager.terms_report
    return manager


class TestTermsReport:
    """A terms report passed in replaces the DNS check, and nothing else."""

    async def _notice(
        self, service: MarketplaceService, outcome: str, **kwargs: Any
    ) -> Tuple[MagicMock, List[Any], List[Any]]:
        """Send with a real terms notice; return the lookups, info and warning calls."""
        lookups = _resolver(outcome)
        with (
            patch(f"{IDENTIFICATION}.socket.getaddrinfo", lookups),
            patch(f"{IDENTIFICATION}.logger"),
            patch(f"{SERVICE}.logger.info") as info,
            patch(f"{SERVICE}.logger.warning") as warning,
        ):
            await _send_offchain(
                service,
                _mech_contract(),
                mech_info=INFO,
                tools_metadata=TERMS_READ,
                **kwargs,
            )
        return lookups, info.call_args_list, warning.call_args_list

    @pytest.mark.asyncio
    @pytest.mark.parametrize("outcome", ["valory", "not_valory", "broken"])
    async def test_a_passed_report_skips_the_lookups_and_says_the_same(
        self, service: MarketplaceService, outcome: str
    ) -> None:
        """Same notice, same warning, no DNS lookup; without one, the lookups run."""
        manager = _real_terms(service)
        with (
            patch(f"{IDENTIFICATION}.socket.getaddrinfo", _resolver(outcome)),
            patch(f"{IDENTIFICATION}.logger"),
        ):
            report = manager.terms_report(MECH, TERMS_READ.document)

        fresh_lookups, fresh_info, fresh_warning = await self._notice(
            service, outcome
        )
        lookups, info, warning = await self._notice(
            service, outcome, terms_report=report
        )

        assert fresh_lookups.call_count >= 1
        lookups.assert_not_called()
        assert (info, warning) == (fresh_info, fresh_warning)
        if outcome == "valory":
            assert call(VALORY_TERMS_NOTICE) in info
        if outcome == "broken":
            assert call(IDENTIFICATION_NOTE) in warning
        else:
            assert call(IDENTIFICATION_NOTE) not in warning

    @pytest.mark.asyncio
    async def test_a_mech_report_is_accepted(
        self, service: MarketplaceService
    ) -> None:
        """mech_report_or_terms adds keys to the terms report; they are ignored."""
        _real_terms(service)
        report = {
            **BOUND,
            "valory_operated": False,
            "terms_url": OPERATOR_TERMS,
            "report_note": "only the terms are reported",
            "delivery": {},
            "payment": {},
        }

        lookups, info, _ = await self._notice(
            service, "not_valory", terms_report=report
        )

        lookups.assert_not_called()
        assert (
            call(f"The operator of this Mech publishes terms at {OPERATOR_TERMS}")
            in info
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "read",
        [TERMS_READ, MetadataRead.ok({"url": OFFCHAIN_URL}, 7)],
        ids=["other_link", "document_without_link"],
    )
    async def test_a_report_from_another_document_is_refused_before_sending(
        self, service: MarketplaceService, read: MetadataRead
    ) -> None:
        """Both links present and different: the send stops."""
        _real_terms(service)
        report = {
            **BOUND,
            "valory_operated": False,
            "terms_url": "https://elsewhere.test/t",
        }
        lookups = _resolver("not_valory")

        with (
            patch(f"{IDENTIFICATION}.socket.getaddrinfo", lookups),
            patch.object(service, "marketplace_contract"),
            patch.object(
                service, "_send_offchain_request", new_callable=AsyncMock
            ) as send,
            pytest.raises(ValueError, match="made from another document"),
        ):
            await service.send_request(
                prompts=("a",),
                tools=("t",),
                use_offchain=True,
                mech_info=INFO,
                tools_metadata=read,
                terms_report=report,
                max_price=LOOSE_CAP,
            )

        send.assert_not_called()
        lookups.assert_not_called()

    async def _send_onchain(
        self, service: MarketplaceService, read: MetadataRead, report: Dict[str, Any]
    ) -> Tuple[MagicMock, List[Any]]:
        """Send on-chain with a terms report; return the executor and info calls."""
        executor = MagicMock()
        executor.execute_transaction.return_value = "0x" + "1" * 64
        service.executor = executor
        watcher = MagicMock()
        watcher.return_value.watch = AsyncMock(return_value={})
        lookups = _resolver("not_valory")
        with (
            patch(f"{IDENTIFICATION}.socket.getaddrinfo", lookups),
            patch.object(service, "marketplace_contract"),
            patch(f"{SERVICE}.PaymentStrategyFactory"),
            patch(f"{SERVICE}.push_metadata_to_ipfs", return_value=("0x2", "x")),
            patch(f"{SERVICE}.wait_for_receipt", return_value={"status": 1}),
            patch(f"{SERVICE}.watch_for_marketplace_request_ids", return_value=[]),
            patch(f"{SERVICE}.OnchainDeliveryWatcher", watcher),
            patch(f"{SERVICE}.logger.info") as info,
            patch(f"{SERVICE}.logger.warning"),
        ):
            await service.send_request(
                prompts=("a",),
                tools=("t",),
                mech_info=INFO,
                tools_metadata=read,
                terms_report=report,
                max_price=LOOSE_CAP,
            )
        lookups.assert_not_called()
        return executor, info.call_args_list

    @pytest.mark.asyncio
    async def test_a_report_built_without_a_document_is_accepted(
        self, service: MarketplaceService
    ) -> None:
        """terms_report(mech, None) has no terms_url; the notice uses this request's link."""
        manager = _real_terms(service)
        with patch(f"{IDENTIFICATION}.socket.getaddrinfo", _resolver("not_valory")):
            report = manager.terms_report(MECH, None)
        assert "terms_url" not in report
        assert (report["mech"], report["chain_id"]) == (MECH, 100)

        executor, info = await self._send_onchain(service, TERMS_READ, report)

        executor.execute_transaction.assert_called_once()
        assert (
            call(f"The operator of this Mech publishes terms at {OPERATOR_TERMS}")
            in info
        )

    @pytest.mark.asyncio
    async def test_the_report_mech_is_compared_in_any_case(
        self, service: MarketplaceService
    ) -> None:
        """A report naming the mech in another case is for the same mech."""
        _real_terms(service)
        report = {"mech": "0x" + "A" * 40, "chain_id": 100, "valory_operated": False}
        info = MechInfo("0x" + "a" * 40, 7, PaymentType.NATIVE, 10**15)

        lookups = _resolver("not_valory")
        with (
            patch(f"{IDENTIFICATION}.socket.getaddrinfo", lookups),
            patch(f"{SERVICE}.logger.info"),
        ):
            await _send_offchain(
                service,
                _mech_contract(),
                priority_mech="0x" + "a" * 40,
                mech_info=info,
                tools_metadata=READ,
                terms_report=report,
            )
        lookups.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("read", "report"),
        [
            (
                MetadataRead.failed("Timeout: slow", 7),
                {**BOUND, "valory_operated": False, "terms_url": OPERATOR_TERMS},
            ),
            (
                TERMS_READ,
                {**BOUND, "valory_operated": False, "report_note": "unreadable"},
            ),
        ],
        ids=["request_read_failed", "report_read_failed"],
    )
    async def test_a_failed_read_on_either_side_does_not_refuse(
        self, service: MarketplaceService, read: MetadataRead, report: Dict[str, Any]
    ) -> None:
        """Nothing to compare: the request is sent, on the report's identification."""
        _real_terms(service)

        executor, _ = await self._send_onchain(service, read, report)

        executor.execute_transaction.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "report",
        [
            "valory",
            ["valory_operated"],
            {},
            {**BOUND},
            {**BOUND, "valory_operated": "yes"},
            {**BOUND, "valory_operated": 1, "terms": VALORY_TERMS_NOTICE},
            {**BOUND, "valory_operated": True},
            {**BOUND, "valory_operated": True, "terms": "Other terms apply."},
            {
                **BOUND,
                "valory_operated": True,
                "terms": VALORY_TERMS_NOTICE,
                "identification_note": IDENTIFICATION_NOTE,
            },
            {**BOUND, "valory_operated": False, "terms": VALORY_TERMS_NOTICE},
            {**BOUND, "valory_operated": False, "identification_note": "Trust me."},
            {"valory_operated": False},
            {"chain_id": 100, "valory_operated": False},
            {"mech": MECH, "valory_operated": False},
            {**BOUND, "mech": "0x" + "8" * 40, "valory_operated": False},
            {**BOUND, "mech": None, "valory_operated": False},
            {**BOUND, "chain_id": 137, "valory_operated": False},
            {**BOUND, "chain_id": "100", "valory_operated": False},
            {**BOUND, "chain_id": True, "valory_operated": False},
        ],
    )
    async def test_a_report_terms_report_would_not_write_is_refused_before_any_read(
        self, service: MarketplaceService, report: Any
    ) -> None:
        """Wrong type, another mech or chain, no binding, or identification keys
        that disagree, stop the request first."""
        _real_terms(service)
        contract = _mech_contract()
        lookups = _resolver("valory")

        with (
            patch(f"{IDENTIFICATION}.socket.getaddrinfo", lookups),
            pytest.raises(ValueError, match="terms_report"),
        ):
            await _send_offchain(service, contract, terms_report=report)

        assert sum(_view_calls(contract).values()) == 0
        service.tool_manager.read_tools_metadata.assert_not_called()
        lookups.assert_not_called()


class TestPollSchedule:
    """send_request hands a poll schedule to the watcher of either flow."""

    @pytest.mark.asyncio
    async def test_offchain_gets_the_schedule(
        self, service: MarketplaceService
    ) -> None:
        """The off-chain send receives the checked schedule."""
        send = await _send_offchain(
            service, _mech_contract(), poll_schedule=list(FAST_POLL_SCHEDULE)
        )

        assert send.call_args.kwargs["poll_schedule"] == FAST_POLL_SCHEDULE

    @pytest.mark.asyncio
    async def test_offchain_watcher_gets_the_schedule(
        self, service: MarketplaceService
    ) -> None:
        """_send_offchain_request builds its watcher with the schedule."""
        watcher_cls = MagicMock()
        watcher_cls.return_value.watch = AsyncMock(return_value={})

        with (
            patch(f"{SERVICE}.OffchainDeliveryWatcher", watcher_cls),
            patch.object(service, "requester", return_value=MECH),
        ):
            await service._send_offchain_request(  # pylint: disable=protected-access
                marketplace_contract=MagicMock(),
                prompts=(),
                tools=(),
                priority_mech_address=MECH,
                max_delivery_rate=1,
                payment_type=PaymentType.NATIVE,
                response_timeout=300,
                mech_offchain_url=OFFCHAIN_URL,
                extra_attributes=None,
                timeout=5.0,
                nonce_mode="sequential",
                poll_schedule=FAST_POLL_SCHEDULE,
            )

        assert watcher_cls.call_args.kwargs["poll_schedule"] == FAST_POLL_SCHEDULE

    @pytest.mark.asyncio
    @pytest.mark.parametrize("schedule", [None, FAST_POLL_SCHEDULE])
    async def test_onchain_watcher_gets_the_schedule(
        self, service: MarketplaceService, schedule: Optional[tuple]
    ) -> None:
        """The on-chain watcher receives the schedule, None by default."""
        watcher_cls = MagicMock()
        watcher_cls.return_value.watch = AsyncMock(return_value={})
        service.executor = MagicMock()

        with (
            patch.object(service, "marketplace_contract"),
            patch.object(service, "_send_marketplace_request", return_value="0x1"),
            patch(f"{SERVICE}.PaymentStrategyFactory"),
            patch(f"{SERVICE}.push_metadata_to_ipfs", return_value=("0x2", "x")),
            patch(f"{SERVICE}.wait_for_receipt", return_value={"status": 1}),
            patch(f"{SERVICE}.watch_for_marketplace_request_ids", return_value=[]),
            patch(f"{SERVICE}.OnchainDeliveryWatcher", watcher_cls),
        ):
            await service.send_request(
                prompts=("a",),
                tools=("t",),
                mech_info=INFO,
                tools_metadata=READ,
                poll_schedule=schedule,
                max_price=LOOSE_CAP,
            )

        assert watcher_cls.call_args.kwargs["poll_schedule"] == schedule

    @pytest.mark.asyncio
    async def test_a_bad_schedule_is_refused_before_any_read(
        self, service: MarketplaceService
    ) -> None:
        """An out-of-range wait stops the request before the marketplace is touched."""
        with patch.object(service, "marketplace_contract") as marketplace:
            with pytest.raises(ValueError, match="poll_schedule"):
                await service.send_request(
                    prompts=("a",), tools=("t",), poll_schedule=(0.5, 10.0)
                )

        marketplace.assert_not_called()
