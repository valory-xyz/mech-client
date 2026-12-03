# -*- coding: utf-8 -*-
# ------------------------------------------------------------------------------
#
#   Copyright 2025-2026 Valory AG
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

"""Integration tests for configuration loader with real mechs.json file."""

import json
from pathlib import Path

import mech_client.infrastructure.config.loader as config_loader
import pytest
from mech_client.infrastructure.config import get_mech_config
from mech_client.infrastructure.config.constants import CHAIN_ID_TO_NAME, MECH_CONFIGS
from mech_client.utils.constants import CHAIN_NAME_TO_ID


class TestGetMechConfigIntegration:
    """Integration tests that load actual mechs.json file."""

    def test_load_gnosis_config_with_nvm_subscription(self) -> None:
        """Test loading gnosis config handles nvm_subscription field correctly.

        This test loads the actual mechs.json file which contains nvm_subscription
        for gnosis chain. The loader should exclude this field when creating MechConfig.
        """
        config = get_mech_config("gnosis")

        # Verify core config loaded
        assert config is not None
        assert config.mech_marketplace_contract is not None
        assert config.complementary_metadata_hash_address is not None
        assert config.rpc_url is not None
        assert config.ledger_config is not None
        assert config.ledger_config.chain_id == 100

        # Verify MechConfig doesn't have nvm_subscription attribute
        assert not hasattr(config, "nvm_subscription")

    def test_load_base_config_with_nvm_subscription(self) -> None:
        """Test loading base config handles nvm_subscription field correctly.

        Base chain also has nvm_subscription in mechs.json.
        """
        config = get_mech_config("base")

        # Verify core config loaded
        assert config is not None
        assert config.mech_marketplace_contract is not None
        assert config.ledger_config.chain_id == 8453

        # Verify MechConfig doesn't have nvm_subscription attribute
        assert not hasattr(config, "nvm_subscription")

    def test_load_polygon_config_without_nvm_subscription(self) -> None:
        """Test loading polygon config (no nvm_subscription field)."""
        config = get_mech_config("polygon")

        # Verify core config loaded
        assert config is not None
        assert config.mech_marketplace_contract is not None
        assert config.ledger_config.chain_id == 137

    def test_load_optimism_config_without_nvm_subscription(self) -> None:
        """Test loading optimism config (no nvm_subscription field)."""
        config = get_mech_config("optimism")

        # Verify core config loaded
        assert config is not None
        assert config.mech_marketplace_contract is not None
        assert config.ledger_config.chain_id == 10

    def test_load_robinhood_config(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test loading robinhood config: its marketplace indexer is an SQD squid."""
        monkeypatch.delenv("MECHX_SUBGRAPH_URL", raising=False)
        monkeypatch.delenv("MECHX_REGISTRY_SUBGRAPH_URL", raising=False)

        config = get_mech_config("robinhood")

        assert config.ledger_config.chain_id == 4663
        assert (
            config.mech_marketplace_contract
            == "0xa45E64d13A30a51b91ae0eb182e88a40e9b18eD8"
        )
        assert (
            config.complementary_metadata_hash_address
            == "0xD1155408D58293BE0743225bcDe28b9FD0C12378"
        )
        assert (
            config.subgraph_url
            == "https://subgraph.autonolas.tech/squid/marketplace-robinhood/graphql"
        )
        assert config.subgraph_dialect == "squid"
        assert get_mech_config("gnosis").subgraph_dialect == "graph"
        assert CHAIN_ID_TO_NAME[4663] == "robinhood"
        assert CHAIN_NAME_TO_ID["robinhood"] == 4663

    @pytest.mark.parametrize(
        ("chain", "chain_id", "marketplace", "metadata", "rpc_url"),
        [
            pytest.param(
                "arbitrum",
                42161,
                "0xf76953444C35F1FcE2F6CA1b167173357d3F5C17",
                "0x02C26437B292D86c5F4F21bbCcE0771948274f84",
                "https://arb1.arbitrum.io/rpc",
                id="arbitrum",
            ),
            pytest.param(
                "celo",
                42220,
                "0x17d96ba4532fe91809326092fE4D5606A7B7a0d8",
                "0xc096362fa6f4A4B1a9ea68b1043416f3381ce300",
                "https://celo-rpc.publicnode.com",
                id="celo",
            ),
            pytest.param(
                "ethereum",
                1,
                "0x3d6494CE09a9f40c0B5a92BdBD7c7A9b0e3912b1",
                "0x0561cE39A1ab785B02DE0D9903125702559993A1",
                "https://ethereum-rpc.publicnode.com",
                id="ethereum",
            ),
        ],
    )
    def test_load_marketplace_config_without_subgraph(
        self,
        monkeypatch: pytest.MonkeyPatch,
        chain: str,
        chain_id: int,
        marketplace: str,
        metadata: str,
        rpc_url: str,
    ) -> None:
        """Test a client-mode chain loads its marketplace and default RPC, but no indexer yet."""
        monkeypatch.delenv("MECHX_CHAIN_RPC", raising=False)

        config = get_mech_config(chain)

        assert config.ledger_config.chain_id == chain_id
        assert config.mech_marketplace_contract == marketplace
        assert config.complementary_metadata_hash_address == metadata
        assert config.rpc_url == config.ledger_config.address == rpc_url
        assert config.subgraph_url == config.registry_subgraph_url == ""
        assert config.subgraph_url_env is None
        assert config.registry_subgraph_url_env is None
        assert CHAIN_ID_TO_NAME[chain_id] == chain
        assert CHAIN_NAME_TO_ID[chain] == chain_id

    def test_arbitrum_gas_limit_covers_a_marketplace_request(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test Arbitrum's fallback gas limit covers a marketplace request."""
        monkeypatch.delenv("MECHX_GAS_LIMIT", raising=False)
        monkeypatch.delenv("MECHX_CHAIN_RPC", raising=False)

        assert get_mech_config("arbitrum").gas_limit >= 500_000

    def test_every_mechs_json_entry_loads_with_a_valid_dialect(self) -> None:
        """Test every chain shipped in mechs.json loads with a known dialect."""
        for chain in json.loads(MECH_CONFIGS.read_text()):
            config = get_mech_config(chain)
            assert config.mech_marketplace_contract is not None
            assert config.ledger_config is not None
            assert config.subgraph_dialect in ("graph", "squid")

    def test_gnosis_config_has_expected_fields(self) -> None:
        """Test gnosis config has all expected MechConfig fields."""
        config = get_mech_config("gnosis")

        # Required MechConfig fields
        assert config.complementary_metadata_hash_address is not None
        assert config.rpc_url is not None
        assert config.ledger_config is not None
        assert config.gas_limit > 0
        assert config.transaction_url is not None
        assert config.subgraph_url is not None
        assert config.price > 0
        assert config.mech_marketplace_contract is not None

    def test_ledger_config_fields_populated(self) -> None:
        """Test ledger_config is properly populated for all chains."""
        for chain in json.loads(MECH_CONFIGS.read_text()):
            config = get_mech_config(chain)
            ledger_config = config.ledger_config

            # Verify all ledger config fields populated
            assert ledger_config.address is not None
            assert ledger_config.chain_id > 0
            assert isinstance(ledger_config.poa_chain, bool)
            assert ledger_config.default_gas_price_strategy is not None
            assert isinstance(ledger_config.is_gas_estimation_enabled, bool)

    def test_unknown_subgraph_dialect_fails_when_the_config_loads(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test a mistyped subgraph_dialect in mechs.json fails at load, not at query."""
        configs = json.loads(MECH_CONFIGS.read_text())
        configs["robinhood"]["subgraph_dialect"] = "hasura"
        mistyped = tmp_path / "mechs.json"
        mistyped.write_text(json.dumps(configs))
        monkeypatch.setattr(config_loader, "MECH_CONFIGS", mistyped)

        with pytest.raises(
            ValueError, match="Unknown subgraph_dialect 'hasura' for chain 'robinhood'"
        ):
            get_mech_config("robinhood")

    @pytest.mark.parametrize("field", ["subgraph_dialect", "registry_subgraph_dialect"])
    def test_missing_subgraph_dialect_fails_when_the_config_loads(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
    ) -> None:
        """Test a chain entry without subgraph_dialect fails instead of defaulting."""
        configs = json.loads(MECH_CONFIGS.read_text())
        del configs["robinhood"][field]
        incomplete = tmp_path / "mechs.json"
        incomplete.write_text(json.dumps(configs))
        monkeypatch.setattr(config_loader, "MECH_CONFIGS", incomplete)

        with pytest.raises(
            ValueError, match="requires subgraph_dialect and registry_subgraph_dialect"
        ):
            get_mech_config("robinhood")


@pytest.mark.parametrize("chain", ["base", "polygon"])
def test_marketplace_and_registry_use_distinct_squid_endpoints(monkeypatch, chain):
    """Separate endpoint variables select distinct clients with the same dialect."""
    monkeypatch.delenv("MECHX_SUBGRAPH_URL", raising=False)
    monkeypatch.delenv("MECHX_REGISTRY_SUBGRAPH_URL", raising=False)
    monkeypatch.setenv(
        f"MECHX_MARKETPLACE_{chain.upper()}_SQUID_URL", "https://squid.test/graphql"
    )
    monkeypatch.setenv(
        f"MECHX_REGISTRY_{chain.upper()}_SQUID_URL", "https://registry.test/graphql"
    )
    config = get_mech_config(chain)
    assert config.registry_subgraph_url == "https://registry.test/graphql"
    assert config.subgraph_url == "https://squid.test/graphql"
    assert config.subgraph_dialect == "squid"
    assert config.registry_subgraph_dialect == "squid"
