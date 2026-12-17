"""Experimental compact semantic document projection."""

from __future__ import annotations

import copy
import html as html_lib
import re
import shlex
from collections.abc import Mapping
from contextvars import ContextVar
from typing import Any

from .addressing import address_semantic_document
from .models import SEMANTIC_SCHEMA_VERSION, SUPPORTED_SCHEMA_VERSIONS
from .sentencex_adapter import (
    SentenceSegmentationError,
    ensure_sentencex_available,
    normalize_language,
    sentence_ranges,
)
from .tokenization import Tokenizer, add_token_counts
from .traversal import LogicalBlock, iter_logical_blocks, logical_text

_ANNOTATED_INLINE_TYPES = {
    "link": "link",
    "inline_code": "inline_code",
    "strong": "strong",
    "emphasis": "emphasis",
    "deleted": "deleted",
    "inserted": "inserted",
    "small": "small",
    "subscript": "subscript",
    "superscript": "superscript",
    "unknown": "inline_unknown",
    "break": "hard_break",
    "image": "image",
}
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]<>])")
_TEXT_FORMAT: ContextVar[str] = ContextVar("domdown_semantic_text_format", default="markdown")
_PRESENTATIONAL_INLINE_TAGS = {"span"}
_SEMANTIC_INLINE_ATTRIBUTES = {
    "id",
    "href",
    "title",
    "aria-label",
    "aria-labelledby",
    "aria-describedby",
    "lang",
    "dir",
    "role",
}
_PRESENTATION_ROLES = {"presentation", "none"}
_READING_TIME_RE = re.compile(r"\b\d+\s*(?:min|minutes?)\s+read\b", re.I)
_SHEBANG_RE = re.compile(r"^\s*#!\s*(.*?)\s*$")
_FILENAME_COMMENT_RE = re.compile(r"^\s*(?:#|//|/\*)\s*[^\s]+\.(py|pyw|sh|bash|js|mjs|cjs|ts|rb|pl)\b", re.I)
_CODE_FILENAME_LANGUAGES = {
    "py": "python",
    "pyw": "python",
    "sh": "bash",
    "bash": "bash",
    "js": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "ts": "typescript",
    "rb": "ruby",
    "pl": "perl",
}
_MATHML_ATTRIBUTES = {
    "accent",
    "accentunder",
    "alttext",
    "bevelled",
    "columnalign",
    "columnspan",
    "display",
    "displaystyle",
    "encoding",
    "fence",
    "height",
    "id",
    "linethickness",
    "lspace",
    "mathvariant",
    "movablelimits",
    "namespace",
    "rowalign",
    "rowspan",
    "rspace",
    "scriptlevel",
    "separator",
    "stretchy",
    "width",
    "xmlns",
}


def structured_to_semantic_json(
    document: Mapping[str, Any],
    *,
    language: str | None = None,
    segment_sentences: bool = True,
    detailed: bool = False,
    document_id: str | None = None,
    tokenizer: Tokenizer | None = None,
    tokenizer_name: str | None = None,
    text_format: str = "plain",
) -> dict[str, Any]:
    if not isinstance(text_format, str) or text_format not in {"plain", "markdown"}:
        raise ValueError("text_format must be 'plain' or 'markdown'")
    if detailed and text_format == "markdown":
        raise ValueError("text_format='markdown' is available only for compact semantic documents")
    token = _TEXT_FORMAT.set(text_format)
    try:
        return _structured_to_semantic_json(
            document,
            language=language,
            segment_sentences=segment_sentences,
            detailed=detailed,
            document_id=document_id,
            tokenizer=tokenizer,
            tokenizer_name=tokenizer_name,
            text_format=text_format,
        )
    finally:
        _TEXT_FORMAT.reset(token)


def _structured_to_semantic_json(
    document: Mapping[str, Any],
    *,
    language: str | None = None,
    segment_sentences: bool = True,
    detailed: bool = False,
    document_id: str | None = None,
    tokenizer: Tokenizer | None = None,
    tokenizer_name: str | None = None,
    text_format: str,
) -> dict[str, Any]:
    """Project a structured document into compact, render-ready semantic JSON.

    ``detailed=True`` retains the former offset-and-annotation schema (version 1)
    for consumers migrating from the initial experimental representation.
    """
    if not isinstance(document, Mapping) or not isinstance(document.get("blocks"), (list, tuple)):
        raise TypeError("document must be a structured document mapping with a blocks list")
    structured_version = document.get("schema_version")
    if structured_version is not None and (
        type(structured_version) is not int or structured_version not in SUPPORTED_SCHEMA_VERSIONS
    ):
        raise ValueError(f"Unsupported structured schema_version: {structured_version}")
    if not isinstance(segment_sentences, bool) or not isinstance(detailed, bool):
        raise TypeError("segment_sentences and detailed must be bool values")
    if tokenizer is None and tokenizer_name is not None:
        raise ValueError("tokenizer_name requires a tokenizer")
    if tokenizer is not None and detailed:
        raise ValueError("tokenization is available only for compact semantic documents")
    if document_id is not None and (not isinstance(document_id, str) or not document_id.strip()):
        raise ValueError("document_id must be a non-empty string when provided")
    if detailed:
        if document_id is not None:
            raise ValueError(
                f"document_id is supported by semantic schema v{SEMANTIC_SCHEMA_VERSION}; "
                "detailed=True returns schema v1"
            )
        detailed_result = _detailed_projection(document, language=language, segment_sentences=segment_sentences)
        detailed_result["text_format"] = text_format
        return detailed_result

    metadata = copy.deepcopy(document.get("metadata", {}))
    if not isinstance(metadata, dict):
        metadata = {}
    requested_language = language if language is not None else metadata.get("language")
    effective_language: str | None = None
    limitations = list(document.get("limitations", ()))
    warnings = list(document.get("warnings", ()))
    if segment_sentences:
        try:
            effective_language, source = normalize_language(requested_language)
            ensure_sentencex_available()
            if source == "fallback":
                limitations.append("Document language is missing; SentenceX used the deterministic English fallback.")
        except ValueError as exc:
            limitations.append(str(exc))
        # Dependency/import errors are intentionally explicit: no false claim of segmentation.
    blocks: list[dict[str, Any]] = []
    logical_blocks = list(iter_logical_blocks(document))
    for logical_index, logical in enumerate(logical_blocks):
        block = logical.block
        kind = logical.type
        if kind == "text":
            _migrate_block_metadata(block, metadata)
        if _semantic_exclusion_reason(
            block,
            [item.block for item in logical_blocks[logical_index + 1 : logical_index + 5]],
            [item.block for item in logical_blocks[max(0, logical_index - 12) : logical_index]],
        ):
            continue
        credit = _image_credit_text(block) if kind == "text" else None
        if credit is not None:
            if blocks and blocks[-1].get("type") == "image":
                blocks[-1]["credit"] = credit
            else:
                blocks.append({"type": "credit", "text": credit})
            continue
        if kind == "text":
            blocks.append(_compact_paragraph(logical, effective_language, segment_sentences, warnings))
        elif kind in {"heading", "caption"}:
            text = logical_text(block) or ""
            annotations = _compact_inline_annotations(block, text, warnings, logical.index)
            rendered = _render_range(
                text,
                annotations,
                0,
                len(text),
                warnings,
            )
            item = {"type": kind, "text": rendered}
            item["_logical_text"] = text
            item["_inline_annotations"] = annotations
            item["_inline_links"] = _link_records(text, annotations)
            if kind == "heading":
                item["level"] = block.get("level")
            blocks.append(item)
        elif kind == "preformatted":
            code_language = _classify_preformatted_code(block)
            item = {"type": "code" if code_language is not None else "preformatted", "text": block.get("text", "")}
            if code_language:
                item["language"] = code_language
            if block.get("links"):
                item["links"] = copy.deepcopy(block["links"])
            blocks.append(item)
        else:
            compact = _compact_atomic(block, warnings)
            if isinstance(compact, list):
                blocks.extend(compact)
            elif compact is not None:
                blocks.append(compact)
    if segment_sentences and effective_language:
        _segment_additional_text(blocks, effective_language, warnings)
    result: dict[str, Any] = {
        "schema_version": SEMANTIC_SCHEMA_VERSION,
        "format": "semantic",
        "text_format": text_format,
        "metadata": metadata,
        "blocks": blocks,
    }
    if warnings:
        result["warnings"] = list(dict.fromkeys(warnings))
    if limitations:
        result["limitations"] = list(dict.fromkeys(limitations))
    addressed = address_semantic_document(result, document_id=document_id)
    if tokenizer is not None:
        add_token_counts(addressed, tokenizer, tokenizer_name=tokenizer_name)
    return addressed


def _compact_paragraph(
    logical: LogicalBlock, language: str | None, enabled: bool, warnings: list[str]
) -> dict[str, Any]:
    block = logical.block
    text = logical_text(block) or ""
    annotations = _compact_inline_annotations(block, text, warnings, logical.index)
    if _is_reading_time_category_metadata(block):
        # Prepared DOM can merge this UI capsule into one text-flow node.
        # Preserve its visible content, but keep metadata out of the narrative
        # iterator and do not send it through SentenceX.
        return {
            "type": "paragraph",
            "text": _render_range(text, annotations, 0, len(text), warnings),
            "_logical_text": text,
            "_inline_hash_data": _inline_hash_data(annotations),
            "_inline_annotations": annotations,
            "_inline_links": _link_records(text, annotations),
            "_sentence_attempted": bool(enabled and language),
            "_role": "complement",
        }
    sentence_spans: list[dict[str, int]] = []
    segmented = False
    if enabled and language:
        try:
            links = [(a["start"], a["end"]) for a in annotations if a["type"] == "link"]
            code = [(a["start"], a["end"]) for a in annotations if a["type"] in {"inline_code", "math"}]
            sentence_spans = sentence_ranges(
                text,
                language,
                links,
                code,
                split_multi_sentence_quotes=True,
            )
            segmented = bool(sentence_spans)
        except (SentenceSegmentationError, Exception) as exc:
            warnings.append(
                f"Paragraph {logical.index + 1}: sentence segmentation unavailable; complete text retained ({type(exc).__name__})."
            )
    if not segmented:
        annotations = _compact_inline_annotations(block, text, warnings, logical.index)
        rendered = _render_range(text, annotations, 0, len(text), warnings)
        return {
            "type": "paragraph",
            "text": rendered,
            "_logical_text": text,
            "_inline_hash_data": _inline_hash_data(annotations),
            "_inline_annotations": annotations,
            "_inline_links": _link_records(text, annotations),
            "_sentence_attempted": bool(enabled and language),
        }
    sentences = [
        _render_range(text, annotations, span["start"], span["end"], warnings)
        for span in sentence_spans
        if span["end"] > span["start"]
    ]
    if not sentences:
        annotations = _compact_inline_annotations(block, text, warnings, logical.index)
        return {
            "type": "paragraph",
            "text": _render_range(text, annotations, 0, len(text), warnings),
            "_logical_text": text,
            "_inline_hash_data": _inline_hash_data(annotations),
            "_inline_annotations": annotations,
            "_inline_links": _link_records(text, annotations),
            "_sentence_attempted": bool(enabled and language),
        }
    return {
        "type": "paragraph",
        "sentences": sentences,
        "_logical_text": text,
        "_sentence_plain_texts": [
            text[span["start"] : span["end"]] for span in sentence_spans if span["end"] > span["start"]
        ],
        "_inline_hash_data": _inline_hash_data(annotations),
        "_inline_annotations": annotations,
        "_inline_links": _link_records(text, annotations, sentence_spans),
        "_sentence_attempted": bool(enabled and language),
    }


def _inline_hash_data(annotations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    meaningful = {"type", "start", "end", "href", "title", "tag", "attributes", "format", "text"}
    return [
        {key: copy.deepcopy(value) for key, value in annotation.items() if key in meaningful}
        for annotation in annotations
    ]


def _link_records(
    text: str,
    annotations: list[dict[str, Any]],
    sentence_spans: list[dict[str, int]] | None = None,
) -> list[dict[str, Any]]:
    records = []
    for annotation in annotations:
        if annotation.get("type") != "link" or not annotation.get("href"):
            continue
        start, end = int(annotation["start"]), int(annotation["end"])
        record: dict[str, Any] = {
            "start": start,
            "end": end,
            "text": text[start:end],
            "href": annotation["href"],
        }
        sentence_positions = [
            index
            for index, span in enumerate(sentence_spans or (), 1)
            if (start < span["end"] and end > span["start"]) or (start == end and span["start"] <= start <= span["end"])
        ]
        if len(sentence_positions) == 1:
            record["sentence_position"] = sentence_positions[0]
        elif sentence_positions:
            record["sentence_positions"] = sentence_positions
        records.append(record)
    return records


def _segment_additional_text(blocks: list[dict[str, Any]], language: str, warnings: list[str]) -> None:
    """Store SentenceX boundaries for suitable non-paragraph prose units."""

    def segment(
        block: dict[str, Any],
        text_field: str,
        sentence_field: str,
        plain_field: str,
        spans_field: str,
    ) -> None:
        if sentence_field in block:
            return
        plain = block.get("_logical_text")
        if not isinstance(plain, str):
            plain = block.get(text_field)
        if not isinstance(plain, str) or not plain.strip():
            return
        annotations = block.get("_inline_annotations", [])
        annotations = annotations if isinstance(annotations, list) else []
        links = [(a["start"], a["end"]) for a in annotations if a.get("type") == "link"]
        code = [(a["start"], a["end"]) for a in annotations if a.get("type") in {"inline_code", "math"}]
        try:
            spans = sentence_ranges(plain, language, links, code, split_multi_sentence_quotes=True)
        except Exception as exc:
            warnings.append(
                f"{block.get('type', 'text')} block sentence segmentation unavailable; complete text retained ({type(exc).__name__})."
            )
            return
        # A single returned range does not add useful sentence granularity to
        # a fragment, label, identifier, or ordinary one-sentence unit.
        if len(spans) < 2:
            return
        block[sentence_field] = [
            _render_range(plain, annotations, span["start"], span["end"], warnings) for span in spans
        ]
        block[plain_field] = [plain[span["start"] : span["end"]] for span in spans]
        block[spans_field] = spans
        if isinstance(block.get("_inline_links"), list):
            block["_inline_links"] = _link_records(plain, annotations, spans)

    def visit(value: Any) -> None:
        if isinstance(value, list):
            for child in value:
                visit(child)
            return
        if not isinstance(value, dict):
            return
        kind = value.get("type")
        if kind == "paragraph" and "sentences" not in value and not value.get("_sentence_attempted"):
            segment(value, "text", "sentences", "_sentence_plain_texts", "_sentence_ranges")
        elif kind == "list":
            for item in value.get("items", []):
                if not isinstance(item, dict):
                    continue
                if isinstance(item.get("text"), str):
                    segment(item, "text", "sentences", "_sentence_plain_texts", "_sentence_ranges")
                visit(item.get("blocks", []))
        elif kind in {"quote", "caption"}:
            segment(value, "text", "sentences", "_sentence_plain_texts", "_sentence_ranges")
            visit(value.get("blocks", []))
        elif kind == "image":
            segment(value, "alt", "alt_sentences", "_alt_sentence_plain_texts", "alt_sentence_spans")
            segment(value, "title", "title_sentences", "_title_sentence_plain_texts", "title_sentence_spans")
            segment(value, "caption", "caption_sentences", "_caption_sentence_plain_texts", "caption_sentence_spans")
        elif kind == "table":
            segment(value, "caption", "caption_sentences", "_caption_sentence_plain_texts", "caption_sentence_spans")
        elif kind == "unknown":
            content = value.get("content", [])
            if isinstance(content, list):
                for child in content:
                    if isinstance(child, dict) and child.get("type") in {"paragraph", "caption"}:
                        visit(child)
        elif kind not in {"table", "table_header", "table_cell", "code", "preformatted", "math", "heading", "link"}:
            visit(value.get("blocks", []))

    visit(blocks)


_READING_TIME = re.compile(r"^\d+\s+(?:min|mins|minute|minutes)\s+read$", re.IGNORECASE)


def _is_reading_time_category_metadata(block: Mapping[str, Any]) -> bool:
    """Detect a reading-time span structurally paired with category links."""
    content = block.get("content")
    if not isinstance(content, (list, tuple)):
        return False
    time_positions = [
        index
        for index, child in enumerate(content)
        if (isinstance(child, str) and _READING_TIME.fullmatch(child.strip()))
        or (
            isinstance(child, Mapping)
            and child.get("type") == "unknown"
            and str(child.get("tag", "")).lower() == "span"
            and _READING_TIME.fullmatch(_mathml_plain_text(child).strip())
        )
    ]
    if not time_positions:
        return False

    def contains_link(value: Any) -> bool:
        if isinstance(value, Mapping):
            return value.get("type") == "link" or any(contains_link(child) for child in value.values())
        if isinstance(value, (list, tuple)):
            return any(contains_link(child) for child in value)
        return False

    return any(
        abs(index - time_position) == 1 and contains_link(child)
        for time_position in time_positions
        for index, child in enumerate(content)
    )


def _compact_atomic(block: Mapping[str, Any], warnings: list[str]) -> dict[str, Any] | list[Any] | None:
    kind = block.get("type", "unknown")
    if kind == "list":
        return _compact_list(block, warnings)
    if kind == "table":
        simple = _compact_table(block, warnings)
        return simple if simple is not None else _compact_complex_table(block, warnings)
    if kind == "quote":
        parts = block.get("blocks", [])
        texts = [_plain_block(item, warnings) for item in parts]
        if all(text is not None for text in texts) and len(parts) == 1:
            plain_parts: list[str] = []
            annotations: list[dict[str, Any]] = []
            for part in parts:
                plain = logical_text(part) or ""
                part_annotations = _compact_inline_annotations(part, plain, warnings, 0)
                offset = sum(len(value) + 2 for value in plain_parts)
                for annotation in part_annotations:
                    shifted = dict(annotation)
                    shifted["start"] += offset
                    shifted["end"] += offset
                    annotations.append(shifted)
                plain_parts.append(plain)
            logical = "\n\n".join(plain_parts)
            return {
                "type": "quote",
                "text": "\n\n".join(texts),
                "_logical_text": logical,
                "_inline_annotations": annotations,
                "_inline_links": _link_records(logical, annotations),
            }
        if all(text is not None for text in texts):
            return {
                "type": "quote",
                "blocks": _compact_embedded_sequence(parts, warnings),
            }
        return {
            "type": "quote",
            "blocks": _compact_embedded_sequence(parts, warnings),
        }
    if kind == "unknown":
        tag = str(block.get("tag", "")).lower()
        if tag == "hr":
            return {"type": "divider"}
        if tag == "math":
            return _compact_math(block)
        if tag == "nav":
            toc = _compact_toc(block, warnings)
            if toc is not None:
                return toc
            if _is_toc_placeholder(block):
                return None
        if tag == "a":
            return _compact_link(block, warnings)
        if tag == "audio":
            return _compact_audio(block, warnings)
        if _is_transparent_wrapper(block):
            return _compact_embedded_sequence(block.get("content", []), warnings)
        return _compact_unknown(block, warnings)
    if kind == "image":
        # Responsive candidates and dimensions remain in high-fidelity JSON.
        result = {
            key: copy.deepcopy(block[key]) for key in ("type", "src", "src_omitted", "alt", "title") if key in block
        }
        if block.get("link_href"):
            result["link"] = copy.deepcopy(block["link_href"])
        if block.get("caption"):
            caption_content = block["caption"]
            result["caption"] = _plain_block({"type": "caption", "content": caption_content}, warnings)
            result["_caption_sentence_plain_texts"] = copy.deepcopy(block.get("_caption_sentence_plain_texts", []))
            if block.get("caption_sentence_spans"):
                result["caption_sentences"] = copy.deepcopy(block["caption_sentence_spans"])
        return result
    if kind == "break":
        return {"type": "hard_break"}
    if kind == "link":
        return _compact_link(block, warnings)
    return {"type": "unknown", "content": copy.deepcopy(dict(block))}


def _compact_list(block: Mapping[str, Any], warnings: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "type": "list",
        "ordered": bool(block.get("ordered")),
        "items": [],
    }
    if block.get("start") not in (None, 1):
        result["start"] = block["start"]
    for item in block.get("items", []):
        item_blocks = item.get("blocks", []) if isinstance(item, Mapping) else []
        compacted = []
        for child in item_blocks:
            value = (
                _compact_atomic(child, warnings)
                if child.get("type") != "text"
                else _compact_paragraph(LogicalBlock(0, child), None, False, warnings)
            )
            if isinstance(value, list):
                compacted.extend(value)
            elif value is not None:
                compacted.append(value)
        if len(compacted) == 1 and compacted[0].get("type") == "paragraph":
            paragraph = compacted[0]
            result["items"].append(
                {
                    "type": "list_item",
                    "text": paragraph.get("text", " ".join(paragraph.get("sentences", []))),
                    "_logical_text": paragraph.get("_logical_text", ""),
                    "_inline_hash_data": paragraph.get("_inline_hash_data", []),
                    "_inline_annotations": paragraph.get("_inline_annotations", []),
                    "_inline_links": paragraph.get("_inline_links", []),
                    "_sentence_attempted": False,
                }
            )
        else:
            result["items"].append({"blocks": compacted})
    return result


def _compact_table(block: Mapping[str, Any], warnings: list[str]) -> dict[str, Any] | None:
    rows = block.get("rows", [])
    matrix: list[list[str]] = []
    header_indexes: list[int] = []
    table_links: list[dict[str, Any]] = []
    for row_index, row in enumerate(rows):
        values = []
        for column_index, cell in enumerate(row.get("cells", []), 1):
            if any(key in cell for key in ("rowspan", "colspan", "headers")):
                return None
            blocks = cell.get("blocks", [])
            if not blocks:
                values.append("")
                continue
            if len(blocks) != 1 or blocks[0].get("type") not in {"text", "heading"}:
                return None
            value = _plain_block(blocks[0], warnings)
            if value is None:
                return None
            values.append(value)
            plain = logical_text(blocks[0]) or ""
            annotations = _compact_inline_annotations(blocks[0], plain, warnings, 0)
            for link in _link_records(plain, annotations):
                link["row"] = row_index + 1
                link["column"] = column_index
                table_links.append(link)
            if cell.get("header"):
                header_indexes.append(row_index)
        matrix.append(values)
    if not matrix:
        return {"type": "table", "variant": "simple", "headers": [], "rows": []}
    if header_indexes and header_indexes != [header_indexes[0]] * len(matrix[header_indexes[0]]):
        # Header cells must form one complete header row.
        return None
    headers: list[str] | None = None
    data_rows = matrix
    if header_indexes:
        header_row = header_indexes[0]
        if header_row != 0 or len(matrix[header_row]) != len(matrix[0]):
            return None
        headers = matrix[0]
        data_rows = matrix[1:]
    result = {"type": "table", "variant": "simple", "rows": data_rows}
    if table_links:
        result["_inline_links"] = table_links
    if headers is not None:
        result["headers"] = headers
    if block.get("caption"):
        caption_content = block["caption"]
        caption_text = _plain_block({"type": "caption", "content": caption_content}, warnings)
        result["caption"] = caption_text
    return result


def _compact_complex_table(block: Mapping[str, Any], warnings: list[str]) -> dict[str, Any]:
    """Keep complex table structure without embedding a second raw table node."""
    result: dict[str, Any] = {"type": "table", "variant": "complex", "rows": []}
    for row in block.get("rows", []):
        compact_row: dict[str, Any] = {"cells": []}
        if row.get("group"):
            compact_row["group"] = row["group"]
        for cell in row.get("cells", []):
            compact_cell: dict[str, Any] = {"blocks": _compact_embedded_sequence(cell.get("blocks", []), warnings)}
            for key in ("header", "rowspan", "colspan", "headers"):
                if key in cell and (key != "header" or cell[key]):
                    compact_cell[key] = copy.deepcopy(cell[key])
            compact_row["cells"].append(compact_cell)
        result["rows"].append(compact_row)
    if block.get("caption"):
        caption = block["caption"]
        if isinstance(caption, Mapping):
            result["caption"] = _compact_embedded(caption, warnings)
        else:
            result["caption"] = copy.deepcopy(caption)
    return result


def _plain_block(block: Mapping[str, Any], warnings: list[str] | None = None) -> str | None:
    kind = block.get("type")
    if kind in {"text", "heading", "caption"}:
        text = logical_text(block) or ""
        warning_list = warnings if warnings is not None else []
        annotations = _compact_inline_annotations(block, text, warning_list, 0)
        return _render_range(text, annotations, 0, len(text), warning_list)
    if kind == "preformatted":
        return str(block.get("text", ""))
    return None


def _inline_annotations(block: Mapping[str, Any], text: str, warnings: list[str], index: int) -> list[dict[str, Any]]:
    flattened, annotations = _flatten_inline(block.get("content", ()))
    left = len(flattened) - len(flattened.lstrip(" \t\f\v\r"))
    right = len(flattened.rstrip(" \t\f\v\r"))
    if left or right != len(flattened):
        flattened = flattened[left:right]
        for annotation in annotations:
            annotation["start"] = min(max(annotation["start"], left), right) - left
            annotation["end"] = min(max(annotation["end"], left), right) - left
    if flattened != text:
        warnings.append(f"Block {index + 1}: inline formatting could not be aligned; plain text retained.")
        return []
    return annotations


def _compact_inline_annotations(
    block: Mapping[str, Any],
    text: str,
    warnings: list[str],
    index: int,
) -> list[dict[str, Any]]:
    """Normalize presentation spans while retaining semantic inline signals."""
    annotations = _inline_annotations(block, text, warnings, index)
    normalized = []
    for annotation in annotations:
        if annotation.get("type") == "small":
            # <small> is presentational; its text is already in the source range.
            continue
        if annotation.get("type") != "inline_unknown":
            normalized.append(annotation)
            continue
        tag = str(annotation.get("tag", "")).lower()
        attrs = annotation.get("attributes", {})
        if tag == "math":
            annotation = {
                **annotation,
                "type": "math",
                **_math_data(annotation),
            }
            normalized.append(annotation)
            continue
        if tag == "a" and attrs.get("href"):
            annotation = {**annotation, "type": "link", "href": attrs["href"]}
            annotation["attributes"] = _compact_inline_attributes(tag, attrs)
            normalized.append(annotation)
            continue
        if tag in _PRESENTATIONAL_INLINE_TAGS:
            mapped = _style_semantic_type(attrs.get("style"))
            retained = _compact_inline_attributes(tag, attrs)
            if mapped:
                normalized.append({**annotation, "type": mapped, "attributes": retained})
            elif retained:
                normalized.append({**annotation, "type": "inline_unknown", "attributes": retained})
            # Class names, testing hooks, layout and tracking attributes do not
            # create a semantic boundary for a presentation-only span.
            continue
        retained = _compact_inline_attributes(tag, attrs)
        if retained:
            normalized.append({**annotation, "attributes": retained})
        else:
            # Preserve the inline node's text, but not a meaningless tag shell.
            continue
    return normalized


def _compact_inline_attributes(tag: str, attributes: Any) -> dict[str, Any]:
    retained = _semantic_attributes(attributes)
    if not isinstance(attributes, Mapping):
        return retained
    identifier = str(attributes.get("id", ""))
    # Drop IDs generated by common UI/framework wrappers and interaction roles
    # from span text wrappers; their visible words remain in the document.
    if re.match(r"(?:base-ui-:|hs_cos_wrapper_|_[Rr]_[A-Za-z0-9]+_?$)", identifier):
        retained.pop("id", None)
    role = str(attributes.get("role", "")).lower()
    if tag == "span" and role in {"button", "presentation", "none"}:
        retained.pop("role", None)
    return retained


def _semantic_attributes(attributes: Any) -> dict[str, Any]:
    if not isinstance(attributes, Mapping):
        return {}
    kept = {}
    for key in _SEMANTIC_INLINE_ATTRIBUTES:
        value = attributes.get(key)
        if value in (None, "", [], ()):
            continue
        if key == "role" and str(value).lower() in _PRESENTATION_ROLES:
            continue
        kept[key] = copy.deepcopy(value)
    return kept


def _style_semantic_type(style: Any) -> str | None:
    """Map only explicit, narrowly recognized inline semantic styles."""
    if not isinstance(style, str):
        return None
    normalized = style.lower()
    declarations = {}
    for declaration in normalized.split(";"):
        if ":" in declaration:
            key, value = declaration.split(":", 1)
            declarations[key.strip()] = value.strip()
    family = declarations.get("font-family", "")
    if re.search(r"\b(?:monospace|courier)\b", family):
        return "monospace"
    weight = declarations.get("font-weight", "")
    if weight in {"bold", "bolder", "600", "700", "800", "900"}:
        return "strong"
    if declarations.get("font-style") in {"italic", "oblique"}:
        return "emphasis"
    decoration = declarations.get("text-decoration", "") + " " + declarations.get("text-decoration-line", "")
    if "line-through" in decoration:
        return "deleted"
    return None


def _semantic_exclusion_reason(
    block: Mapping[str, Any],
    following: list[Mapping[str, Any]],
    preceding: list[Mapping[str, Any]] = (),
) -> str | None:
    """Exclude only structurally identifiable page-interface components."""
    if _is_advertisement_accessibility_label(block):
        return "advertising_accessibility_label"
    if _is_byline_metadata_block(block):
        return "article_metadata_block"
    if _is_related_products_label(block) and any(_is_related_product_card(candidate) for candidate in following):
        return "related_products_label"
    if block.get("type") == "unknown":
        tag = str(block.get("tag", "")).lower()
        attrs = block.get("attributes", {})
        classes = set(_class_tokens(attrs.get("class"))) if isinstance(attrs, Mapping) else set()
        if tag == "span" and "duration" in classes and _contains_clock_icon(block):
            return "reading_time_indicator"
        if (
            tag == "a"
            and "l-linkcard" in classes
            and isinstance(attrs, Mapping)
            and attrs.get("href")
            and _in_related_products_group(preceding)
        ):
            return "related_product_card"
        if (
            tag == "span"
            and "ab-title__pre" in classes
            and any(_is_related_product_card(candidate) for candidate in following)
        ):
            return "related_products_label"
    if block.get("type") == "table" and _is_empty_labeled_layout_table(block):
        return "single_label_layout_table"
    return None


def _is_advertisement_accessibility_label(block: Mapping[str, Any]) -> bool:
    """Recognize a screen-reader label, not editorial mentions of the word."""
    if block.get("type") != "text" or logical_text(block) != "Advertisement":
        return False
    content = block.get("content", ())
    if not isinstance(content, (list, tuple)) or len(content) != 1:
        return False
    wrapper = content[0]
    if not isinstance(wrapper, Mapping) or str(wrapper.get("tag", "")).lower() != "span":
        return False
    attrs = wrapper.get("attributes", {})
    return isinstance(attrs, Mapping) and "screen-reader-text" in _class_tokens(attrs.get("class"))


def _in_related_products_group(preceding: list[Mapping[str, Any]]) -> bool:
    """Require the card to follow its structural Related Products heading."""
    for candidate in reversed(preceding):
        if _is_related_products_label(candidate):
            return True
        attributes = candidate.get("attributes", {})
        if (
            candidate.get("type") == "unknown"
            and str(candidate.get("tag", "")).lower() == "span"
            and isinstance(attributes, Mapping)
            and "ab-title__pre" in _class_tokens(attributes.get("class"))
        ):
            return True
        if _is_related_product_card(candidate):
            continue
        return False
    return False


def _is_related_products_label(block: Mapping[str, Any]) -> bool:
    if block.get("type") != "text":
        return False
    content = block.get("content", [])
    if not isinstance(content, (list, tuple)) or len(content) != 1:
        return False
    wrapper = content[0]
    if not isinstance(wrapper, Mapping) or wrapper.get("type") != "unknown":
        return False
    attrs = wrapper.get("attributes", {})
    return str(wrapper.get("tag", "")).lower() == "span" and "ab-title__pre" in _class_tokens(attrs.get("class"))


def _class_tokens(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return str(value or "").split()


def _is_related_product_card(block: Mapping[str, Any]) -> bool:
    if block.get("type") != "unknown" or str(block.get("tag", "")).lower() != "a":
        return False
    attrs = block.get("attributes", {})
    return isinstance(attrs, Mapping) and "l-linkcard" in _class_tokens(attrs.get("class"))


def _contains_clock_icon(block: Any) -> bool:
    if isinstance(block, Mapping):
        if block.get("type") == "image" and str(block.get("alt", "")).lower() == "clock icon":
            return True
        return any(_contains_clock_icon(value) for value in block.values())
    if isinstance(block, (list, tuple)):
        return any(_contains_clock_icon(value) for value in block)
    return False


def _is_empty_labeled_layout_table(block: Mapping[str, Any]) -> bool:
    rows = block.get("rows", [])
    if len(rows) != 1:
        return False
    cells = rows[0].get("cells", [])
    if len(cells) != 2 or any(cell.get("header") for cell in cells):
        return False
    if cells[1].get("blocks"):
        return False
    first_blocks = cells[0].get("blocks", [])
    return (
        len(first_blocks) == 1
        and first_blocks[0].get("type") == "text"
        and len(first_blocks[0].get("content", [])) == 1
        and isinstance(first_blocks[0]["content"][0], Mapping)
        and first_blocks[0]["content"][0].get("type") == "strong"
    )


def _image_credit_text(block: Mapping[str, Any]) -> str | None:
    if block.get("type") != "text":
        return None
    content = block.get("content", [])
    if not isinstance(content, (list, tuple)) or len(content) != 1:
        return None
    wrapper = content[0]
    if not isinstance(wrapper, Mapping) or wrapper.get("type") != "unknown":
        return None
    if str(wrapper.get("tag", "")).lower() != "span":
        return None
    attrs = wrapper.get("attributes", {})
    if "CaptionedContent-CreditTo" not in _class_tokens(attrs.get("class")):
        return None
    return logical_text(block)


def _compact_unknown(block: Mapping[str, Any], warnings: list[str]) -> dict[str, Any] | None:
    result: dict[str, Any] = {"type": "unknown"}
    tag = block.get("tag")
    if tag:
        result["tag"] = str(tag)
    attrs = _semantic_attributes(block.get("attributes", {}))
    if attrs:
        result["attributes"] = attrs
    content = block.get("content")
    if isinstance(content, (list, tuple)) and content:
        result["content"] = _compact_embedded_sequence(content, warnings)
    if not attrs and not result.get("content"):
        return None
    return result


def _is_byline_metadata_block(block: Mapping[str, Any]) -> bool:
    if block.get("type") != "text":
        return False
    nodes = list(_walk_mappings(block.get("content", [])))
    has_time_element = any(str(node.get("tag", "")).lower() == "time" for node in nodes)
    if not has_time_element:
        return False
    text = logical_text(block) or ""
    if len(text) > 240:
        return False
    has_read_time = _reading_time_minutes(block) is not None
    has_separator = any(
        isinstance(node.get("attributes"), Mapping)
        and str(node["attributes"].get("aria-hidden", "")).lower() == "true"
        and _mathml_plain_text(node) in {"•", "|", "·"}
        for node in nodes
    )
    return has_read_time or has_separator


def _migrate_block_metadata(block: Mapping[str, Any], metadata: dict[str, Any]) -> None:
    """Use explicit byline markup only to fill missing, non-authoritative fields."""
    if not _is_byline_metadata_block(block):
        return
    nodes = list(_walk_mappings(block.get("content", [])))
    time_nodes = [
        node
        for node in nodes
        if str(node.get("tag", "")).lower() == "time" and isinstance(node.get("attributes"), Mapping)
    ]
    for node in time_nodes:
        attrs = node["attributes"]
        published = attrs.get("datetime")
        if published and not metadata.get("published"):
            metadata["published"] = str(published)
            break
    if not metadata.get("reading_time_minutes"):
        minutes = _reading_time_minutes(block)
        if minutes is not None:
            metadata["reading_time_minutes"] = minutes
    if not metadata.get("author"):
        for node in nodes:
            attrs = node.get("attributes", {})
            if not isinstance(attrs, Mapping):
                continue
            classes = set(_class_tokens(attrs.get("class")))
            if attrs.get("rel") == "author" or attrs.get("itemprop") == "author" or classes & {"author", "byline"}:
                name = _mathml_plain_text(node).strip()
                if name:
                    metadata["author"] = [name]
                    break
    if not metadata.get("author"):
        # A compact byline row can expose the author as the text sibling just
        # before its explicit <time> element without a dedicated author class.
        content = block.get("content", [])
        if isinstance(content, (list, tuple)):
            time_index = next(
                (
                    index
                    for index, child in enumerate(content)
                    if isinstance(child, Mapping) and str(child.get("tag", "")).lower() == "time"
                ),
                None,
            )
            if time_index is not None:
                for child in reversed(content[:time_index]):
                    if not isinstance(child, Mapping) or str(child.get("tag", "")).lower() != "span":
                        continue
                    attrs = child.get("attributes", {})
                    if isinstance(attrs, Mapping) and str(attrs.get("aria-hidden", "")).lower() == "true":
                        continue
                    name = _mathml_plain_text(child).strip()
                    if name and len(name) <= 100 and not _READING_TIME_RE.search(name) and name not in {"•", "|", "·"}:
                        metadata["author"] = [name]
                        break


def _reading_time_minutes(block: Mapping[str, Any]) -> int | None:
    """Read a standalone source label, never a number joined to a date."""
    for value in _walk_strings(block.get("content", [])):
        match = re.fullmatch(r"\s*(\d+)\s*(?:min|minutes?)\s+read\s*", value, re.I)
        if match:
            return int(match.group(1))
    return None


def _walk_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for child in value.values():
            yield from _walk_strings(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _walk_strings(child)


def _classify_preformatted_code(block: Mapping[str, Any]) -> str | None:
    """Classify code only from retained language hints or strong source syntax."""
    hint = block.get("language_hint")
    if hint:
        return str(hint)
    text = str(block.get("text", ""))
    first_line = text.splitlines()[0] if text.splitlines() else ""
    shebang = _SHEBANG_RE.match(first_line)
    if shebang:
        try:
            command = shlex.split(shebang.group(1))
        except ValueError:
            command = shebang.group(1).split()
        if command and command[0].rsplit("/", 1)[-1].lower() == "env":
            command = [item for item in command[1:] if item != "-S"]
        interpreter = next(
            (item.rsplit("/", 1)[-1].lower() for item in command if not item.startswith("-")),
            "",
        )
        if interpreter in {"bash", "sh", "zsh", "dash"}:
            return "bash" if interpreter in {"bash", "zsh", "dash"} else "sh"
        if re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", interpreter):
            return "python"
        if interpreter in {"node", "nodejs", "deno", "bun"}:
            return "javascript"
        if interpreter in {"ruby", "perl", "php", "pwsh", "powershell"}:
            return interpreter
        # A shebang proves executable script semantics even when the runtime
        # name does not map to a language name we can safely publish.
        return ""
    filename = _FILENAME_COMMENT_RE.match(first_line)
    if not filename:
        return None
    extension = filename.group(1).lower()
    language = _CODE_FILENAME_LANGUAGES[extension]
    sample = "\n".join(text.splitlines()[1:8])
    evidence = {
        "py": r"(?m)^\s*(?:from\s+[\w.]+\s+import\s+|import\s+[\w.]+|def\s+\w+\s*\(|class\s+\w+\s*[:(])",
        "pyw": r"(?m)^\s*(?:from\s+[\w.]+\s+import\s+|import\s+[\w.]+|def\s+\w+\s*\(|class\s+\w+\s*[:(])",
        "sh": r"(?m)^\s*(?:set\s+-[a-z]+|(?:export\s+)?[A-Z_][A-Z0-9_]*=|(?:curl|wget|grep|awk|sed|chmod|mkdir|cd)\s)",
        "bash": r"(?m)^\s*(?:set\s+-[a-z]+|(?:export\s+)?[A-Z_][A-Z0-9_]*=|(?:curl|wget|grep|awk|sed|chmod|mkdir|cd)\s)",
        "js": r"(?m)^\s*(?:import\s+|export\s+|const\s+\w+\s*=|function\s+\w+\s*\()",
        "mjs": r"(?m)^\s*(?:import\s+|export\s+|const\s+\w+\s*=|function\s+\w+\s*\()",
        "cjs": r"(?m)^\s*(?:const\s+\w+\s*=\s*require\(|module\.exports\s*=|function\s+\w+\s*\()",
        "ts": r"(?m)^\s*(?:import\s+|export\s+|const\s+\w+\s*=|function\s+\w+\s*\()",
        "rb": r"(?m)^\s*(?:require\s+[\'\"]|def\s+\w+|class\s+\w+)",
        "pl": r"(?m)^\s*(?:use\s+[A-Z][\w:]*|my\s+\$|sub\s+\w+)",
    }[extension]
    return language if re.search(evidence, sample) else None


def _math_data(block: Mapping[str, Any]) -> dict[str, Any]:
    tex = _find_tex_annotation(block)
    attrs = block.get("attributes", {})
    display = attrs.get("display") if isinstance(attrs, Mapping) else None
    result: dict[str, Any]
    if tex is not None:
        result = {"format": "latex", "text": tex}
        semantic_attrs = (
            {
                str(key): copy.deepcopy(value)
                for key, value in attrs.items()
                if str(key).lower() == "id" or str(key).lower().startswith("aria-")
            }
            if isinstance(attrs, Mapping)
            else {}
        )
        if semantic_attrs:
            result["attributes"] = semantic_attrs
    else:
        result = {
            "format": "mathml",
            "text": _serialize_mathml(block),
        }
    if display in {"block", "inline"}:
        result["display"] = display
    return result


def _find_tex_annotation(block: Mapping[str, Any]) -> str | None:
    attrs = block.get("attributes", {})
    if isinstance(attrs, Mapping):
        alttext = attrs.get("alttext")
        if isinstance(alttext, str) and alttext.strip():
            return alttext
    for node in _walk_mappings(block.get("content", [])):
        if str(node.get("tag", "")).lower() != "annotation":
            continue
        node_attrs = node.get("attributes", {})
        encoding = str(node_attrs.get("encoding", "")).lower() if isinstance(node_attrs, Mapping) else ""
        if "tex" in encoding or "latex" in encoding:
            value = _mathml_plain_text(node)
            if value:
                return value
    return None


def _math_attributes(attributes: Any) -> dict[str, Any]:
    if not isinstance(attributes, Mapping):
        return {}
    return {
        str(key): copy.deepcopy(value)
        for key, value in attributes.items()
        if str(key).lower() in _MATHML_ATTRIBUTES or str(key).lower().startswith("aria-")
    }


def _mathml_plain_text(node: Any) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, Mapping):
        content = node.get("content", [])
        return "".join(_mathml_plain_text(child) for child in content) if isinstance(content, (list, tuple)) else ""
    if isinstance(node, (list, tuple)):
        return "".join(_mathml_plain_text(child) for child in node)
    return ""


def _serialize_mathml(node: Mapping[str, Any]) -> str:
    tag = str(node.get("tag", "")).lower()
    if not tag:
        return html_lib.escape(_mathml_plain_text(node))
    attrs = _math_attributes(node.get("attributes", {}))
    attr_text = "".join(
        f' {html_lib.escape(str(key), quote=True)}="{html_lib.escape(" ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value), quote=True)}"'
        for key, value in attrs.items()
    )
    content = node.get("content", [])
    children = (
        "".join(
            html_lib.escape(child) if isinstance(child, str) else _serialize_mathml(child)
            for child in content
            if isinstance(child, (str, Mapping))
        )
        if isinstance(content, (list, tuple))
        else ""
    )
    return f"<{tag}{attr_text}>{children}</{tag}>"


def _compact_math(block: Mapping[str, Any]) -> dict[str, Any]:
    return {"type": "math", **_math_data(block)}


def _render_math_inline(annotation: Mapping[str, Any]) -> str:
    if annotation.get("format") == "latex":
        return f"${annotation.get('text', '')}$"
    return str(annotation.get("text", ""))


def _compact_toc(block: Mapping[str, Any], warnings: list[str]) -> dict[str, Any] | None:
    label = " ".join(str(value) for key, value in block.get("attributes", {}).items() if key == "aria-label").casefold()
    if "table of contents" not in label:
        return None
    entries = _toc_entries(block.get("content", []), warnings)
    return {"type": "toc", "items": entries} if entries else None


def _toc_entries(value: Any, warnings: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if isinstance(value, Mapping):
        kind = value.get("type")
        if kind == "text":
            text = logical_text(value) or ""
            for annotation in _compact_inline_annotations(value, text, warnings, 0):
                if annotation.get("type") == "link" and annotation.get("href"):
                    start, end = annotation["start"], annotation["end"]
                    entries.append({"text": text[start:end], "url": annotation["href"]})
            return entries
        if kind == "link" or (kind == "unknown" and value.get("tag") == "a"):
            attrs = value.get("attributes", {})
            url = value.get("href") or (attrs.get("href") if isinstance(attrs, Mapping) else None)
            text = _mathml_plain_text(value.get("content", [])).strip()
            if url:
                entries.append({"text": text, "url": url})
            return entries
        for child in value.get("content", []):
            entries.extend(_toc_entries(child, warnings))
        if kind == "list":
            for item in value.get("items", []):
                for child in item.get("blocks", []) if isinstance(item, Mapping) else []:
                    entries.extend(_toc_entries(child, warnings))
        return entries
    if isinstance(value, (list, tuple)):
        for child in value:
            entries.extend(_toc_entries(child, warnings))
    return entries


def _is_toc_placeholder(block: Mapping[str, Any]) -> bool:
    attrs = block.get("attributes", {})
    label = attrs.get("aria-label", "") if isinstance(attrs, Mapping) else ""
    return "table of contents" in str(label).casefold() and not _toc_entries(block.get("content", []), [])


def _is_transparent_wrapper(block: Mapping[str, Any]) -> bool:
    tag = str(block.get("tag", "")).lower()
    if tag not in {
        "div",
        "span",
        "center",
        "markdown-accessiblity-table",
        "uni-article-paragraph",
        "uni-inline-image",
        "turbo-frame",
        "react-app",
    }:
        return False
    # Classes and layout styles are not documentary semantics. Keep a wrapper
    # when it carries an anchor, language, accessible label, or other retained
    # semantic attribute.
    return not _semantic_attributes(block.get("attributes", {}))


def _compact_link(block: Mapping[str, Any], warnings: list[str]) -> Any:
    attrs = block.get("attributes", {})
    href = block.get("href") or (attrs.get("href") if isinstance(attrs, Mapping) else None)
    raw_content = block.get("content", [])
    children = _compact_embedded_sequence(raw_content, warnings)
    retained_attrs = _semantic_attributes(attrs)
    if not href and not retained_attrs:
        return children if children else None
    if not href and retained_attrs:
        result: dict[str, Any] = {
            "type": "unknown",
            "tag": "a",
            "attributes": retained_attrs,
        }
        if children:
            result["content"] = children
        return result
    if href and len(children) == 1 and isinstance(children[0], Mapping) and children[0].get("type") == "image":
        image = children[0]
        image["link"] = href
        return image
    result: dict[str, Any] = {"type": "link"}
    if href:
        result["url"] = href
    if isinstance(attrs, Mapping) and attrs.get("aria-label"):
        result["aria_label"] = attrs["aria-label"]
    if len(children) == 1 and isinstance(children[0], Mapping) and children[0].get("type") == "paragraph":
        result["text"] = children[0].get("text", " ".join(children[0].get("sentences", [])))
    elif len(children) == 1 and isinstance(children[0], str):
        result["text"] = children[0]
    elif children:
        result["blocks"] = children
    return result


def _compact_audio(block: Mapping[str, Any], warnings: list[str]) -> dict[str, Any] | None:
    attrs = block.get("attributes", {})
    sources: list[dict[str, Any]] = []
    if isinstance(attrs, Mapping) and attrs.get("src"):
        sources.append({"src": attrs["src"]})
    for item in _walk_mappings(block.get("content", [])):
        if str(item.get("tag", "")).lower() == "source":
            source_attrs = item.get("attributes", {})
            if isinstance(source_attrs, Mapping) and source_attrs.get("src"):
                source: dict[str, Any] = {"src": source_attrs["src"]}
                if source_attrs.get("type"):
                    source["type"] = source_attrs["type"]
                sources.append(source)
    sources = list({source["src"]: source for source in sources}.values())
    if not sources:
        content = _compact_embedded_sequence(block.get("content", []), warnings)
        meaningful_content = [
            item
            for item in content
            if item.get("type") not in {"unknown", "hard_break"} or item.get("text") or item.get("src")
        ]
        if not meaningful_content:
            return None
        return {"type": "unknown", "tag": "audio", "content": meaningful_content}
    result: dict[str, Any] = {"type": "audio", "sources": sources}
    if isinstance(attrs, Mapping):
        for key in ("controls", "loop", "muted", "title", "aria-label"):
            value = attrs.get(key)
            if value not in (None, False, ""):
                result["aria_label" if key == "aria-label" else key] = copy.deepcopy(value)
    return result


def _walk_mappings(value: Any):
    if isinstance(value, Mapping):
        yield value
        for child in value.values():
            yield from _walk_mappings(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _walk_mappings(child)


def _compact_embedded_sequence(blocks: Any, warnings: list[str]) -> list[Any]:
    if not isinstance(blocks, (list, tuple)):
        return []
    result = []
    for child in blocks:
        compact = _compact_embedded(child, warnings)
        if isinstance(compact, list):
            result.extend(compact)
        elif isinstance(compact, str):
            if compact.strip():
                result.append(
                    {
                        "type": "paragraph",
                        "text": compact,
                        "_logical_text": compact,
                        "_inline_hash_data": [],
                    }
                )
        elif compact is not None:
            result.append(compact)
    return result


def _compact_embedded(block: Any, warnings: list[str]) -> Any:
    if not isinstance(block, Mapping):
        return copy.deepcopy(block)
    kind = block.get("type")
    if kind == "text":
        text = logical_text(block) or ""
        anns = _compact_inline_annotations(block, text, warnings, 0)
        if not text:
            preserved = []
            for annotation in anns:
                if annotation.get("type") == "link" and annotation.get("href"):
                    preserved.append({"type": "link", "url": annotation["href"]})
                elif annotation.get("type") == "image":
                    image = {"type": "image"}
                    for key in ("src", "src_omitted", "alt", "title"):
                        if key in annotation:
                            image[key] = copy.deepcopy(annotation[key])
                    if annotation.get("link_href"):
                        image["link"] = copy.deepcopy(annotation["link_href"])
                    preserved.append(image)
                elif annotation.get("type") == "hard_break":
                    preserved.append({"type": "hard_break"})
            return preserved or None
        return {
            "type": "paragraph",
            "text": _render_range(text, anns, 0, len(text), warnings),
            "_logical_text": text,
            "_inline_hash_data": _inline_hash_data(anns),
            "_inline_annotations": anns,
            "_inline_links": _link_records(text, anns),
        }
    if kind in {"heading", "caption"}:
        text = logical_text(block) or ""
        anns = _compact_inline_annotations(block, text, warnings, 0)
        result = {
            "type": kind,
            "text": _render_range(text, anns, 0, len(text), warnings),
            "_logical_text": text,
            "_inline_annotations": anns,
            "_inline_links": _link_records(text, anns),
        }
        if kind == "heading":
            result["level"] = block.get("level")
        return result
    if kind in {
        "inline_code",
        "strong",
        "emphasis",
        "deleted",
        "inserted",
        "small",
        "subscript",
        "superscript",
        "break",
    }:
        if kind == "break":
            return {"type": "hard_break"} if block.get("kind") != "word" else None
        inline = {"type": "text", "content": [block]}
        text = logical_text(inline) or ""
        annotations = _compact_inline_annotations(inline, text, warnings, 0)
        return {
            "type": "text",
            "text": _render_range(text, annotations, 0, len(text), warnings),
        }
    if kind == "link" or (kind == "unknown" and str(block.get("tag", "")).lower() == "a"):
        return _compact_link(block, warnings)
    if kind == "unknown" and str(block.get("tag", "")).lower() == "audio":
        return _compact_audio(block, warnings)
    if kind == "unknown" and _is_transparent_wrapper(block):
        return _compact_embedded_sequence(block.get("content", []), warnings)
    return _compact_atomic(block, warnings)


def _walk_embedded(value: Any):
    if isinstance(value, Mapping):
        if value.get("type") == "image":
            yield value
            return
        content = value.get("content")
        if content is not None:
            yield from _walk_embedded(content)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_embedded(item)


def _flatten_inline(value: Any) -> tuple[str, list[dict[str, Any]]]:
    parts: list[str] = []
    annotations: list[dict[str, Any]] = []
    position = 0

    def visit(item: Any) -> None:
        nonlocal position
        if isinstance(item, str):
            parts.append(item)
            position += len(item)
            return
        if isinstance(item, (list, tuple)):
            for child in item:
                visit(child)
            return
        if not isinstance(item, Mapping):
            return
        kind = item.get("type")
        start = position
        if kind == "break":
            s = "" if item.get("kind") == "word" else "\n"
            parts.append(s)
            position += len(s)
        elif kind == "image":
            ann: dict[str, Any] = {"type": "image", "start": start, "end": start}
            for key in ("src", "src_omitted", "alt", "title", "link_href"):
                if key in item:
                    ann[key] = copy.deepcopy(item[key])
            annotations.append(ann)
        elif kind == "inline_code" and isinstance(item.get("text"), str):
            s = item["text"]
            parts.append(s)
            position += len(s)
        elif kind == "unknown" and str(item.get("tag", "")).lower() == "math":
            math_data = _math_data(item)
            s = _mathml_plain_text(item)
            parts.append(s)
            position += len(s)
            annotations.append(
                {
                    "type": "math",
                    "start": start,
                    "end": position,
                    **math_data,
                }
            )
            return
        elif "content" in item:
            visit(item["content"])
        if kind in _ANNOTATED_INLINE_TYPES:
            ann: dict[str, Any] = {
                "type": _ANNOTATED_INLINE_TYPES[kind],
                "start": start,
                "end": position,
            }
            for key in (
                "href",
                "title",
                "tag",
                "attributes",
                "src",
                "src_omitted",
                "alt",
                "link_href",
            ):
                if key in item:
                    ann[key] = copy.deepcopy(item[key])
            annotations.append(ann)

    visit(value)
    text = "".join(parts)
    if "\n" in text:
        text = re.sub(r"[\t\f\v ]*\n[\t\f\v ]*", "\n", text)
    return text, annotations


def _render_range(
    text: str,
    annotations: list[dict[str, Any]],
    start: int,
    end: int,
    warnings: list[str],
) -> str:
    """Render inline annotations as clean text or Markdown-compatible spans."""
    plain = _TEXT_FORMAT.get() == "plain"
    clipped = []
    for annotation in annotations:
        a, b = annotation["start"], annotation["end"]
        if a == b and start <= a <= end:
            clipped.append((a - start, b - start, annotation))
        elif a < end and b > start:
            clipped.append((max(a, start) - start, min(b, end) - start, annotation))
    local = text[start:end]
    boundaries = {0, len(local)}
    for a, b, _ in clipped:
        boundaries.update((a, b))
    points = sorted(boundaries)
    out = []
    emitted_zero: set[int] = set()

    def emit_zero(position: int) -> None:
        if plain:
            return
        if position in emitted_zero:
            return
        emitted_zero.add(position)
        for a, b, ann in clipped:
            if a != position or b != position:
                continue
            if ann.get("type") == "link" and ann.get("href"):
                out.append(f"[]({ann['href']})")
            elif ann.get("type") == "image":
                src = ann.get("src") or ""
                alt = _escape_markdown(str(ann.get("alt", "")))
                image = f"![{alt}]({src})"
                out.append(f"[{image}]({ann['link_href']})" if ann.get("link_href") else image)

    for left, right in zip(points, points[1:]):
        emit_zero(left)
        piece = local[left:right]
        active = [ann for a, b, ann in clipped if a <= left and b >= right and b > a]
        # Resolve conventional nested formatting from outer to inner.
        # Flattening records child annotations before their owning wrapper.
        # Apply the narrowest ranges first so the final Markdown nesting
        # follows that structure (notably link + inline-code combinations).
        active.sort(
            key=lambda ann: (
                ann["end"] - ann["start"],
                0 if ann["type"] in {"inline_code", "monospace"} else 1,
            )
        )
        rendered = piece if plain else _escape_markdown(piece)
        for ann in active:
            if plain:
                continue
            typ = ann["type"]
            if typ in {"inline_code", "monospace"}:
                rendered = _code_span(piece)
            elif typ == "math":
                rendered = _render_math_inline(ann)
            elif typ == "link" and ann.get("href"):
                rendered = f"[{rendered}]({ann['href']})"
            elif typ == "strong":
                rendered = f"**{rendered}**"
            elif typ == "emphasis":
                rendered = f"*{rendered}*"
            elif typ == "deleted":
                rendered = f"~~{rendered}~~"
            elif typ == "inserted":
                rendered = f"<ins>{rendered}</ins>"
            elif typ == "small":
                rendered = f"<small>{rendered}</small>"
            elif typ == "subscript":
                rendered = f"<sub>{rendered}</sub>"
            elif typ == "superscript":
                rendered = f"<sup>{rendered}</sup>"
            elif typ == "inline_unknown" and ann.get("tag"):
                attrs = ann.get("attributes", {})
                attr_text = "".join(
                    f' {html_lib.escape(str(key), quote=True)}="{html_lib.escape(" ".join(map(str, value)) if isinstance(value, list) else str(value), quote=True)}"'
                    for key, value in attrs.items()
                )
                tag = html_lib.escape(str(ann["tag"]), quote=True)
                rendered = f"<{tag}{attr_text}>{rendered}</{tag}>"
        out.append(rendered)
    emit_zero(len(local))
    rendered = "".join(out)
    # Markdown hard break syntax is explicit and stable.
    return rendered if plain else rendered.replace("\n", "  \n")


def _escape_markdown(value: str) -> str:
    return _MD_SPECIAL.sub(r"\\\1", value).replace("~~", r"\~\~")


def _code_span(value: str) -> str:
    fence = "`" * (max((len(m.group()) for m in re.finditer(r"`+", value)), default=0) + 1)
    pad = " " if value.startswith("`") or value.endswith("`") else ""
    return f"{fence}{pad}{value}{pad}{fence}"


def _detailed_projection(
    document: Mapping[str, Any], *, language: str | None, segment_sentences: bool
) -> dict[str, Any]:
    """Compatibility schema v1 projection retained during migration."""
    metadata = copy.deepcopy(document.get("metadata", {}))
    metadata = metadata if isinstance(metadata, dict) else {}
    requested = language if language is not None else metadata.get("language")
    lang = None
    source = None
    limitations = list(document.get("limitations", ()))
    warnings = list(document.get("warnings", ()))
    if segment_sentences:
        try:
            lang, source = normalize_language(requested)
            ensure_sentencex_available()
            if source == "fallback":
                limitations.append(
                    "Document language metadata is missing; SentenceX used the deterministic English fallback."
                )
        except ValueError as exc:
            limitations.append(str(exc))
    result = {
        "schema_version": 1,
        "format": "semantic",
        "metadata": metadata,
        "segmentation": {
            "engine": "sentencex" if segment_sentences else None,
            "status": "enabled" if segment_sentences else "not_requested",
            **({"language": lang, "language_source": source} if lang else {}),
        },
        "blocks": [],
        "warnings": warnings,
        "limitations": list(dict.fromkeys(limitations)),
    }
    for logical in iter_logical_blocks(document):
        block = logical.block
        kind = logical.type
        if kind == "text":
            text = logical_text(block) or ""
            anns = _inline_annotations(block, text, warnings, logical.index)
            status = "not_requested" if not segment_sentences else "unsupported_language" if not lang else "segmented"
            try:
                spans = (
                    sentence_ranges(
                        text,
                        lang or "en",
                        [(a["start"], a["end"]) for a in anns if a["type"] == "link"],
                        [(a["start"], a["end"]) for a in anns if a["type"] == "inline_code"],
                    )
                    if segment_sentences and lang
                    else []
                )
            except Exception as exc:
                spans = []
                status = "segmentation_failed"
                warnings.append(f"Block {logical.index + 1}: {exc}")
            item = {
                "type": "paragraph",
                "id": f"p{logical.index + 1:04d}",
                "text": text,
                "sentences": spans,
            }
            if status != "segmented":
                item["sentence_status"] = status
            if anns:
                item["annotations"] = anns
            if logical.wrappers:
                item["source_wrappers"] = [
                    {
                        "type": "transparent_wrapper",
                        "tag": w.get("tag"),
                        **({"attributes": copy.deepcopy(w["attributes"])} if w.get("attributes") else {}),
                    }
                    for w in logical.wrappers
                ]
            result["blocks"].append(item)
        elif kind in {"heading", "caption"}:
            text = logical_text(block) or ""
            item = {"type": kind, "text": text}
            anns = _inline_annotations(block, text, warnings, logical.index)
            if anns:
                item["annotations"] = anns
            if kind == "heading":
                item["level"] = block.get("level")
            if logical.wrappers:
                item["source_wrappers"] = [
                    {
                        "type": "transparent_wrapper",
                        "tag": w.get("tag"),
                        **({"attributes": copy.deepcopy(w["attributes"])} if w.get("attributes") else {}),
                    }
                    for w in logical.wrappers
                ]
            result["blocks"].append(item)
        else:
            result["blocks"].append(copy.deepcopy(dict(block)))
    return result
