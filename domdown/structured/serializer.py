"""Convert prepared pipeline context into the versioned JSON-compatible shape."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from .._core import PipelineContext
from .extractor import extract_blocks
from .models import SCHEMA_VERSION, StructuredDocument


def serialize_context(context: PipelineContext) -> StructuredDocument:
    metadata = asdict(context.metadata) if context.metadata is not None else {}
    metadata = {key: _json_value(value) for key, value in metadata.items() if value not in (None, "", (), [])}
    limitations = list(context.reproducibility_limitations)
    if context.extraction_criteria is not None:
        limitations.extend(context.extraction_criteria.limitations)
    return {
        "schema_version": SCHEMA_VERSION,
        "metadata": metadata,
        "blocks": extract_blocks(context.document) if context.document is not None else [],
        "warnings": list(dict.fromkeys(context.warnings)),
        "limitations": list(dict.fromkeys(limitations)),
    }


def _json_value(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return value
