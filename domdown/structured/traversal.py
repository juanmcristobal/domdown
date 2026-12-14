"""Lightweight logical-block traversal over the experimental structured output."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class LogicalBlock:
    """A non-owning view of one logical block in document order.

    ``block`` is the original serialized mapping, so inline detail and nested
    table/list/quote structure remain available to downstream consumers.
    ``wrappers`` retains the original transparent wrapper mappings and their
    attributes when a block is projected through a structurally transparent
    container.
    """

    index: int
    block: Mapping[str, Any]
    wrappers: tuple[Mapping[str, Any], ...] = ()

    @property
    def type(self) -> str:
        return str(self.block.get("type", "unknown"))

    @property
    def is_narrative(self) -> bool:
        return self.type == "text"

    @property
    def text(self) -> str | None:
        return logical_text(self.block)


def iter_logical_blocks(document: Mapping[str, Any]) -> Iterator[LogicalBlock]:
    """Yield logical units in document order without mutating the document.

    Attributed ``span`` nodes that contain recognized flow blocks are
    transparent wrappers: their existing child blocks are yielded in place,
    with the wrapper mappings attached to each view. Other unknown structures,
    including MathML, and nested table/list/quote/preformatted structures stay
    atomic and are never emitted a second time.
    """

    blocks = document.get("blocks", ())
    if not isinstance(blocks, (list, tuple)):
        raise TypeError("document['blocks'] must be a list or tuple")
    index = 0
    for block in blocks:
        if isinstance(block, Mapping):
            for candidate, wrappers in _project_block(block):
                if _is_empty_text_unit(candidate):
                    for atom in _empty_text_atoms(candidate):
                        yield LogicalBlock(index=index, block=atom, wrappers=wrappers)
                        index += 1
                    continue
                yield LogicalBlock(index=index, block=candidate, wrappers=wrappers)
                index += 1


_TRANSPARENT_FLOW_WRAPPERS = {"span"}
_NARRATIVE_BLOCK_TYPES = {"text", "heading", "caption"}
_MIN_TRANSPARENT_FLOW_BLOCKS = 2


def _project_block(
    block: Mapping[str, Any],
    wrappers: tuple[Mapping[str, Any], ...] = (),
) -> Iterator[tuple[Mapping[str, Any], tuple[Mapping[str, Any], ...]]]:
    if _is_transparent_flow_wrapper(block):
        nested_wrappers = (*wrappers, block)
        for child in block.get("content", ()):
            if isinstance(child, Mapping):
                yield from _project_block(child, nested_wrappers)
        return
    yield block, wrappers


def _is_transparent_flow_wrapper(block: Mapping[str, Any]) -> bool:
    """Recognize a narrow invalid-inline-tag pattern containing flow blocks.

    Only ``span`` is eligible. It must contain at least two typed narrative
    blocks (directly or through another eligible span). A lone text block next
    to an image is commonly author/byline metadata, so it remains atomic.
    Other unknown elements are not traversed, and atomic structures are never
    inspected for narrative descendants. This covers block-level CMS wrappers
    without opening every unknown subtree.
    """

    if block.get("type") != "unknown" or str(block.get("tag", "")).lower() not in _TRANSPARENT_FLOW_WRAPPERS:
        return False
    content = block.get("content")
    if not isinstance(content, (list, tuple)):
        return False
    return _flow_narrative_count(content) >= _MIN_TRANSPARENT_FLOW_BLOCKS


def _flow_narrative_count(content: Any) -> int:
    if not isinstance(content, (list, tuple)):
        return 0
    return sum(
        _narrative_flow_count(child)
        for child in content
        if isinstance(child, Mapping)
    )


def _narrative_flow_count(block: Mapping[str, Any]) -> int:
    kind = block.get("type")
    if kind in _NARRATIVE_BLOCK_TYPES:
        return 1
    if kind in {"table", "list", "quote", "preformatted", "image"}:
        return 0
    if kind == "unknown" and str(block.get("tag", "")).lower() not in _TRANSPARENT_FLOW_WRAPPERS:
        return 0
    if kind == "unknown":
        count = _flow_narrative_count(block.get("content"))
        return count if count >= _MIN_TRANSPARENT_FLOW_BLOCKS else 0
    return 0


def logical_text(block: Mapping[str, Any]) -> str | None:
    """Reconstruct text for a logical textual unit; return ``None`` if atomic.

    Only paragraph, heading, caption, and exact preformatted text are directly
    exposed. Quotes, tables, lists, images, and unknown structures are atomic;
    consumers can inspect their original nested block via ``LogicalBlock.block``.
    """

    kind = block.get("type")
    if kind == "preformatted":
        value = block.get("text")
        return value if isinstance(value, str) else ""
    if kind in {"text", "heading", "caption"}:
        # The extractor trims ordinary paragraph edge whitespace before
        # serialization. Do not trim again here: whitespace and hard breaks
        # inside inline code are data and may occur at either edge.
        content = block.get("content", [])
        text = _inline_text(content)
        first = _edge_content_item(content, reverse=False)
        last = _edge_content_item(content, reverse=True)
        if not _preserves_edge_whitespace(first):
            text = text.lstrip(" \t\f\v\r")
        if not _preserves_edge_whitespace(last):
            text = text.rstrip(" \t\f\v\r")
        return text


def _edge_content_item(value: Any, *, reverse: bool) -> Any:
    if not isinstance(value, (list, tuple)):
        return value
    items = reversed(value) if reverse else iter(value)
    for item in items:
        rendered = _inline_text(item)
        if rendered:
            return item
    return None


def _preserves_edge_whitespace(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    if value.get("type") == "break":
        return value.get("kind") != "word"
    return value.get("type") == "inline_code"
    return None


def _is_empty_text_unit(block: Mapping[str, Any]) -> bool:
    if block.get("type") not in {"text", "heading", "caption"}:
        return False
    text = logical_text(block)
    return text is not None and not text.strip()


def _empty_text_atoms(block: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """Retain meaningful non-text inline structures from an empty text unit."""

    content = block.get("content", ())
    if not isinstance(content, (list, tuple)):
        return
    for item in content:
        if not isinstance(item, Mapping):
            continue
        kind = item.get("type")
        if kind in {"image", "break", "link", "unknown"}:
            yield item
        elif kind == "inline_code":
            value = item.get("text")
            nested = item.get("content")
            if (isinstance(value, str) and value) or _contains_hard_break(nested):
                yield item


def _contains_hard_break(value: Any) -> bool:
    if isinstance(value, Mapping):
        if value.get("type") == "break" and value.get("kind") != "word":
            return True
        return any(_contains_hard_break(child) for child in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_hard_break(child) for child in value)
    return False


def _inline_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        text = "".join(_inline_text(item) for item in value)
        # A hard HTML line break is represented as a newline. Whitespace at
        # either edge of that break is layout, not a second visible separator.
        return re.sub(r"[\t\f\v ]*\n[\t\f\v ]*", "\n", text)
    if not isinstance(value, Mapping):
        return ""
    kind = value.get("type")
    if kind == "break":
        return "" if value.get("kind") == "word" else "\n"
    if kind == "image":
        return ""
    if kind == "inline_code" and isinstance(value.get("text"), str):
        return str(value["text"])
    if "content" in value:
        return _inline_text(value["content"])
    return ""
