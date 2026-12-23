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

"""Tool data models."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ToolInfo:
    """Information about a single tool.

    Attributes:
        tool_name: Name of the tool (e.g., "openai-gpt-4")
        unique_identifier: Unique ID for the tool (service_id-tool_name)
    """

    tool_name: str
    unique_identifier: str


@dataclass
class ToolsForMarketplaceMech:
    """Collection of tools for a marketplace mech.

    Attributes:
        service_id: Olas service ID for the mech
        tools: List of tool information
    """

    service_id: int
    tools: List[ToolInfo]


@dataclass
class ToolSchema:
    """Tool input/output schema.

    Attributes:
        name: Tool name
        description: Tool description
        input_schema: Input field definitions
        output_schema: Output field definitions
    """

    name: str
    description: str
    input_schema: Dict[str, Any]
    output_schema: Dict[str, Any]


@dataclass(frozen=True)
class MetadataRead:
    """A service-metadata read: exactly one of the document or why it failed.

    The cause travels with the result because the failures it separates need
    opposite responses: a gateway that timed out may answer on the next call,
    while a mech that never published metadata never will.

    Attributes:
        document: The parsed metadata document, or None if unreadable
        error: Why the document could not be read, or None if it was read
        service_id: The service the read was made for, as
            ``ToolManager.read_tools_metadata`` sets it; None when unknown
        uri: The metadata URI read from the chain, when one was read
    """

    document: Optional[Dict[str, Any]]
    error: Optional[str]
    # provenance, left out of equality so two reads of one document still compare equal
    service_id: Optional[int] = field(default=None, compare=False)
    uri: Optional[str] = field(default=None, compare=False)

    def __post_init__(self) -> None:
        """Refuse a read with both a document and an error, or neither.

        :raises ValueError: Unless exactly one of them is set
        """
        if (self.document is None) == (self.error is None):
            raise ValueError("a MetadataRead has exactly one of document or error")

    @classmethod
    def ok(
        cls,
        document: Dict[str, Any],
        service_id: Optional[int] = None,
        uri: Optional[str] = None,
    ) -> "MetadataRead":
        """
        Build a successful read.

        :param document: The parsed metadata document
        :param service_id: The service the read was made for
        :param uri: The metadata URI the document was read from
        :return: The read
        """
        return cls(document, None, service_id, uri)

    @classmethod
    def failed(
        cls,
        error: str,
        service_id: Optional[int] = None,
        uri: Optional[str] = None,
    ) -> "MetadataRead":
        """
        Build a failed read.

        :param error: Why the document could not be read
        :param service_id: The service the read was made for
        :param uri: The metadata URI, if it was read before the failure
        :return: The read
        """
        return cls(None, error, service_id, uri)
