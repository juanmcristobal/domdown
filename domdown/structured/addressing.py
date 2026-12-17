"""Deterministic IDs and content hashes for compact semantic documents."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, MutableMapping
from typing import Any

_DERIVED_KEYS = {
    "id",
    "position",
    "section_id",
    "parent_section_id",
    "parent_block_id",
    "hash",
    "content_hash",
    "document_id",
    "document_hash",
    "hashing_version",
    "identity_strategy",
    "sentence_spans",
    "sentences",
    "alt_sentences",
    "title_sentences",
    "caption_sentences",
    "caption_sentence_spans",
    "alt_sentence_spans",
    "title_sentence_spans",
    "_logical_text",
    "_sentence_plain_texts",
    "_sentence_ranges",
    "_inline_links",
    "_sentence_attempted",
    "_inline_annotations",
}
_METADATA_HASH_FIELDS = ("title", "author", "language", "published")
_ROLES = {
    "heading": "context",
    "paragraph": "narrative",
    "table": "complement",
    "table_cell": "complement",
    "list": "complement",
    "list_item": "complement",
    "code": "complement",
    "preformatted": "complement",
    "image": "complement",
    "caption": "complement",
    "credit": "complement",
    "quote": "complement",
    "math": "complement",
    "link": "complement",
    "audio": "complement",
    "toc": "navigation",
    "divider": "layout",
    "hard_break": "layout",
    "unknown": "unknown",
}


def sha256_text(value: str) -> str:
    """Hash exact Unicode text encoded as UTF-8 (no normalization)."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_json(value: Any) -> str:
    """Canonical JSON bytes representation used by semantic content hashes."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def sha256_value(value: Any) -> str:
    return sha256_text(canonical_json(value))


def address_semantic_document(
    document: dict[str, Any],
    *,
    document_id: str | None = None,
) -> dict[str, Any]:
    """Add stable document-local block/sentence addresses and hashes in place."""
    metadata = document.get("metadata", {})
    if not isinstance(metadata, Mapping):
        metadata = {}
    blocks = document.get("blocks", [])
    if not isinstance(blocks, list):
        return document

    section_stack: list[tuple[int, str]] = []
    top_hashes: list[dict[str, str]] = []
    for index, block in enumerate(blocks, 1):
        if not isinstance(block, MutableMapping):
            continue
        block_id = f"b{index}"
        position = index
        level = _heading_level(block)
        if level is not None:
            while section_stack and section_stack[-1][0] >= level:
                section_stack.pop()
            _address_block(
                block,
                block_id,
                position,
                "context",
                section_stack[-1][1] if section_stack else None,
                parent_block_id=None,
            )
            section_stack.append((level, block_id))
        else:
            section_id = section_stack[-1][1] if section_stack else None
            role = _ROLES.get(str(block.get("type", "unknown")), "unknown")
            _address_block(
                block,
                block_id,
                position,
                role,
                section_id,
                parent_block_id=None,
            )
        top_hashes.append(_hash_reference(block))

    metadata_for_hash = {key: copy.deepcopy(metadata[key]) for key in _METADATA_HASH_FIELDS if key in metadata}
    document_hash = sha256_value(
        {
            "hashing_version": 1,
            "metadata": metadata_for_hash,
            "blocks": top_hashes,
        }
    )
    if document_id is not None:
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError("document_id must be a non-empty string when provided")
        resolved_id = document_id
        identity_strategy = "caller"
    else:
        locator = metadata.get("canonical_url") or metadata.get("source")
        if isinstance(locator, str) and locator:
            resolved_id = "doc_" + sha256_text("url:" + locator)
            identity_strategy = "canonical_url" if metadata.get("canonical_url") else "source_url"
        else:
            resolved_id = "doc_" + document_hash
            identity_strategy = "content_hash_fallback"
    document["document_id"] = resolved_id
    document["document_hash"] = document_hash
    document["hashing_version"] = 1
    document["identity_strategy"] = identity_strategy
    return document


def _address_block(
    block: MutableMapping[str, Any],
    block_id: str,
    position: int,
    role: str,
    section_id: str | None,
    *,
    parent_block_id: str | None,
) -> None:
    role = str(block.pop("_role", role))
    block["id"] = block_id
    block["position"] = position
    block["role"] = role
    if section_id:
        block["section_id"] = section_id
    if parent_block_id:
        block["parent_block_id"] = parent_block_id

    block_type = str(block.get("type", "unknown"))
    if block_type == "heading":
        if section_id:
            block["parent_section_id"] = section_id
    elif block_type == "paragraph":
        _address_paragraph(block, block_id, section_id)
    elif block_type == "list":
        _address_list(block, block_id, section_id)
    elif block_type == "table" and block.get("variant") == "complex":
        _address_table(block, block_id, section_id)
    elif block_type == "quote" and isinstance(block.get("blocks"), list):
        _address_nested_blocks(block["blocks"], block_id, section_id)
    elif block_type == "link" and isinstance(block.get("blocks"), list):
        # Standalone links may retain meaningful nested content (for example a
        # linked image with a title). Address those units without flattening.
        _address_nested_blocks(block["blocks"], block_id, section_id)
    elif block_type == "unknown" and isinstance(block.get("content"), list):
        _address_nested_blocks(block["content"], block_id, section_id)
    if block_type != "paragraph":
        _address_sentence_texts(block, block_id, "sentences", "_sentence_plain_texts")
    if block_type == "image":
        _address_sentence_texts(block, f"{block_id}.alt", "alt_sentences", "_alt_sentence_plain_texts")
        _address_sentence_texts(block, f"{block_id}.title", "title_sentences", "_title_sentence_plain_texts")
        _address_sentence_texts(block, f"{block_id}.caption", "caption_sentences", "_caption_sentence_plain_texts")
    if block_type == "table":
        _address_sentence_texts(block, f"{block_id}.caption", "caption_sentences", "_caption_sentence_plain_texts")
    _attach_inline_links(block, block_id, section_id)

    block.pop("_logical_text", None)
    block.pop("_sentence_plain_texts", None)
    block.pop("_inline_hash_data", None)
    block.pop("_inline_annotations", None)
    block.pop("_sentence_attempted", None)
    for key in (
        "_sentence_ranges",
        "sentence_spans",
        "alt_sentence_spans",
        "title_sentence_spans",
        "caption_sentence_spans",
        "_alt_sentence_plain_texts",
        "_title_sentence_plain_texts",
        "_caption_sentence_plain_texts",
    ):
        block.pop(key, None)
    block["hash"] = _block_hash(block)
    if block_type == "paragraph":
        plain = block.get("_hash_plain_text", "")
        block["hash"] = sha256_text(str(plain))
        inline_data = block.pop("_hash_inline_data", [])
        block["content_hash"] = sha256_value({"text": str(plain), "inline": inline_data})
        block.pop("_hash_plain_text", None)


def _address_paragraph(block: MutableMapping[str, Any], block_id: str, section_id: str | None) -> None:
    plain = str(block.pop("_logical_text", block.get("text", "")))
    inline_data = block.pop("_inline_hash_data", [])
    block["_hash_plain_text"] = plain
    block["_hash_inline_data"] = inline_data
    sentence_plain = block.pop("_sentence_plain_texts", [])
    sentences = block.get("sentences")
    if isinstance(sentences, list):
        addressed = []
        for index, sentence in enumerate(sentences, 1):
            if not isinstance(sentence, str):
                continue
            raw = sentence_plain[index - 1] if index <= len(sentence_plain) else sentence
            value = {
                "id": f"{block_id}.s{index}",
                "position": index,
                "hash": sha256_text(str(raw)),
                "text": sentence,
            }
            addressed.append(value)
        block["sentences"] = addressed


def _address_sentence_texts(
    block: MutableMapping[str, Any],
    base_id: str,
    field: str,
    plain_field: str,
) -> None:
    values = block.get(field)
    if not isinstance(values, list):
        return
    plain = block.pop(plain_field, [])
    addressed = []
    for index, value in enumerate(values, 1):
        if isinstance(value, Mapping):
            value = value.get("text")
        if not isinstance(value, str):
            continue
        raw = plain[index - 1] if isinstance(plain, list) and index <= len(plain) else value
        addressed.append(
            {
                "id": f"{base_id}.s{index}",
                "position": index,
                "hash": sha256_text(str(raw)),
                "text": value,
            }
        )
    block[field] = addressed


def _attach_inline_links(block: MutableMapping[str, Any], block_id: str, section_id: str | None) -> None:
    links = block.pop("_inline_links", None)
    if not isinstance(links, list):
        return
    addressed = []
    for index, link in enumerate(links, 1):
        if not isinstance(link, Mapping) or not link.get("href"):
            continue
        value = dict(link)
        value.update(
            {
                "id": f"{block_id}.l{index}",
                "block_id": block_id,
                "parent_block_id": block_id,
                "position": index,
            }
        )
        if section_id:
            value["section_id"] = section_id
        sentence_position = value.pop("sentence_position", None)
        if isinstance(sentence_position, int):
            value["sentence_id"] = f"{block_id}.s{sentence_position}"
        sentence_positions = value.pop("sentence_positions", None)
        if isinstance(sentence_positions, list) and sentence_positions:
            value["sentence_ids"] = [
                f"{block_id}.s{position}" for position in sentence_positions if isinstance(position, int)
            ]
        addressed.append(value)
    if addressed:
        block["links"] = addressed


def _address_list(block: MutableMapping[str, Any], block_id: str, section_id: str | None) -> None:
    items = block.get("items")
    if not isinstance(items, list):
        return
    addressed_items = []
    for item_index, item in enumerate(items, 1):
        item_id = f"{block_id}.i{item_index}"
        if isinstance(item, str):
            item = {"type": "list_item", "text": item}
        elif isinstance(item, Mapping):
            item = dict(item)
        else:
            item = {"type": "list_item", "text": str(item)}
        item["id"] = item_id
        item.setdefault("type", "list_item")
        item["position"] = item_index
        item["role"] = "complement"
        item["parent_block_id"] = block_id
        if section_id:
            item["section_id"] = section_id
        item.pop("_logical_text", None)
        item.pop("_inline_hash_data", None)
        item.pop("_inline_annotations", None)
        item.pop("_sentence_attempted", None)
        item.pop("_sentence_ranges", None)
        item_type = str(item.get("type", "list_item"))
        if item_type == "list_item" and isinstance(item.get("blocks"), list):
            _address_nested_blocks(item["blocks"], item_id, section_id)
        _address_sentence_texts(item, item_id, "sentences", "_sentence_plain_texts")
        _attach_inline_links(item, item_id, section_id)
        item["hash"] = _block_hash(item)
        addressed_items.append(item)
    block["items"] = addressed_items


def _address_table(block: MutableMapping[str, Any], block_id: str, section_id: str | None) -> None:
    for row_index, row in enumerate(block.get("rows", []), 1):
        if not isinstance(row, MutableMapping):
            continue
        for cell_index, cell in enumerate(row.get("cells", []), 1):
            if not isinstance(cell, MutableMapping):
                continue
            cell_id = f"{block_id}.r{row_index}.c{cell_index}"
            cell.update(
                {
                    "id": cell_id,
                    "position": cell_index,
                    "role": "complement",
                    "parent_block_id": block_id,
                }
            )
            cell.setdefault("type", "table_cell")
            if section_id:
                cell["section_id"] = section_id
            _address_nested_blocks(
                cell.get("blocks", []),
                cell_id,
                section_id,
            )
            cell["hash"] = _block_hash(cell)


def _address_nested_blocks(blocks: Any, parent_path: str, section_id: str | None) -> None:
    if not isinstance(blocks, list):
        return
    for index, child in enumerate(blocks, 1):
        if not isinstance(child, MutableMapping):
            continue
        child_id = f"{parent_path}.b{index}"
        block_type = str(child.get("type", "unknown"))
        role = "complement" if block_type == "paragraph" else _ROLES.get(block_type, "unknown")
        _address_block(
            child,
            child_id,
            index,
            role,
            section_id,
            parent_block_id=parent_path,
        )


def _block_hash(block: Mapping[str, Any]) -> str:
    return sha256_value(_content_value(block))


def _content_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        if value.get("type") == "paragraph" and "_hash_plain_text" in value:
            return {
                "type": "paragraph",
                "role": value.get("role"),
                "hash": sha256_text(str(value["_hash_plain_text"])),
                "content_hash": sha256_value(
                    {
                        "text": str(value["_hash_plain_text"]),
                        "inline": value.get("_hash_inline_data", []),
                    }
                ),
            }
        return {
            str(key): _content_value(child)
            for key, child in value.items()
            if key not in _DERIVED_KEYS and not str(key).startswith("_")
        }
    if isinstance(value, (list, tuple)):
        return [_content_value(child) for child in value]
    return value


def _hash_reference(block: Mapping[str, Any]) -> dict[str, str]:
    value = {"type": str(block.get("type", "unknown")), "hash": str(block.get("hash", ""))}
    content_hash = block.get("content_hash")
    if content_hash:
        value["content_hash"] = str(content_hash)
    return value


def _heading_level(block: Mapping[str, Any]) -> int | None:
    if block.get("type") != "heading":
        return None
    try:
        return int(block.get("level", 1))
    except (TypeError, ValueError):
        return 1
