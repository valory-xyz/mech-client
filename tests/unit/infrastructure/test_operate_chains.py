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

"""Tests for operate chain names and the per-chain service lookup."""

from typing import Any, Dict, List
from unittest.mock import MagicMock

from mech_client.infrastructure.operate.chains import find_operate_service


def _operate_with(services: List[Dict[str, Any]]) -> MagicMock:
    service_manager = MagicMock()
    service_manager.json = services
    operate = MagicMock()
    operate.service_manager.return_value = service_manager
    return operate


class TestFindOperateService:
    """Tests for find_operate_service."""

    def test_loads_the_service_on_the_chain(self) -> None:
        """Test the service whose home chain matches is loaded."""
        operate = _operate_with(
            [{"home_chain": "gnosis", "service_config_id": "test-service"}]
        )

        service_manager = operate.service_manager.return_value
        service = service_manager.load.return_value
        service.chain_configs = {"gnosis": "gnosis-entry"}

        result = find_operate_service(operate, "gnosis")

        assert result == (service, "gnosis-entry")
        service_manager.load.assert_called_once_with("test-service")

    def test_chain_entry_is_none_when_the_service_has_none_for_the_chain(
        self,
    ) -> None:
        """Test a service without a chain_configs entry for the chain has none."""
        operate = _operate_with(
            [{"home_chain": "gnosis", "service_config_id": "test-service"}]
        )
        operate.service_manager.return_value.load.return_value.chain_configs = {}

        result = find_operate_service(operate, "gnosis")

        assert result is not None
        assert result.chain_entry is None

    def test_returns_none_without_a_service_on_the_chain(self) -> None:
        """Test None is returned when no service is set up on the chain."""
        operate = _operate_with(
            [{"home_chain": "base", "service_config_id": "base-service"}]
        )

        assert find_operate_service(operate, "gnosis") is None

    def test_loads_only_the_first_matching_service(self) -> None:
        """Test the first service on the chain wins."""
        operate = _operate_with(
            [
                {"home_chain": "gnosis", "service_config_id": "first-service"},
                {"home_chain": "gnosis", "service_config_id": "second-service"},
            ]
        )

        find_operate_service(operate, "gnosis")

        operate.service_manager.return_value.load.assert_called_once_with(
            "first-service"
        )

    def test_finds_arbitrum_under_its_operate_name(self) -> None:
        """Test an Arbitrum service and its entry, stored as arbitrum_one, are found."""
        operate = _operate_with(
            [{"home_chain": "arbitrum_one", "service_config_id": "arb-id"}]
        )
        service = operate.service_manager.return_value.load.return_value
        service.chain_configs = {"arbitrum_one": "arb-entry"}

        result = find_operate_service(operate, "arbitrum")

        assert result is not None
        assert result.chain_entry == "arb-entry"
        operate.service_manager.return_value.load.assert_called_once_with("arb-id")
