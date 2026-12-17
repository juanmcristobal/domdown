"""Experimental HTML-to-JSON entry point."""

from __future__ import annotations

from typing import Any

from .._core import DomdownOptions, ExtractionCriteria
from .._pipeline import HtmlToMarkdownPipeline
from .models import StructuredDocument
from .semantic import structured_to_semantic_json
from .serializer import serialize_context
from .tokenization import Tokenizer


def html_to_json(
    html: str,
    options: DomdownOptions | None = None,
    *,
    criteria: ExtractionCriteria | dict[str, Any] | str | None = None,
    omit_embedded_image_data: bool = False,
) -> StructuredDocument:
    """Extract ordered typed blocks from DomDown's prepared HTML DOM.

    The function shares parsing, preparation, metadata, criteria, cleanup,
    adapters, and URL preservation with the Markdown pipeline. It stops before
    Markdown rendering and returns a JSON-compatible dictionary.
    """

    if not isinstance(omit_embedded_image_data, bool):
        raise TypeError("omit_embedded_image_data must be a bool")
    pipeline = HtmlToMarkdownPipeline(options=options)
    context, _ = pipeline._prepare_context(html, criteria)
    document = serialize_context(context)
    if omit_embedded_image_data:
        _omit_embedded_image_data(document["blocks"])
    return document


def html_to_semantic_json(
    html: str,
    options: DomdownOptions | None = None,
    *,
    criteria: ExtractionCriteria | dict[str, Any] | str | None = None,
    language: str | None = None,
    segment_sentences: bool = True,
    detailed: bool = False,
    omit_embedded_image_data: bool = False,
    document_id: str | None = None,
    tokenizer: Tokenizer | None = None,
    tokenizer_name: str | None = None,
    text_format: str = "plain",
) -> dict[str, Any]:
    """Prepare HTML once, then return the experimental semantic projection."""

    structured = html_to_json(
        html,
        options=options,
        criteria=criteria,
        omit_embedded_image_data=omit_embedded_image_data,
    )
    return structured_to_semantic_json(
        structured,
        language=language,
        segment_sentences=segment_sentences,
        detailed=detailed,
        document_id=document_id,
        tokenizer=tokenizer,
        tokenizer_name=tokenizer_name,
        text_format=text_format,
    )


def _omit_embedded_image_data(value: Any) -> None:
    if isinstance(value, dict):
        if (
            value.get("type") == "image"
            and isinstance(value.get("src"), str)
            and value["src"].lower().startswith("data:")
        ):
            value["src"] = None
            value["src_omitted"] = "data_uri"
        for child in value.values():
            _omit_embedded_image_data(child)
    elif isinstance(value, list):
        for child in value:
            _omit_embedded_image_data(child)
