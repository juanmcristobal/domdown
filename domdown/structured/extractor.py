"""Extract ordered structural blocks from an already prepared BeautifulSoup DOM."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag

_TRANSPARENT_CONTAINERS = {"html", "body", "main", "article", "section", "div", "header", "footer"}
_TEXT_BLOCKS = {"p"}
_HEADING_RE = re.compile(r"h([1-6])\Z", re.I)
_LANGUAGE_RE = re.compile(r"(?:^|[-_])(language|lang|highlight-source)-([a-z0-9_+#.-]+)\Z", re.I)
_INLINE_TAGS = {
    "a",
    "abbr",
    "b",
    "bdi",
    "bdo",
    "cite",
    "code",
    "del",
    "em",
    "i",
    "ins",
    "kbd",
    "mark",
    "q",
    "s",
    "samp",
    "small",
    "span",
    "strong",
    "sub",
    "sup",
    "time",
    "u",
    "var",
    "wbr",
    "br",
}
_SKIP_TAGS = {"script", "style", "noscript", "template"}


def extract_blocks(root: BeautifulSoup | Tag) -> list[dict[str, Any]]:
    """Return an ordered block tree for the supplied post-clean DOM root."""

    if (
        isinstance(root, Tag)
        and root.name.lower() not in _TRANSPARENT_CONTAINERS | {"[document]"}
        and not _is_inline(root)
    ):
        return _block(root)
    return _flow(root)


def _flow(parent: BeautifulSoup | Tag) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    inline: list[Any] = []

    def flush_inline() -> None:
        content = _trim_content(_merge_text(inline))
        inline.clear()
        if content:
            blocks.append({"type": "text", "content": content})

    for child in parent.children:
        if isinstance(child, NavigableString):
            _append_text(inline, str(child))
            continue
        if not isinstance(child, Tag) or child.name in _SKIP_TAGS:
            continue
        name = child.name.lower()
        if name in _TRANSPARENT_CONTAINERS:
            flush_inline()
            blocks.extend(_flow(child))
        elif _is_inline(child):
            inline.extend(_inline_node(child))
        else:
            flush_inline()
            blocks.extend(_block(child))
    flush_inline()
    return blocks


def _block(node: Tag) -> list[dict[str, Any]]:
    name = node.name.lower()
    heading = _HEADING_RE.fullmatch(name)
    if heading:
        return _textual_block(node, "heading", level=int(heading.group(1)))
    if name in _TEXT_BLOCKS:
        return _textual_block(node, "text")
    if name == "pre":
        links = [
            {"href": str(anchor.get("href")), "text": anchor.get_text("", strip=False)}
            for anchor in node.find_all("a")
            if anchor.get("href")
        ]
        block = {"type": "preformatted", **_language_hint(node), "text": _preformatted_text(node)}
        if links:
            block["links"] = links
        return [block]
    if name in {"ul", "ol"}:
        return [_list_block(node)]
    if name == "table":
        return [_table_block(node)]
    if name == "blockquote":
        return [{"type": "quote", "blocks": _flow(node)}]
    if name == "figcaption":
        return _textual_block(node, "caption")
    if name == "figure":
        return _figure_block(node)
    if name == "picture":
        return [_picture_block(node)]
    if name == "img":
        return [_image_block(node)]
    if name in {"br", "hr"}:
        if name == "br":
            return [{"type": "break", **({"attributes": _attributes(node)} if node.attrs else {})}]
        return [{"type": "unknown", "tag": name, "attributes": _attributes(node), "html": str(node)}]

    # Unknown block tags retain their wrapper and attributes while known nested
    # structures, especially <pre>, remain separately typed and ordered.
    return [{"type": "unknown", "tag": name, "attributes": _attributes(node), "content": _flow(node)}]


def _textual_block(node: Tag, kind: str, **fields: Any) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    inline: list[Any] = []

    def flush() -> None:
        content = _trim_content(_merge_text(inline))
        inline.clear()
        if content:
            blocks.append({"type": kind, **fields, "content": content})

    for child in node.children:
        if isinstance(child, NavigableString):
            _append_text(inline, str(child))
        elif isinstance(child, Tag) and child.name == "a" and child.find("img") is not None:
            flush()
            blocks.extend(_inline_node(child))
        elif isinstance(child, Tag) and not _is_inline(child):
            flush()
            blocks.extend(_block(child))
        elif isinstance(child, Tag) and child.name not in _SKIP_TAGS:
            inline.extend(_inline_node(child))
    flush()
    return blocks


def _inline_node(node: Tag) -> list[Any]:
    name = node.name.lower()
    if name in _SKIP_TAGS:
        return []
    if name == "span" and not node.attrs:
        return _inline_content(node)
    if name == "a":
        # Preserve linked images without duplicating their content. The image
        # carries the linked destination as a separate optional field.
        if node.find("img") is not None:
            items = _inline_content(node)
            for item in items:
                if isinstance(item, dict) and item.get("type") == "image":
                    _copy_attr(node, item, "href", target_name="link_href")
            return items
        result: dict[str, Any] = {"type": "link", "content": _inline_content(node)}
        _copy_attr(node, result, "href")
        _copy_attr(node, result, "title")
        return [result]
    if name in {"code", "kbd", "samp"} and node.find("a") is not None:
        # A linked token inside inline code remains inline content; the link
        # destination is preserved on the nested link rather than flattening
        # the whole code element into a string.
        return [{"type": "inline_code", "content": _inline_content(node)}]
    if name in {"code", "kbd", "samp"}:
        return [{"type": "inline_code", "text": _inline_code_text(node)}]
    if name in {"strong", "b"}:
        return [{"type": "strong", "content": _inline_content(node)}]
    if name in {"em", "i"}:
        return [{"type": "emphasis", "content": _inline_content(node)}]
    if name in {"del", "s"}:
        return [{"type": "deleted", "content": _inline_content(node)}]
    if name == "ins":
        return [{"type": "inserted", "content": _inline_content(node)}]
    if name in {"small", "sub", "sup"}:
        kind = {"small": "small", "sub": "subscript", "sup": "superscript"}[name]
        result = {"type": kind, "content": _inline_content(node)}
        attributes = _attributes(node)
        if attributes:
            result["attributes"] = attributes
        return [result]
    if name == "img":
        return [_image_block(node)]
    if name == "br":
        return [{"type": "break", **({"attributes": _attributes(node)} if node.attrs else {})}]
    if name == "wbr":
        return [{"type": "break", "kind": "word"}]
    return [{"type": "unknown", "tag": name, "attributes": _attributes(node), "content": _inline_content(node)}]


def _inline_content(node: Tag) -> list[Any]:
    content: list[Any] = []
    for child in node.children:
        if isinstance(child, NavigableString):
            _append_text(content, str(child))
        elif isinstance(child, Tag) and child.name not in _SKIP_TAGS:
            content.extend(_inline_node(child))
    # Whitespace at an inline wrapper's edges separates adjacent words in the
    # parent flow (for example ``<strong>one </strong>two``). Only the owning
    # block may trim its outer whitespace.
    return _merge_text(content)


def _list_block(node: Tag) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "list", "ordered": node.name.lower() == "ol", "items": []}
    if node.name.lower() == "ol" and node.get("start") is not None:
        result["start"] = _integer_attr(node, "start")
    items: list[dict[str, Any]] = []
    loose_content: list[dict[str, Any]] = []
    for child in node.children:
        if isinstance(child, Tag) and child.name.lower() == "li":
            items.append({"blocks": _flow(child)})
        elif isinstance(child, Tag) and child.name.lower() in {"ul", "ol"}:
            items.append({"blocks": [_list_block(child)]})
        elif isinstance(child, NavigableString) and str(child).strip():
            loose_content.append({"type": "text", "content": [re.sub(r"\s+", " ", str(child)).strip()]})
        elif isinstance(child, Tag) and child.name not in _SKIP_TAGS:
            loose_content.extend(_block(child))
    result["items"] = items
    if loose_content:
        result["content"] = loose_content
    return result


def _table_block(node: Tag) -> dict[str, Any]:
    rows = []
    for row in node.find_all("tr"):
        if not isinstance(row, Tag) or _nearest_ancestor(row, "table") is not node:
            continue
        group = row.parent.name.lower() if isinstance(row.parent, Tag) else None
        cells = []
        for cell in row.find_all(["th", "td"], recursive=False):
            cell_data: dict[str, Any] = {
                "header": cell.name.lower() == "th",
                "blocks": _flow(cell),
            }
            for attr in ("rowspan", "colspan", "scope", "headers"):
                _copy_attr(cell, cell_data, attr, integer=attr in {"rowspan", "colspan"})
            cells.append(cell_data)
        row_data: dict[str, Any] = {"cells": cells}
        if group in {"thead", "tbody", "tfoot"}:
            row_data["group"] = group
        rows.append(row_data)
    result: dict[str, Any] = {"type": "table", "rows": rows}
    caption = node.find("caption", recursive=False)
    if isinstance(caption, Tag):
        result["caption"] = _inline_content(caption)
    return result


def _picture_block(node: Tag) -> dict[str, Any]:
    image = node.find("img")
    result = _image_block(image) if isinstance(image, Tag) else {"type": "image", "alt": ""}
    sources = []
    for source in node.find_all("source"):
        source_data = _attributes(source)
        if source_data:
            sources.append(source_data)
    if sources:
        result["sources"] = sources
    return result


def _figure_block(node: Tag) -> list[dict[str, Any]]:
    """Keep a figure's image and caption together across layout wrappers."""

    caption = node.find("figcaption")
    images = node.find_all("img")
    if not images:
        return _flow(node)

    associate_caption = len(images) == 1 and isinstance(caption, Tag)
    if associate_caption:
        caption_content = _figure_caption_content(caption)
        image_blocks = [_image_in_figure(images[0])]
        if caption_content:
            image_blocks[0]["caption"] = caption_content
    else:
        image_blocks = [_image_in_figure(image) for image in images]
    return _figure_ordered_content(node, image_blocks, caption if associate_caption else None)


def _figure_caption_content(node: Tag) -> list[Any]:
    content: list[Any] = []
    for child in node.children:
        if isinstance(child, NavigableString):
            _append_text(content, str(child))
        elif isinstance(child, Tag) and child.name not in _SKIP_TAGS:
            if _is_inline(child):
                content.extend(_inline_node(child))
            else:
                for block in _block(child):
                    if block.get("type") == "caption":
                        content.extend(block.get("content", ()))
                    elif block.get("type") == "text":
                        content.extend(block.get("content", ()))
                    else:
                        content.append(block)
    return _trim_content(_merge_text(content))


def _figure_ordered_content(node: Tag, image_blocks: list[dict[str, Any]], caption: Tag | None) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    image_index = 0

    def visit(parent: Tag) -> None:
        nonlocal image_index
        inline: list[Any] = []

        def flush_inline() -> None:
            content = _trim_content(_merge_text(inline))
            inline.clear()
            if content:
                blocks.append({"type": "text", "content": content})

        for child in parent.children:
            if isinstance(child, NavigableString):
                _append_text(inline, str(child))
                continue
            if not isinstance(child, Tag) or child.name in _SKIP_TAGS:
                continue
            if child.name.lower() == "img":
                flush_inline()
                if image_index < len(image_blocks):
                    blocks.append(image_blocks[image_index])
                    image_index += 1
                continue
            if caption is not None and child is caption:
                continue
            if caption is not None and caption in child.descendants:
                flush_inline()
                visit(child)
                continue
            if child.name.lower() == "picture" and child.find("img") is not None:
                flush_inline()
                if image_index < len(image_blocks):
                    # Preserve responsive source metadata from the existing
                    # picture abstraction while keeping its image in order.
                    picture = _picture_block(child)
                    picture.update({key: value for key, value in image_blocks[image_index].items() if key == "caption"})
                    blocks.append(picture)
                    image_index += 1
                continue
            if child.name.lower() == "a" and child.find("img") is not None:
                flush_inline()
                linked_images = [
                    item for item in _inline_node(child) if isinstance(item, dict) and item.get("type") == "image"
                ]
                for linked_image in linked_images:
                    if image_index < len(image_blocks):
                        image_blocks[image_index].update(linked_image)
                        blocks.append(image_blocks[image_index])
                        image_index += 1
                continue
            if child.find("img") is not None:
                flush_inline()
                visit(child)
            elif caption is None and child.name.lower() == "figcaption":
                flush_inline()
                blocks.extend(_block(child))
            elif caption is None and child.find("figcaption") is not None:
                flush_inline()
                visit(child)
            elif _is_inline(child):
                inline.extend(_inline_node(child))
            elif child.name.lower() in _TRANSPARENT_CONTAINERS:
                flush_inline()
                blocks.extend(_flow(child))
            else:
                flush_inline()
                blocks.extend(_block(child))
        flush_inline()

    visit(node)
    if image_index < len(image_blocks):
        blocks.extend(image_blocks[image_index:])
    return blocks


def _image_in_figure(node: Tag) -> dict[str, Any]:
    picture = node.find_parent("picture")
    if isinstance(picture, Tag):
        result = _picture_block(picture)
    else:
        result = _image_block(node)
    anchor = node.find_parent("a")
    if isinstance(anchor, Tag):
        _copy_attr(anchor, result, "href", target_name="link_href")
    return result


def _image_block(node: Tag) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "image"}
    for attr in ("src", "alt", "title", "srcset", "width", "height"):
        _copy_attr(node, result, attr, integer=attr in {"width", "height"})
    if "alt" not in result:
        result["alt"] = ""
    return result


def _language_hint(node: Tag) -> dict[str, str]:
    code = node.find("code", recursive=False)
    for candidate in (code, node):
        if not isinstance(candidate, Tag):
            continue
        data_language = candidate.get("data-language")
        if data_language:
            return {"language_hint": str(data_language).strip()}
        classes = candidate.get("class") or ()
        if not isinstance(classes, (list, tuple)):
            classes = str(classes).split()
        for token in classes:
            match = _LANGUAGE_RE.search(str(token))
            if match:
                return {"language_hint": match.group(2)}
    return {}


def _preformatted_text(node: Tag) -> str:
    code = node.find("code", recursive=False)
    source = code if isinstance(code, Tag) else node
    return source.get_text("", strip=False)


def _inline_code_text(node: Tag) -> str:
    """Return inline code text in DOM order, retaining hard breaks losslessly."""

    parts: list[str] = []

    def append_children(parent: Tag) -> None:
        for child in parent.children:
            if isinstance(child, NavigableString):
                parts.append(str(child))
            elif isinstance(child, Tag) and child.name.lower() not in _SKIP_TAGS:
                name = child.name.lower()
                if name == "br":
                    parts.append("\n")
                elif name != "wbr":
                    append_children(child)

    append_children(node)
    return "".join(parts)


def _is_inline(node: Tag) -> bool:
    if node.name.lower() in _INLINE_TAGS:
        return not any(
            isinstance(descendant, Tag) and _is_block_element(descendant) for descendant in node.find_all(True)
        )
    return False


def _is_block_element(node: Tag) -> bool:
    if node.name.lower() in _TRANSPARENT_CONTAINERS:
        return True
    return node.name.lower() not in _INLINE_TAGS and node.name.lower() not in _SKIP_TAGS


def _append_text(target: list[Any], value: str) -> None:
    normalized = re.sub(r"\s+", " ", value)
    if normalized:
        target.append(normalized)


def _merge_text(content: list[Any]) -> list[Any]:
    result: list[Any] = []
    for item in content:
        if isinstance(item, str):
            if result and isinstance(result[-1], str):
                result[-1] += item
            else:
                result.append(item)
        else:
            result.append(item)
    return result


def _trim_content(content: list[Any]) -> list[Any]:
    result = list(content)
    while result and isinstance(result[0], str):
        result[0] = result[0].lstrip()
        if result[0]:
            break
        result.pop(0)
    while result and isinstance(result[-1], str):
        result[-1] = result[-1].rstrip()
        if result[-1]:
            break
        result.pop()
    return result


def _attributes(node: Tag) -> dict[str, Any]:
    result = {}
    for name, value in node.attrs.items():
        result[str(name)] = (
            [str(item) for item in value] if isinstance(value, (tuple, list)) else ("" if value is None else str(value))
        )
    return result


def _copy_attr(
    node: Tag,
    target: dict[str, Any],
    name: str,
    *,
    integer: bool = False,
    target_name: str | None = None,
) -> None:
    if not node.has_attr(name):
        return
    value = node.get(name)
    if integer:
        try:
            target[target_name or name] = int(value)
            return
        except (TypeError, ValueError):
            pass
    target[target_name or name] = str(value) if not isinstance(value, (tuple, list)) else [str(item) for item in value]


def _integer_attr(node: Tag, name: str) -> int | str:
    try:
        return int(node.get(name))
    except (TypeError, ValueError):
        return str(node.get(name))


def _nearest_ancestor(node: Tag, name: str) -> Tag | None:
    for parent in node.parents:
        if isinstance(parent, Tag) and parent.name.lower() == name:
            return parent
    return None
