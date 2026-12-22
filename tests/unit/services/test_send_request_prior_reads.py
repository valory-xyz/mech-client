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

from typing import Any, Dict, Iterator, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mech_client.domain.delivery import FAST_POLL_SCHEDULE
from mech_client.domain.tools.manager import ToolManager
from mech_client.domain.tools.models import MetadataRead
from mech_client.infrastructure.config import PaymentType
from mech_client.infrastructure.config.chain_config import LedgerConfig
from mech_client.services.marketplace_service import MarketplaceService, MechInfo

SERVICE = "mech_client.services.marketplace_service"
MECH = "0x" + "9" * 40
OFFCHAIN_URL = "https://mech.example"
INFO = MechInfo(MECH, 7, PaymentType.NATIVE, 10**15)
READ = MetadataRead.ok({"url": OFFCHAIN_URL})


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
        read = MetadataRead.ok({"url": "https://passed.example"})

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
                tools_metadata=MetadataRead.failed("Timeout: slow"),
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
            ({"tools_metadata": {"url": OFFCHAIN_URL}}, "must be the MetadataRead"),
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
