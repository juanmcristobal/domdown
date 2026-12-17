"""Version and typing for DomDown's experimental structured document format."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

SCHEMA_VERSION = 2
SUPPORTED_SCHEMA_VERSIONS = frozenset({1, SCHEMA_VERSION})
SEMANTIC_SCHEMA_VERSION = 6


class StructuredDocument(TypedDict):
    schema_version: Literal[2]
    metadata: dict[str, Any]
    blocks: list[dict[str, Any]]
    warnings: list[str]
    limitations: list[str]
