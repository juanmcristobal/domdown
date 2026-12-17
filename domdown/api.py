"""Public entry points for HTML to Markdown conversion."""

from typing import Any

from ._core import DomdownOptions, ExtractionCriteria
from ._pipeline import HtmlToMarkdownPipeline
from .structured.pipeline import html_to_semantic_json
from .structured.tokenization import Tokenizer


def html_to_markdown(
    html: str,
    options: DomdownOptions | None = None,
    *,
    criteria: ExtractionCriteria | dict | str | None = None,
) -> str:
    """Convert raw HTML into a cleaned Markdown document.

    When frontmatter emission is enabled, the returned string includes the
    rendered frontmatter block followed by the cleaned Markdown body.
    """

    result = HtmlToMarkdownPipeline(options=options).run(html, criteria=criteria)
    return result.document or result.markdown


def document(
    html: str,
    options: DomdownOptions | None = None,
    *,
    criteria: ExtractionCriteria | dict | str | None = None,
    language: str | None = None,
    segment_sentences: bool = True,
    detailed: bool = False,
    omit_embedded_image_data: bool = False,
    document_id: str | None = None,
    tokenizer: Tokenizer | None = None,
    tokenizer_name: str | None = None,
    text_format: str = "plain",
) -> dict[str, Any]:
    """Convert HTML into semantic JSON with plain or Markdown text values."""
    return html_to_semantic_json(
        html,
        options=options,
        criteria=criteria,
        language=language,
        segment_sentences=segment_sentences,
        detailed=detailed,
        omit_embedded_image_data=omit_embedded_image_data,
        document_id=document_id,
        tokenizer=tokenizer,
        tokenizer_name=tokenizer_name,
        text_format=text_format,
    )
