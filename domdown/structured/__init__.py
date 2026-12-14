"""Experimental HTML-to-JSON structured extraction API.

This module is experimental; its schema is versioned independently from
DomDown's existing Markdown output.
"""

from .models import SCHEMA_VERSION, StructuredDocument
from .pipeline import html_to_json
from .pipeline import html_to_semantic_json
from .consumption import (
    get_block,
    get_sentence,
    get_text_unit,
    iter_complements,
    iter_blocks,
    iter_paragraphs,
    iter_sentences,
    iter_text_units,
    iter_links,
)
from .semantic import structured_to_semantic_json
from .traversal import LogicalBlock, iter_logical_blocks, logical_text

__all__ = [
    "SCHEMA_VERSION",
    "StructuredDocument",
    "LogicalBlock",
    "html_to_json",
    "html_to_semantic_json",
    "structured_to_semantic_json",
    "iter_logical_blocks",
    "logical_text",
    "iter_paragraphs",
    "iter_sentences",
    "iter_complements",
    "iter_blocks",
    "iter_text_units",
    "iter_links",
    "get_block",
    "get_sentence",
    "get_text_unit",
]
