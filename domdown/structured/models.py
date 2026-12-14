"""Version and typing for DomDown's experimental structured document format."""

from __future__ import annotations

from typing import Any, TypedDict

SCHEMA_VERSION = 1


class StructuredDocument(TypedDict):
    schema_version: int
    metadata: dict[str, Any]
    blocks: list[dict[str, Any]]
    warnings: list[str]
    limitations: list[str]
