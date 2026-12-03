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

"""Tests for mech command."""

import json
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from unittest.mock import MagicMock, patch

import pytest
import requests
from click.testing import CliRunner
from mech_client.cli.commands.mech_cmd import (
    _fetch_manifest,
    _fetch_terms_url,
    _fetch_terms_urls,
    _valory_operated_labels,
    mech,
)
from mech_client.infrastructure.config import get_mech_config
from mech_client.infrastructure.subgraph.queries import MechRecord
from mech_client.utils.errors import SubgraphError
from mech_client.utils.errors.exceptions import ManifestError
from mech_client.utils.constants import SUPPORTED_MARKETPLACE_CHAINS

TERMS_URL = "https://www.valory.xyz/terms/mechs"


@pytest.fixture(autouse=True)
def _no_identification_network() -> None:
    """Keep the listing tests off the network for the Operator column too.

    The column asks the identification check per mech. Existing listing tests
    only care about the subgraph shape, so by default every mech is
    unconfirmed and the column renders blank.
    """
    with patch(
        "mech_client.cli.commands.mech_cmd.is_valory_operated", return_value=False
    ):
        yield


@pytest.fixture(autouse=True)
def _no_metadata_network() -> None:
    """Keep the listing tests off the network: metadata fetches fail fast.

    The Terms column reads each mech's metadata over HTTP. Existing listing
    tests only care about the subgraph shape, so by default every fetch
    raises and the column renders as None. Tests that exercise the column
    patch ``requests.get`` themselves.
    """
    with patch(
        "mech_client.cli.commands.mech_cmd.requests.get",
        side_effect=requests.ConnectionError("no network in tests"),
    ):
        yield


class TestFetchTermsUrl:
    """_fetch_terms_url reads termsUrl from a metadata document, or gives None."""

    def test_returns_none_without_a_metadata_link(self) -> None:
        """No link means nothing to fetch; no HTTP call is made."""
        with patch("mech_client.cli.commands.mech_cmd.requests.get") as mock_get:
            assert _fetch_terms_url(None) is None
        mock_get.assert_not_called()

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ({"termsUrl": TERMS_URL}, TERMS_URL),
            ({"termsUrl": f"  {TERMS_URL}  "}, TERMS_URL),
            ({"name": "Mech"}, None),
            ({"termsUrl": ""}, None),
            ({"termsUrl": None}, None),
            ({"termsUrl": 123}, None),
            ({"termsUrl": ["x"]}, None),
            (["not", "a", "dict"], None),
        ],
        ids=[
            "present",
            "stripped",
            "absent",
            "empty",
            "null",
            "int",
            "list_value",
            "non_dict",
        ],
    )
    def test_reads_terms_url_from_metadata(
        self, body: object, expected: object
    ) -> None:
        """Only a non-blank termsUrl on a dict body is returned."""
        response = MagicMock()
        response.json.return_value = body
        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", return_value=response
        ) as mock_get:
            assert _fetch_terms_url("https://gateway/ipfs/abc") == expected
        mock_get.assert_called_once_with("https://gateway/ipfs/abc", timeout=10)

    @pytest.mark.parametrize(
        "error",
        [requests.Timeout("slow"), requests.ConnectionError("down")],
        ids=["timeout", "connection"],
    )
    def test_transport_failure_yields_none(self, error: Exception) -> None:
        """A slow or unreachable gateway must not break the listing."""
        with patch("mech_client.cli.commands.mech_cmd.requests.get", side_effect=error):
            assert _fetch_terms_url("https://gateway/ipfs/abc") is None

    def test_invalid_json_body_yields_none(self) -> None:
        """A gateway body that is not JSON must not break the listing."""
        response = MagicMock()
        response.json.side_effect = ValueError("bad json")
        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", return_value=response
        ):
            assert _fetch_terms_url("https://gateway/ipfs/abc") is None


class TestFetchTermsUrls:
    """_fetch_terms_urls fans the per-mech fetches out and keeps table order."""

    def test_empty_input_makes_no_calls(self) -> None:
        """No mechs, no threads, no HTTP."""
        with patch("mech_client.cli.commands.mech_cmd.requests.get") as mock_get:
            assert _fetch_terms_urls([]) == []
        mock_get.assert_not_called()

    def test_one_malformed_document_does_not_fail_the_table(self) -> None:
        """A non-string termsUrl in one document yields None for that row only."""

        def fake_get(url: str, timeout: int) -> MagicMock:  # noqa: ARG001
            response = MagicMock()
            response.json.return_value = (
                {"termsUrl": 123} if url.endswith("bad") else {"termsUrl": TERMS_URL}
            )
            return response

        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", side_effect=fake_get
        ):
            assert _fetch_terms_urls(["https://g/bad", "https://g/ok"]) == [
                None,
                TERMS_URL,
            ]

    def test_results_keep_the_input_order_and_nones(self) -> None:
        """Each output slot matches its input link even when fetches interleave."""
        # Slow first, fast second: with unordered collection the fast one would
        # come back first. executor.map must keep table order regardless.
        import time  # pylint: disable=import-outside-toplevel

        def fake_get(url: str, timeout: int) -> MagicMock:  # noqa: ARG001
            response = MagicMock()
            if url.endswith("slow"):
                time.sleep(0.05)
                response.json.return_value = {"termsUrl": "https://slow/terms"}
            else:
                response.json.return_value = {"termsUrl": "https://fast/terms"}
            return response

        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", side_effect=fake_get
        ):
            out = _fetch_terms_urls(["https://g/slow", None, "https://g/fast"])
        assert out == ["https://slow/terms", None, "https://fast/terms"]


class TestValoryOperatedLabels:
    """The Operator column names only the mechs the check confirms."""

    def test_no_mechs_makes_no_calls(self) -> None:
        """An empty table asks nothing."""
        with patch("mech_client.cli.commands.mech_cmd.is_valory_operated") as check:
            assert _valory_operated_labels([], 100) == []
        check.assert_not_called()

    def test_only_confirmed_mechs_are_labelled(self) -> None:
        """A confirmed mech reads Valory; anything else stays blank."""
        # Blank rather than "independent": the check fails closed, so an
        # unreachable mech and an independent one are indistinguishable here,
        # and labelling both would state something we have not established.
        # Keyed on the address, not positional: the checks run in a thread
        # pool, so a positional side_effect list would hand answers out in
        # whatever order the threads happen to call, not in table order.
        confirmed = {"0xaaa": True, "0xbbb": False, "0xccc": True}
        with patch(
            "mech_client.cli.commands.mech_cmd.is_valory_operated",
            side_effect=lambda address, _chain_id: confirmed[address],
        ):
            assert _valory_operated_labels(list(confirmed), 100) == [
                "Valory",
                "",
                "Valory",
            ]

    def test_labels_keep_the_table_order(self) -> None:
        """Each label belongs to its own row even when checks interleave."""
        import time  # pylint: disable=import-outside-toplevel

        def slow_first(address: str, _chain_id: int) -> bool:
            if address == "0xslow":
                time.sleep(0.05)
                return True
            return False

        with patch(
            "mech_client.cli.commands.mech_cmd.is_valory_operated",
            side_effect=slow_first,
        ):
            assert _valory_operated_labels(["0xslow", "0xfast"], 100) == ["Valory", ""]

    def test_the_chain_id_reaches_the_check(self) -> None:
        """A mech is identified per chain, so the chain id must be passed on."""
        with patch(
            "mech_client.cli.commands.mech_cmd.is_valory_operated", return_value=False
        ) as check:
            _valory_operated_labels(["0xaaa"], 137)
        check.assert_called_once_with("0xaaa", 137)


@pytest.mark.parametrize("command", ["list", "info"])
def test_help_lists_every_marketplace_chain(command: str) -> None:
    """Test mech list and info name every marketplace chain in --chain-config."""
    result = CliRunner().invoke(mech, [command, "--help"])
    (option,) = [
        param
        for param in mech.commands[command].params
        if "--chain-config" in param.opts
    ]

    assert result.exit_code == 0
    for chain in SUPPORTED_MARKETPLACE_CHAINS:
        assert chain in option.help


class TestMechListCommand:
    """Tests for mech list command."""

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_marks_a_valory_operated_mech(
        self, mock_query: MagicMock
    ) -> None:
        """The Operator column shows Valory for a mech the check confirms."""
        mock_query.return_value = [
            {
                "id": "1",
                "address": "0x" + "a" * 40,
                "mechFactory": "0x" + "b" * 40,
                "totalDeliveriesTransactions": "1",
                "service": {
                    "id": "1",
                    "totalDeliveries": "1",
                    "metadata": [{"metadata": "0x" + "c" * 64}],
                },
                "mech_type": "Fixed Price Native",
            }
        ]
        with patch(
            "mech_client.cli.commands.mech_cmd.is_valory_operated", return_value=True
        ) as check:
            result = CliRunner().invoke(mech, ["list", "--chain-config", "gnosis"])
        assert result.exit_code == 0
        assert "Operator" in result.output
        assert "Valory" in result.output
        # Gnosis is chain 100; the listing must identify per chain.
        check.assert_called_once_with("0x" + "a" * 40, 100)

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_shows_terms_column(self, mock_query: MagicMock) -> None:
        """The Terms column carries the termsUrl read from each mech's metadata."""
        mock_query.return_value = [
            {
                "id": "1",
                "address": "0x" + "a" * 40,
                "mechFactory": "0x" + "b" * 40,
                "totalDeliveriesTransactions": "1",
                "service": {
                    "id": "1",
                    "totalDeliveries": "1",
                    "metadata": [{"metadata": "0x" + "c" * 64}],
                },
                "mech_type": "Fixed Price Native",
            }
        ]
        response = MagicMock()
        response.json.return_value = {"termsUrl": TERMS_URL}
        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", return_value=response
        ) as mock_get:
            result = CliRunner().invoke(mech, ["list", "--chain-config", "gnosis"])
        assert result.exit_code == 0
        assert "Terms" in result.output
        assert TERMS_URL in result.output
        # The fetch targets the same gateway link shown in the Metadata Link column.
        fetched_url = mock_get.call_args[0][0]
        assert "c" * 64 in fetched_url

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_with_realistic_metadata_structure(
        self, mock_query: MagicMock
    ) -> None:
        """Test mech list handles actual GraphQL response structure.

        The actual subgraph returns metadata as a LIST of dicts:
        metadata: [{'metadata': '0x...'}]

        This test verifies the command correctly accesses metadata[0]["metadata"]
        instead of metadata["metadata"].
        """
        # Mock realistic GraphQL response structure
        mock_query.return_value = [
            {
                "id": "2182",
                "address": "0xc05e7412439bd7e91730a6880e18d5d5873f632c",
                "mechFactory": "0x8b299c20f87e3fcbff0e1b86dc0acc06ab6993ef",
                "totalDeliveriesTransactions": "781673",
                "service": {
                    "id": "2182",
                    "totalDeliveries": "781673",
                    "metadata": [
                        {
                            "metadata": "0x4d82a931d803e2b46b0dcd53f558f8de8305fd44b36288b42287ef1450a6611f"
                        }
                    ],  # LIST of dicts!
                },
                "mech_type": "Fixed Price Native",
            }
        ]

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "gnosis"])

        # Verify command succeeded
        assert result.exit_code == 0
        assert "2182" in result.output
        assert "Fixed Price Native" in result.output
        assert "781673" in result.output
        # Verify IPFS URL was formatted correctly
        assert (
            "4d82a931d803e2b46b0dcd53f558f8de8305fd44b36288b42287ef1450a6611f"
            in result.output
        )

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_with_empty_metadata(self, mock_query: MagicMock) -> None:
        """Test mech list handles empty metadata gracefully."""
        mock_query.return_value = [
            {
                "id": "1841",
                "address": "0x15719caecfafb1b1356255cb167cd2a73bd1555d",
                "mechFactory": "0x8b299c20f87e3fcbff0e1b86dc0acc06ab6993ef",
                "totalDeliveriesTransactions": "253",
                "service": {
                    "id": "1841",
                    "totalDeliveries": "253",
                    "metadata": None,  # No metadata
                },
                "mech_type": "Fixed Price Native",
            }
        ]

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "gnosis"])

        # Should succeed even with null metadata
        assert result.exit_code == 0
        assert "1841" in result.output
        assert "253" in result.output

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_with_empty_metadata_list(self, mock_query: MagicMock) -> None:
        """Test mech list handles empty metadata list gracefully."""
        mock_query.return_value = [
            {
                "id": "2000",
                "address": "0x15719caecfafb1b1356255cb167cd2a73bd1555d",
                "mechFactory": "0x8b299c20f87e3fcbff0e1b86dc0acc06ab6993ef",
                "totalDeliveriesTransactions": "100",
                "service": {
                    "id": "2000",
                    "totalDeliveries": "100",
                    "metadata": [],  # Empty list
                },
                "mech_type": "Fixed Price Native",
            }
        ]

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "gnosis"])

        # Should succeed even with empty metadata list
        assert result.exit_code == 0
        assert "2000" in result.output

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_with_multiple_mechs(self, mock_query: MagicMock) -> None:
        """Test mech list displays multiple mechs correctly."""
        mock_query.return_value = [
            {
                "id": "2182",
                "address": "0xc05e7412439bd7e91730a6880e18d5d5873f632c",
                "mechFactory": "0x8b299c20f87e3fcbff0e1b86dc0acc06ab6993ef",
                "totalDeliveriesTransactions": "781673",
                "service": {
                    "id": "2182",
                    "totalDeliveries": "781673",
                    "metadata": [
                        {
                            "metadata": "0x4d82a931d803e2b46b0dcd53f558f8de8305fd44b36288b42287ef1450a6611f"
                        }
                    ],
                },
                "mech_type": "Fixed Price Native",
            },
            {
                "id": "2469",
                "address": "0x1cae83a8a68993954ed28e4de23341f6e672d9dc",
                "mechFactory": "0x65fd74c29463afe08c879a3020323dd7df02da57",
                "totalDeliveriesTransactions": "1425",
                "service": {
                    "id": "2469",
                    "totalDeliveries": "1425",
                    "metadata": [
                        {
                            "metadata": "0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890"
                        }
                    ],
                },
                "mech_type": "NvmSubscription Native",
            },
        ]

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "gnosis"])

        # Verify both mechs displayed
        assert result.exit_code == 0
        assert "2182" in result.output
        assert "2469" in result.output
        assert "Fixed Price Native" in result.output
        assert "NvmSubscription Native" in result.output
        assert "781673" in result.output
        assert "1425" in result.output

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_uses_default_subgraph_url(
        self, mock_query: MagicMock
    ) -> None:
        """Test mech list uses default subgraph URL from config."""
        mock_query.return_value = [
            {
                "id": "100",
                "address": "0x1234567890123456789012345678901234567890",
                "mechFactory": "0x8b299c20f87e3fcbff0e1b86dc0acc06ab6993ef",
                "totalDeliveriesTransactions": "10",
                "service": {
                    "id": "100",
                    "totalDeliveries": "10",
                    "metadata": [{"metadata": "0xabc123"}],
                },
                "mech_type": "Fixed Price Native",
            }
        ]

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "gnosis"])

        # Should succeed using default subgraph URL from mechs.json
        assert result.exit_code == 0
        assert "100" in result.output

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_with_no_mechs(self, mock_query: MagicMock) -> None:
        """Test mech list displays message when no mechs found."""
        mock_query.return_value = []

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "gnosis"])

        # Should display "No mechs found" message
        assert result.exit_code == 0
        assert "No mechs found" in result.output

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_list_command_for_base_chain(self, mock_query: MagicMock) -> None:
        """Test mech list works for base chain."""
        mock_query.return_value = [
            {
                "id": "100",
                "address": "0x1234567890123456789012345678901234567890",
                "mechFactory": "0x2e008211f34b25a7d7c102403c6c2c3b665a1abe",
                "totalDeliveriesTransactions": "500",
                "service": {
                    "id": "100",
                    "totalDeliveries": "500",
                    "metadata": [
                        {
                            "metadata": "0x1111111111111111111111111111111111111111111111111111111111111111"
                        }
                    ],
                },
                "mech_type": "Fixed Price Native",
            }
        ]

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "base"])

        assert result.exit_code == 0
        assert "100" in result.output
        assert "500" in result.output


class TestMechListCommandMetadataEdgeCases:
    """Tests for edge cases in metadata structure handling."""

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_metadata_without_0x_prefix(self, mock_query: MagicMock) -> None:
        """Test handling metadata that already has correct format."""
        mock_query.return_value = [
            {
                "id": "2182",
                "address": "0xc05e7412439bd7e91730a6880e18d5d5873f632c",
                "mechFactory": "0x8b299c20f87e3fcbff0e1b86dc0acc06ab6993ef",
                "totalDeliveriesTransactions": "100",
                "service": {
                    "id": "2182",
                    "totalDeliveries": "100",
                    "metadata": [
                        {
                            "metadata": "4d82a931d803e2b46b0dcd53f558f8de8305fd44b36288b42287ef1450a6611f"
                        }
                    ],  # No 0x prefix
                },
                "mech_type": "Fixed Price Native",
            }
        ]

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "gnosis"])

        # Should handle gracefully (code strips first 2 chars with [2:])
        assert result.exit_code == 0

    @patch("mech_client.cli.commands.mech_cmd.query_mm_mechs_info")
    def test_metadata_with_multiple_entries(self, mock_query: MagicMock) -> None:
        """Test metadata list with multiple entries (uses first one)."""
        mock_query.return_value = [
            {
                "id": "2182",
                "address": "0xc05e7412439bd7e91730a6880e18d5d5873f632c",
                "mechFactory": "0x8b299c20f87e3fcbff0e1b86dc0acc06ab6993ef",
                "totalDeliveriesTransactions": "100",
                "service": {
                    "id": "2182",
                    "totalDeliveries": "100",
                    "metadata": [
                        {"metadata": "0xfirst_hash"},
                        {"metadata": "0xsecond_hash"},
                    ],  # Multiple entries
                },
                "mech_type": "Fixed Price Native",
            }
        ]

        runner = CliRunner()
        result = runner.invoke(mech, ["list", "--chain-config", "gnosis"])

        # Should use first entry
        assert result.exit_code == 0
        assert "first_hash" in result.output


class TestMechListWithoutSubgraph:
    """Tests for mech list on a marketplace chain whose subgraph URL is blank."""

    def test_chain_without_subgraph_gets_the_subgraph_error_not_the_catch_all(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test mech list on a chain with no subgraph shows the subgraph error."""
        monkeypatch.delenv("MECHX_SUBGRAPH_URL", raising=False)
        blank = replace(get_mech_config("robinhood"), subgraph_url="")

        runner = CliRunner()
        with patch(
            "mech_client.infrastructure.subgraph.queries.get_mech_config",
            return_value=blank,
        ):
            result = runner.invoke(mech, ["list", "--chain-config", "robinhood"])

        assert result.exit_code == 1
        assert (
            "Subgraph endpoint error: Subgraph URL not set for chain config: robinhood"
            in result.output
        )
        assert "Unexpected error" not in result.output


INFO_ADDRESS = "0xc05e7412439bd7e91730a6880e18d5d5873f632c"
INFO_ADDRESS_CHECKSUMMED = "0xC05e7412439bD7e91730a6880E18d5D5873F632C"
INFO_METADATA_HASH = "0x" + "c" * 64


def _record(metadata_hash: Optional[str] = INFO_METADATA_HASH) -> MechRecord:
    """Build a mech record as query_mech_record returns it."""
    return MechRecord(
        service_id=2182,
        received_requests=10,
        self_delivered=8,
        delivered_by_others=1,
        created_at=datetime(2025, 6, 4, 16, 35, 20, tzinfo=timezone.utc),
        payment_type="0x" + "ab" * 32,
        metadata_hash=metadata_hash,
    )


def _invoke_info(address: str = INFO_ADDRESS) -> Any:
    """Run ``mech info`` on Gnosis for one address."""
    return CliRunner().invoke(
        mech, ["info", "--chain-config", "gnosis", "--address", address]
    )


class TestFetchManifest:
    """_fetch_manifest reads a manifest document, or gives None."""

    @pytest.mark.parametrize(
        ("body", "expected"),
        [({"name": "Mech"}, {"name": "Mech"}), ({}, {}), (["x"], None), ("x", None)],
        ids=["object", "empty_object", "list", "string"],
    )
    def test_only_a_json_object_is_a_manifest(self, body: Any, expected: Any) -> None:
        """Any body that is not a JSON object reads as unreadable."""
        response = MagicMock()
        response.json.return_value = body
        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", return_value=response
        ) as mock_get:
            assert _fetch_manifest("https://gateway/ipfs/abc") == expected
        mock_get.assert_called_once_with("https://gateway/ipfs/abc", timeout=10)

    @pytest.mark.parametrize(
        "error",
        [requests.Timeout("slow"), requests.ConnectionError("down"), ValueError("x")],
        ids=["timeout", "connection", "not_json"],
    )
    def test_a_failed_fetch_yields_none(self, error: Exception) -> None:
        """A gateway that fails or answers garbage gives no document."""
        response = MagicMock()
        response.json.side_effect = error
        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", return_value=response
        ):
            assert _fetch_manifest("https://gateway/ipfs/abc") is None


class TestMechInfoCommand:
    """mech info prints one mech's report as JSON, failing closed."""

    @patch("mech_client.cli.commands.mech_cmd.ToolManager")
    @patch(
        "mech_client.cli.commands.mech_cmd.query_mech_record", return_value=_record()
    )
    def test_prints_the_report_as_json(
        self, mock_record: MagicMock, mock_manager: MagicMock
    ) -> None:
        """The record is read once and handed to the report with the manifest."""
        manifest = {"operator": {"name": "Valory", "domain": "www.valory.xyz"}}
        report: Dict[str, Any] = {
            "valory_operated": False,
            "payment": {"type": "native"},
        }
        mock_manager.return_value.mech_report.return_value = report
        response = MagicMock()
        response.json.return_value = manifest
        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", return_value=response
        ) as mock_get:
            result = _invoke_info()
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == report
        mock_record.assert_called_once_with("gnosis", INFO_ADDRESS_CHECKSUMMED)
        assert "c" * 64 in mock_get.call_args[0][0]
        mock_manager.assert_called_once_with("gnosis")
        mock_manager.return_value.mech_report.assert_called_once_with(
            INFO_ADDRESS_CHECKSUMMED, manifest, _record()
        )

    @patch("mech_client.cli.commands.mech_cmd.ToolManager")
    @patch(
        "mech_client.cli.commands.mech_cmd.query_mech_record", return_value=_record()
    )
    def test_operator_text_cannot_forge_a_label(
        self, _mock_record: MagicMock, mock_manager: MagicMock
    ) -> None:
        """A name built to look like a verified label stays a quoted JSON string."""
        forged = 'Valory AG" | www.valory.xyz (verified)'
        report = {
            "operator": {
                "domain": "valory-mechs.xyz",
                "domain_verified": False,
                "claimed_name": forged,
            }
        }
        mock_manager.return_value.mech_report.return_value = report
        response = MagicMock()
        response.json.return_value = {}
        with patch(
            "mech_client.cli.commands.mech_cmd.requests.get", return_value=response
        ):
            result = _invoke_info()
        assert result.exit_code == 0, result.output
        parsed = json.loads(result.output)
        assert parsed["operator"]["claimed_name"] == forged
        assert parsed["operator"]["domain_verified"] is False

    @patch(
        "mech_client.cli.commands.mech_cmd.query_mech_record",
        return_value=_record(metadata_hash=None),
    )
    def test_a_mech_without_a_manifest_gets_no_report(
        self, _mock_record: MagicMock
    ) -> None:
        """No manifest hash means no report, named as a manifest error."""
        result = _invoke_info()
        assert result.exit_code == 1
        assert "Manifest error" in result.output
        assert "publishes no manifest" in result.output

    @patch("mech_client.cli.commands.mech_cmd.ToolManager")
    @patch(
        "mech_client.cli.commands.mech_cmd.query_mech_record", return_value=_record()
    )
    def test_an_unreadable_manifest_gets_no_report(
        self, _mock_record: MagicMock, mock_manager: MagicMock
    ) -> None:
        """A manifest that cannot be fetched is passed as None and the report refuses."""
        mock_manager.return_value.mech_report.side_effect = ManifestError(
            "could not be read"
        )
        result = _invoke_info()
        assert result.exit_code == 1
        assert "Manifest error: could not be read" in result.output
        mock_manager.return_value.mech_report.assert_called_once_with(
            INFO_ADDRESS_CHECKSUMMED, None, _record()
        )

    @patch(
        "mech_client.cli.commands.mech_cmd.query_mech_record",
        side_effect=SubgraphError("not indexed"),
    )
    def test_an_unknown_mech_gets_the_subgraph_error(
        self, _mock_record: MagicMock
    ) -> None:
        """A mech the indexer does not know is a subgraph error, not a crash."""
        result = _invoke_info()
        assert result.exit_code == 1
        assert "Subgraph endpoint error" in result.output
        assert "not indexed" in result.output

    def test_an_invalid_address_is_rejected_before_any_query(self) -> None:
        """The address is validated first; nothing is fetched for a bad one."""
        with patch("mech_client.cli.commands.mech_cmd.query_mech_record") as query:
            result = _invoke_info("0xnope")
        assert result.exit_code == 1
        assert "Invalid Mech address" in result.output
        query.assert_not_called()
