"""Optional local token counting for semantic documents."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from .consumption import _iter_text_candidates, _text_value, _walk_addressable_blocks, iter_links

Tokenizer = str | Callable[[str], Any]


def add_token_counts(
    document: dict[str, Any],
    tokenizer: Tokenizer,
    *,
    tokenizer_name: str | None = None,
) -> None:
    """Attach optional tokenizer metadata and a compact ID-to-count index."""
    counter, name, implementation, implementation_version = _resolve_tokenizer(
        tokenizer, tokenizer_name
    )
    counts: dict[str, int] = {}

    # Counts for addressable semantic blocks, including parent containers.
    for block, _, _ in _walk_addressable_blocks(document):
        block_id = block.get("id")
        if isinstance(block_id, str) and block_id:
            counts[block_id] = counter(_block_text(block))

    # Derived text units add sentence, image-description, and simple-table-cell IDs.
    for granularity in ("block", "sentence"):
        for unit in _iter_text_candidates(document, granularity):
            counts[unit["id"]] = counter(unit["text"])
    for link in iter_links(document):
        counts[link["id"]] = counter(str(link.get("text", "")))

    units = list(_iter_text_candidates(document, "block"))
    total_text = "\n\n".join(unit["text"] for unit in units)
    document["tokenization"] = {
        "tokenizer": name,
        "implementation": implementation,
        "version": implementation_version,
        "policy_version": 1,
        "unit_text": "returned semantic text; Unicode preserved; no metadata/IDs/hashes or image payloads",
        "document_separator": "two LF characters between default block-granularity text units",
        "budget_semantics": "sum of individual unit counts, not retokenized concatenation",
    }
    document["total_tokens"] = counter(total_text)
    document["token_counts"] = counts


def _resolve_tokenizer(tokenizer: Tokenizer, tokenizer_name: str | None):
    if isinstance(tokenizer, str):
        if tokenizer_name is not None:
            raise ValueError("tokenizer_name is only used with a callable tokenizer")
        try:
            import tiktoken
        except ImportError as exc:
            raise ImportError(
                "Token counting by name requires the optional 'tiktoken' dependency; "
                "install it with `pip install 'domdown[tokens]'`."
            ) from exc
        try:
            encoding = tiktoken.get_encoding(tokenizer)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Unsupported tiktoken encoding: {tokenizer!r}") from exc
        return (
            lambda text: len(encoding.encode(text)),
            tokenizer,
            "tiktoken",
            _package_version("tiktoken"),
        )
    if not callable(tokenizer):
        raise TypeError("tokenizer must be an encoding name, callable, or None")
    name = tokenizer_name or getattr(tokenizer, "tokenizer_name", None) or getattr(tokenizer, "__name__", None)
    if not isinstance(name, str) or not name.strip() or name == "<lambda>":
        raise ValueError("A callable tokenizer requires tokenizer_name='stable-name'")
    implementation = f"callable:{getattr(tokenizer, '__module__', 'custom')}"

    def count(text: str) -> int:
        result = tokenizer(text)
        if isinstance(result, bool):
            raise TypeError("custom tokenizer must return a token sequence or non-negative integer")
        if isinstance(result, int):
            value = result
        elif isinstance(result, str):
            raise TypeError("custom tokenizer must return tokens, not a string")
        elif isinstance(result, (Sequence, set, frozenset)):
            value = len(result)
        else:
            try:
                value = len(list(result))
            except TypeError as exc:
                raise TypeError(
                    "custom tokenizer must return a token sequence or non-negative integer"
                ) from exc
        if value < 0:
            raise ValueError("custom tokenizer returned a negative token count")
        return value

    return count, name.strip(), implementation, "custom"


def _package_version(package: str) -> str:
    try:
        return version(package)
    except PackageNotFoundError:
        return "unknown"


def _block_text(block: Mapping[str, Any]) -> str:
    kind = block.get("type")
    if kind == "table":
        rows: list[str] = []
        headers = block.get("headers")
        if isinstance(headers, list):
            rows.append("\t".join(_text_value(value) for value in headers))
        for row in block.get("rows", ()):
            if isinstance(row, (list, tuple)):
                rows.append("\t".join(_text_value(value) for value in row))
            elif isinstance(row, Mapping):
                values = []
                for cell in row.get("cells", ()):
                    if not isinstance(cell, Mapping):
                        continue
                    values.append("\n\n".join(
                        text for text in (_text_value(child) for child in cell.get("blocks", ())) if text
                    ))
                rows.append("\t".join(values))
        caption = _text_value(block.get("caption"))
        if caption:
            rows.append(caption)
        return "\n".join(rows)
    return _text_value(block)
