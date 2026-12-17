"""Read-only helpers for addressable semantic JSON documents."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Mapping
from typing import Any

from .traversal import logical_text


def iter_paragraphs(document: Mapping[str, Any], *, role: str | None = "narrative") -> Iterator[Mapping[str, Any]]:
    """Yield paragraphs in document order; defaults to narrative-only paragraphs."""
    for block in _walk_blocks(document.get("blocks", [])):
        if block.get("type") == "paragraph" and (role is None or block.get("role") == role):
            yield block


def iter_sentences(document: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """Yield successfully segmented sentences from narrative paragraphs only."""
    for paragraph in iter_paragraphs(document):
        sentences = paragraph.get("sentences", [])
        if isinstance(sentences, list):
            yield from (sentence for sentence in sentences if isinstance(sentence, Mapping))


def iter_links(document: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield independently retained inline and standalone hyperlinks."""
    position = 0
    for block, root_id, containers in _walk_addressable_blocks(document):
        links = block.get("links")
        if isinstance(links, list):
            for link_index, link in enumerate(links, 1):
                if not isinstance(link, Mapping) or not link.get("href"):
                    continue
                position += 1
                result = dict(link)
                result.setdefault("type", "link")
                result.setdefault("block_id", root_id)
                result.setdefault("parent_block_id", block.get("id", root_id))
                result.setdefault("id", f"{block.get('id', root_id)}.l{link_index}")
                if "unknown" in containers:
                    # The link is retained inside an atomic unknown block; a
                    # nested paragraph sentence is not exposed as a unit, so
                    # keep only the resolvable containing-block reference.
                    result.pop("sentence_id", None)
                    result.pop("sentence_ids", None)
                result["document_position"] = position
                token_count = _unit_tokens(document, str(result.get("id", "")))
                if token_count is not None:
                    result["tokens"] = token_count
                yield result
        kind = block.get("type")
        if kind == "link" and block.get("url"):
            position += 1
            result = {
                "id": str(block.get("id", "")),
                "type": "link",
                "text": _text_value(block),
                "href": block["url"],
                "block_id": root_id,
                "parent_block_id": block.get("id", root_id),
                "section_id": block.get("section_id"),
                "position": 1,
                "document_position": position,
            }
            token_count = _unit_tokens(document, str(result["id"]))
            if token_count is not None:
                result["tokens"] = token_count
            yield result
        elif kind == "unknown" and str(block.get("tag", "")).lower() == "a":
            attrs = block.get("attributes", {})
            href = attrs.get("href") if isinstance(attrs, Mapping) else None
            if href:
                position += 1
                result = {
                    "id": f"{block.get('id', '')}.l1",
                    "type": "link",
                    "text": _text_value(block),
                    "href": href,
                    "block_id": root_id,
                    "parent_block_id": block.get("id", root_id),
                    "section_id": block.get("section_id"),
                    "position": 1,
                    "document_position": position,
                }
                token_count = _unit_tokens(document, str(result["id"]))
                if token_count is not None:
                    result["tokens"] = token_count
                yield result
        elif kind == "image" and block.get("link"):
            position += 1
            result = {
                "id": f"{block.get('id', '')}.link",
                "type": "link",
                "text": block.get("alt", ""),
                "href": block["link"],
                "block_id": root_id,
                "parent_block_id": block.get("id", root_id),
                "section_id": block.get("section_id"),
                "position": 1,
                "document_position": position,
            }
            token_count = _unit_tokens(document, str(result["id"]))
            if token_count is not None:
                result["tokens"] = token_count
            yield result


def iter_complements(document: Mapping[str, Any], *, include_nested: bool = False) -> Iterator[Mapping[str, Any]]:
    """Yield complementary top-level blocks, or all nested complement units."""
    blocks = (
        _walk_blocks(document.get("blocks", []), include_list_items=True)
        if include_nested
        else _iter_top_blocks(document)
    )
    yield from (block for block in blocks if block.get("role") == "complement")


def get_block(document: Mapping[str, Any], block_id: str) -> Mapping[str, Any] | None:
    """Return a block/list item by ID, or ``None`` if it does not exist."""
    for block in _walk_blocks(document.get("blocks", []), include_list_items=True):
        if block.get("id") == block_id:
            return block
    return None


def get_sentence(document: Mapping[str, Any], sentence_id: str) -> Mapping[str, Any] | None:
    """Return a sentence by ID, or ``None`` if it does not exist."""
    for sentence in iter_sentences(document):
        if sentence.get("id") == sentence_id:
            return sentence
    return None


def iter_blocks(
    document: Mapping[str, Any],
    *,
    include: set[str] | frozenset[str] | None = None,
    exclude: set[str] | frozenset[str] | None = None,
    block_include: set[str] | frozenset[str] | None = None,
    block_exclude: set[str] | frozenset[str] | None = None,
    section_id: str | None = None,
    min_tokens: int | None = None,
    max_tokens: int | None = None,
    token_budget: int | None = None,
) -> Iterator[Mapping[str, Any]]:
    """Yield all addressable blocks, including nested list/table/quote blocks.

    ``include``/``exclude`` match the block's own type. ``block_include`` and
    ``block_exclude`` match the block's own type and its structural ancestors.
    Token bounds require a document created with token counting enabled. A
    budget skips an oversized block and continues in document order; it is the
    sum of individual block counts. The iterator does not mutate the document.
    """
    _validate_filters(include, exclude, min_tokens, max_tokens, token_budget)
    _validate_type_filter(block_include, "block_include")
    _validate_type_filter(block_exclude, "block_exclude")
    _require_counts_if_needed(document, min_tokens, max_tokens, token_budget)
    used = 0
    for block, _, containers in _walk_addressable_blocks(document):
        kind = str(block.get("type", "unknown"))
        if include is not None and kind not in include:
            continue
        if exclude is not None and kind in exclude:
            continue
        ancestry = (*containers, kind)
        if block_include is not None and not any(t in block_include for t in ancestry):
            continue
        if block_exclude is not None and any(t in block_exclude for t in ancestry):
            continue
        if section_id is not None and block.get("section_id") != section_id:
            continue
        tokens = _unit_tokens(document, str(block.get("id", "")))
        if not _matches_token_bounds(tokens, min_tokens, max_tokens):
            continue
        if token_budget is not None:
            if tokens is None:
                raise ValueError("token_budget requires document token counts")
            if used + tokens > token_budget:
                continue
            used += tokens
        if tokens is None:
            yield block
        else:
            view = dict(block)
            view["tokens"] = tokens
            yield view


def iter_text_units(
    document: Mapping[str, Any],
    *,
    granularity: str = "block",
    include: set[str] | frozenset[str] | None = None,
    exclude: set[str] | frozenset[str] | None = None,
    block_include: set[str] | frozenset[str] | None = None,
    block_exclude: set[str] | frozenset[str] | None = None,
    section_id: str | None = None,
    min_tokens: int | None = None,
    max_tokens: int | None = None,
    token_budget: int | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield derived, addressable textual units in deterministic document order.

    ``include``/``exclude`` match the unit's own structural ``type``.
    ``block_include``/``block_exclude`` match any containing structure, so for
    example ``block_exclude={"table"}`` removes cells and text nested in tables.
    The traversal emits list items instead of their containing list and cells
    instead of their complete table, avoiding duplicated text.

    ``granularity="sentence"`` emits stored sentence records produced during
    semantic projection for paragraphs, prose list items, quotes, captions and
    multi-sentence image descriptions. Text without sentence records is returned
    once as a fallback unit with ``segmented=False``. Iteration never reruns
    SentenceX or parses Markdown.
    Token filters require counts stored by semantic conversion with a tokenizer.
    The token budget skips a unit that does not fit and continues to later
    units; it sums unit counts, not the tokenizer count of concatenated output.
    """
    if granularity not in {"block", "sentence"}:
        raise ValueError("granularity must be 'block' or 'sentence'")
    _validate_filters(include, exclude, min_tokens, max_tokens, token_budget)
    _validate_type_filter(block_include, "block_include")
    _validate_type_filter(block_exclude, "block_exclude")
    _require_counts_if_needed(document, min_tokens, max_tokens, token_budget)
    used = 0
    for position, candidate in enumerate(_iter_text_candidates(document, granularity), 1):
        unit = candidate
        kind = unit["type"]
        if include is not None and kind not in include:
            if unit.get("source_type") not in include:
                continue
        if exclude is not None and (kind in exclude or unit.get("source_type") in exclude):
            continue
        containers = unit.get("container_types", ())
        if block_include is not None and not any(t in block_include for t in containers):
            continue
        if block_exclude is not None and any(t in block_exclude for t in containers):
            continue
        if section_id is not None and unit.get("section_id") != section_id:
            continue
        tokens = _unit_tokens(document, unit["id"])
        if not _matches_token_bounds(tokens, min_tokens, max_tokens):
            continue
        if token_budget is not None:
            if tokens is None:
                raise ValueError("token_budget requires document token counts")
            if used + tokens > token_budget:
                continue
            used += tokens
        unit["document_position"] = position
        if tokens is not None:
            unit["tokens"] = tokens
        yield unit


def get_text_unit(document: Mapping[str, Any], unit_id: str, *, granularity: str = "block") -> dict[str, Any] | None:
    """Return a derived text unit by ID, or ``None`` when it is absent."""
    return next(
        (unit for unit in iter_text_units(document, granularity=granularity) if unit["id"] == unit_id),
        None,
    )


def _iter_text_candidates(document: Mapping[str, Any], granularity: str) -> Iterator[dict[str, Any]]:
    for block, root_id, containers in _walk_addressable_blocks(document):
        kind = str(block.get("type", "unknown"))
        section = block.get("section_id")
        role = block.get("role")
        if "table_cell" in containers:
            continue
        if "unknown" in containers:
            continue
        if kind in {"table_cell", "table_header"}:
            # Cell content is emitted once by the owning table's row traversal.
            continue
        if kind == "list_item":
            # Its own text is emitted by the owning list; complex items expose
            # their child blocks instead of repeating an aggregate string.
            continue
        if kind == "paragraph":
            sentences = block.get("sentences")
            if granularity == "sentence" and isinstance(sentences, list) and sentences:
                for sentence in sentences:
                    if not isinstance(sentence, Mapping) or not isinstance(sentence.get("text"), str):
                        continue
                    yield _unit(
                        sentence.get("id"),
                        "sentence",
                        sentence["text"],
                        block,
                        root_id,
                        containers,
                        section,
                        sentence.get("position"),
                        sentence.get("hash"),
                        role,
                        segmented=True,
                        source_type="paragraph",
                    )
                continue
            text = _text_value(block)
            if text:
                yield _unit(
                    block.get("id"),
                    "paragraph",
                    text,
                    block,
                    root_id,
                    containers,
                    section,
                    block.get("position"),
                    block.get("hash"),
                    role,
                    segmented=False if granularity == "sentence" else None,
                )
            continue
        if kind == "list":
            for item in block.get("items", ()):
                if not isinstance(item, Mapping):
                    continue
                item_id = str(item.get("id", ""))
                text = _list_item_text(item)
                if not text:
                    continue
                if granularity == "sentence" and isinstance(item.get("sentences"), list):
                    for sentence in item["sentences"]:
                        if isinstance(sentence, Mapping) and isinstance(sentence.get("text"), str):
                            yield _unit(
                                sentence.get("id"),
                                "sentence",
                                sentence["text"],
                                item,
                                root_id,
                                (*containers, "list", "list_item"),
                                item.get("section_id", section),
                                sentence.get("position"),
                                sentence.get("hash"),
                                item.get("role"),
                                segmented=True,
                                source_type="list_item",
                            )
                    continue
                yield _unit(
                    item_id,
                    "list_item",
                    text,
                    item,
                    root_id,
                    (*containers, "list", "list_item"),
                    item.get("section_id", section),
                    item.get("position"),
                    item.get("hash"),
                    item.get("role"),
                    segmented=False if granularity == "sentence" else None,
                )
            continue
        if kind == "table":
            caption = block.get("caption")
            caption_text = _text_value(caption)
            cell_position_offset = 0
            if caption_text.strip():
                caption_sentences = block.get("caption_sentences")
                if granularity == "sentence" and isinstance(caption_sentences, list):
                    for sentence in caption_sentences:
                        if isinstance(sentence, Mapping) and isinstance(sentence.get("text"), str):
                            yield _unit(
                                sentence.get("id"),
                                "sentence",
                                sentence["text"],
                                block,
                                root_id,
                                (*containers, "table", "table_caption"),
                                section,
                                sentence.get("position"),
                                sentence.get("hash"),
                                role,
                                segmented=True,
                                source_type="table_caption",
                            )
                else:
                    yield _unit(
                        f"{block.get('id', '')}.caption",
                        "table_caption",
                        caption_text,
                        block,
                        root_id,
                        (*containers, "table"),
                        section,
                        1,
                        _sha256(caption_text),
                        role,
                        segmented=False if granularity == "sentence" else None,
                    )
                cell_position_offset = 1
            for cell_id, text, cell_position, cell_section, cell in _table_cells(block):
                if not text:
                    continue
                cell_type = "table_header" if isinstance(cell, Mapping) and cell.get("header") else "table_cell"
                yield _unit(
                    cell_id,
                    cell_type,
                    text,
                    cell,
                    root_id,
                    (*containers, "table", cell_type),
                    cell_section or section,
                    cell_position + cell_position_offset,
                    cell.get("hash") if isinstance(cell, Mapping) else None,
                    "complement",
                    segmented=False if granularity == "sentence" else None,
                )
            continue
        if kind == "image":
            seen_descriptions: set[str] = set()
            unit_position = 0
            emitted_caption = False
            for attr, unit_type in (
                ("alt", "image_alt"),
                ("title", "image_title"),
                ("caption", "image_caption"),
                ("credit", "image_credit"),
            ):
                text = block.get(attr)
                if isinstance(text, (list, tuple)):
                    text = _text_value({"type": "text", "content": text})
                if attr == "caption" and isinstance(text, str) and text:
                    caption_source = block.get("caption")
                    if isinstance(caption_source, (list, tuple)):
                        text = logical_text({"type": "caption", "content": caption_source}) or text
                if not isinstance(text, str) or not text.strip():
                    continue
                if text in seen_descriptions:
                    continue
                seen_descriptions.add(text)
                unit_position += 1
                unit_id = f"{block.get('id', '')}.{attr}"
                sentence_records = block.get(f"{attr}_sentences")
                if granularity == "sentence" and isinstance(sentence_records, list) and sentence_records:
                    if attr == "caption":
                        emitted_caption = True
                    for sentence in sentence_records:
                        if isinstance(sentence, Mapping) and isinstance(sentence.get("text"), str):
                            yield _unit(
                                sentence.get("id"),
                                "sentence",
                                sentence["text"],
                                block,
                                root_id,
                                (*containers, "image", unit_type),
                                section,
                                sentence.get("position"),
                                sentence.get("hash"),
                                role,
                                segmented=True,
                                source_type=unit_type,
                            )
                    continue
                yield _unit(
                    unit_id,
                    unit_type,
                    text,
                    block,
                    root_id,
                    (*containers, "image"),
                    section,
                    unit_position,
                    _sha256(text),
                    role,
                    segmented=False if granularity == "sentence" else None,
                )
                emitted_caption = emitted_caption or attr == "caption"
            if not emitted_caption and block.get("caption"):
                caption_text = _text_value({"type": "text", "content": block["caption"]})
                caption_text = logical_text({"type": "caption", "content": block["caption"]}) or caption_text
                if caption_text.strip() and caption_text not in seen_descriptions:
                    yield _unit(
                        f"{block.get('id', '')}.caption",
                        "image_caption",
                        caption_text,
                        block,
                        root_id,
                        (*containers, "image"),
                        section,
                        unit_position + 1,
                        _sha256(caption_text),
                        role,
                        segmented=False if granularity == "sentence" else None,
                    )
            continue
        if kind == "unknown" and block.get("content"):
            # Unknown fallbacks stay one complete unit. Their nested markup is
            # still present on the block for consumers that need more detail.
            text = _text_value(block)
            if text:
                yield _unit(
                    block.get("id"),
                    "unknown",
                    text,
                    block,
                    root_id,
                    containers,
                    section,
                    block.get("position"),
                    block.get("hash"),
                    role,
                    segmented=False if granularity == "sentence" else None,
                )
            continue
        if kind == "link" and isinstance(block.get("blocks"), list) and not block.get("text"):
            # Linked images and other nested structures expose their own text
            # units, rather than a duplicate aggregate link label.
            continue
        if kind == "audio":
            seen_descriptions: set[str] = set()
            for attr, unit_type in (
                ("aria_label", "audio_description"),
                ("title", "audio_description"),
                ("description", "audio_description"),
                ("transcript", "audio_transcript"),
            ):
                text = block.get(attr)
                if isinstance(text, str) and text.strip() and text not in seen_descriptions:
                    seen_descriptions.add(text)
                    yield _unit(
                        f"{block.get('id', '')}.{attr}",
                        unit_type,
                        text,
                        block,
                        root_id,
                        containers,
                        section,
                        1,
                        _sha256(text),
                        role,
                        segmented=False if granularity == "sentence" else None,
                    )
            continue
        if kind == "quote":
            if isinstance(block.get("blocks"), list):
                # Complex quotations expose their addressed child units rather
                # than repeating the complete quote aggregate.
                continue
            sentences = block.get("sentences")
            if granularity == "sentence" and isinstance(sentences, list) and sentences:
                for sentence in sentences:
                    if isinstance(sentence, Mapping) and isinstance(sentence.get("text"), str):
                        yield _unit(
                            sentence.get("id"),
                            "sentence",
                            sentence["text"],
                            block,
                            root_id,
                            containers,
                            section,
                            sentence.get("position"),
                            sentence.get("hash"),
                            role,
                            segmented=True,
                            source_type="quote",
                        )
                continue
            text = _text_value(block)
            if text:
                yield _unit(
                    block.get("id"),
                    "quote",
                    text,
                    block,
                    root_id,
                    containers,
                    section,
                    block.get("position"),
                    block.get("hash"),
                    role,
                    segmented=False if granularity == "sentence" else None,
                )
            continue
        if kind == "caption" and granularity == "sentence" and isinstance(block.get("sentences"), list):
            for sentence in block["sentences"]:
                if isinstance(sentence, Mapping) and isinstance(sentence.get("text"), str):
                    yield _unit(
                        sentence.get("id"),
                        "sentence",
                        sentence["text"],
                        block,
                        root_id,
                        containers,
                        section,
                        sentence.get("position"),
                        sentence.get("hash"),
                        role,
                        segmented=True,
                        source_type="caption",
                    )
            continue
        text = _text_value(block)
        if text:
            yield _unit(
                block.get("id"),
                kind,
                text,
                block,
                root_id,
                containers,
                section,
                block.get("position"),
                block.get("hash"),
                role,
                segmented=False if granularity == "sentence" else None,
            )


def _unit(
    unit_id: Any,
    kind: str,
    text: str,
    source: Mapping[str, Any],
    root_id: str,
    containers: tuple[str, ...],
    section_id: Any,
    position: Any,
    digest: Any,
    role: Any,
    *,
    segmented: bool | None,
    source_type: str | None = None,
) -> dict[str, Any]:
    unit = {
        "id": str(unit_id or ""),
        "type": kind,
        "block_id": root_id,
        "parent_block_id": source.get("parent_block_id") or source.get("id") or root_id,
        "section_id": section_id,
        "position": position if isinstance(position, int) else 1,
        "hash": str(digest or _sha256(text)),
        "text": text,
        "container_types": list(
            dict.fromkeys(
                value for value in (*containers, source.get("type"), kind) if isinstance(value, str) and value
            )
        ),
        "block_type": containers[0] if containers else str(source.get("type", kind)),
    }
    if role is not None:
        unit["role"] = role
    if source_type is not None:
        unit["source_type"] = source_type
    if segmented is not None:
        unit["segmented"] = segmented
    return unit


def _walk_addressable_blocks(
    document: Mapping[str, Any],
) -> Iterator[tuple[Mapping[str, Any], str, tuple[str, ...]]]:
    def walk(value: Any, root_id: str | None, containers: tuple[str, ...]):
        if isinstance(value, Mapping):
            kind = value.get("type")
            current_root = root_id or (str(value.get("id")) if value.get("id") else "")
            current_containers = (*containers, str(kind)) if isinstance(kind, str) else containers
            if isinstance(kind, str) and value is not document:
                yield value, current_root, containers
            if kind == "list":
                for item in value.get("items", ()):
                    if isinstance(item, Mapping):
                        yield item, current_root, current_containers
                        yield from walk(item.get("blocks", ()), current_root, (*current_containers, "list_item"))
                return
            if kind == "table":
                # Simple tables store their rows as string arrays; provide
                # derived cells without changing the persisted v5 schema.
                if isinstance(value.get("headers"), list):
                    for col_index, text in enumerate(value["headers"], 1):
                        yield {
                            "id": f"{value.get('id', current_root)}.r1.c{col_index}",
                            "type": "table_header",
                            "header": True,
                            "text": text,
                            "position": col_index,
                            "section_id": value.get("section_id"),
                            "parent_block_id": value.get("id"),
                        }, current_root, (*current_containers, "table")
                    row_offset = 1
                else:
                    row_offset = 0
                for row_index, row in enumerate(value.get("rows", ()), 1 + row_offset):
                    if isinstance(row, (list, tuple)):
                        for col_index, text in enumerate(row, 1):
                            yield {
                                "id": f"{value.get('id', current_root)}.r{row_index}.c{col_index}",
                                "type": "table_cell",
                                "text": text,
                                "position": col_index,
                                "section_id": value.get("section_id"),
                                "parent_block_id": value.get("id"),
                            }, current_root, (*current_containers, "table")
                        continue
                    if not isinstance(row, Mapping):
                        continue
                    for col_index, cell in enumerate(row.get("cells", ()), 1):
                        if not isinstance(cell, Mapping):
                            continue
                        cell_id = str(cell.get("id") or f"{value.get('id', current_root)}.r{row_index}.c{col_index}")
                        cell_view = dict(cell)
                        cell_view.setdefault("id", cell_id)
                        cell_view.setdefault("type", "table_header" if cell.get("header") else "table_cell")
                        cell_view.setdefault("position", col_index)
                        cell_view.setdefault("section_id", value.get("section_id"))
                        cell_view.setdefault("parent_block_id", value.get("id"))
                        yield cell_view, current_root, (*current_containers, "table")
                        yield from walk(cell.get("blocks", ()), current_root, (*current_containers, "table_cell"))
                return
            for key in ("blocks", "content"):
                child = value.get(key)
                if isinstance(child, (list, tuple, Mapping)):
                    yield from walk(child, current_root, current_containers)
            return
        if isinstance(value, (list, tuple)):
            for item in value:
                yield from walk(item, root_id, containers)

    yield from walk(document.get("blocks", ()), None, ())


def _list_item_text(item: Mapping[str, Any]) -> str:
    if isinstance(item.get("text"), str):
        return item["text"]
    # Complex items are traversed by their child blocks so each paragraph,
    # code sample, nested list, and image description keeps its own origin.
    return ""


def _table_cells(block: Mapping[str, Any]):
    row_index = 0
    unit_position = 0
    if isinstance(block.get("headers"), list):
        row_index = 1
        for col_index, value in enumerate(block["headers"], 1):
            unit_position += 1
            cell_id = f"{block.get('id', '')}.r1.c{col_index}"
            yield cell_id, _text_value(value), unit_position, block.get("section_id"), {"header": True}
    for row in block.get("rows", ()):
        row_index += 1
        if isinstance(row, (list, tuple)):
            for col_index, value in enumerate(row, 1):
                unit_position += 1
                cell_id = f"{block.get('id', '')}.r{row_index}.c{col_index}"
                yield cell_id, _text_value(value), unit_position, block.get("section_id"), {}
        elif isinstance(row, Mapping):
            for col_index, cell in enumerate(row.get("cells", ()), 1):
                if not isinstance(cell, Mapping):
                    continue
                unit_position += 1
                texts = [_text_value(child) for child in cell.get("blocks", ())]
                text = "\n\n".join(item for item in texts if item)
                cell_id = str(cell.get("id") or f"{block.get('id', '')}.r{row_index}.c{col_index}")
                yield cell_id, text, unit_position, cell.get("section_id", block.get("section_id")), cell


def _text_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, Mapping):
        return ""
    for key in ("sentences",):
        sentences = value.get(key)
        if isinstance(sentences, list) and sentences:
            return " ".join(str(s.get("text", "")) for s in sentences if isinstance(s, Mapping))
    text = value.get("text")
    if isinstance(text, str):
        return text
    kind = value.get("type")
    if kind == "image":
        return "\n".join(
            dict.fromkeys(
                s for key in ("alt", "title", "caption", "credit") if isinstance((s := value.get(key)), str) and s
            )
        )
    parts = []
    for key in ("blocks", "content", "items"):
        child = value.get(key)
        if isinstance(child, (list, tuple)):
            parts.extend(_text_value(item) for item in child)
    visible = "\n\n".join(part for part in parts if part)
    if visible:
        return visible
    accessible_name = value.get("aria_label")
    attributes = value.get("attributes")
    if not accessible_name and isinstance(attributes, Mapping):
        accessible_name = attributes.get("aria-label")
    return accessible_name if isinstance(accessible_name, str) else ""


def _validate_type_filter(value: Any, name: str) -> None:
    if value is not None and (
        not isinstance(value, (set, frozenset)) or any(not isinstance(item, str) for item in value)
    ):
        raise TypeError(f"{name} must be a set or frozenset of strings")


def _validate_filters(include, exclude, min_tokens, max_tokens, token_budget) -> None:
    _validate_type_filter(include, "include")
    _validate_type_filter(exclude, "exclude")
    for name, value in (("min_tokens", min_tokens), ("max_tokens", max_tokens), ("token_budget", token_budget)):
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise ValueError(f"{name} must be a non-negative integer")
    if min_tokens is not None and max_tokens is not None and min_tokens > max_tokens:
        raise ValueError("min_tokens cannot be greater than max_tokens")


def _matches_token_bounds(tokens, minimum, maximum) -> bool:
    if minimum is None and maximum is None:
        return True
    if tokens is None:
        raise ValueError("token filtering requires document token counts")
    return (minimum is None or tokens >= minimum) and (maximum is None or tokens <= maximum)


def _unit_tokens(document: Mapping[str, Any], unit_id: str) -> int | None:
    counts = document.get("token_counts")
    if isinstance(counts, Mapping):
        value = counts.get(unit_id)
        return value if isinstance(value, int) and not isinstance(value, bool) else None
    return None


def _require_counts_if_needed(document, minimum, maximum, budget) -> None:
    if any(value is not None for value in (minimum, maximum, budget)) and not isinstance(
        document.get("token_counts"), Mapping
    ):
        raise ValueError("token filtering requires document token counts")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _iter_top_blocks(document: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    blocks = document.get("blocks", [])
    if isinstance(blocks, (list, tuple)):
        yield from (block for block in blocks if isinstance(block, Mapping))


def _walk_blocks(value: Any, *, include_list_items: bool = False) -> Iterator[Mapping[str, Any]]:
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_blocks(item, include_list_items=include_list_items)
        return
    if isinstance(value, Mapping):
        if isinstance(value.get("type"), str):
            yield value
        if include_list_items:
            items = value.get("items")
            if isinstance(items, (list, tuple)):
                for item in items:
                    if isinstance(item, Mapping):
                        yield item
        for key, child in value.items():
            if key in {"sentences", "metadata"}:
                continue
            if key == "items" and isinstance(child, (list, tuple)):
                for item in child:
                    if isinstance(item, Mapping) and "blocks" in item:
                        yield from _walk_blocks(item["blocks"], include_list_items=include_list_items)
                continue
            if key in {"blocks", "content"} and isinstance(child, (list, tuple)):
                yield from _walk_blocks(child, include_list_items=include_list_items)
            elif key in {"blocks", "content"} and isinstance(child, Mapping):
                yield from _walk_blocks(child, include_list_items=include_list_items)
            elif key == "rows" and isinstance(child, (list, tuple)):
                for row in child:
                    if isinstance(row, Mapping):
                        for cell in row.get("cells", []):
                            if isinstance(cell, Mapping):
                                yield from _walk_blocks(cell, include_list_items=include_list_items)
