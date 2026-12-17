from __future__ import annotations

from ._core import (
    CriteriaError,
    DomdownOptions,
    ExtractionCriteria,
    ExtractionPlan,
    ExtractionTrace,
    HtmlMetadata,
    HtmlToMarkdownResult,
)
from ._pipeline import HtmlToMarkdownPipeline
from ._version import DOMDOWN_VERSION
from .api import document, html_to_markdown
from .site_criteria import SITE_CRITERIA

__version__ = DOMDOWN_VERSION

__all__ = [
    "__version__",
    "DomdownOptions",
    "HtmlMetadata",
    "HtmlToMarkdownResult",
    "HtmlToMarkdownPipeline",
    "html_to_markdown",
    "document",
    "CriteriaError",
    "ExtractionCriteria",
    "ExtractionPlan",
    "ExtractionTrace",
    "SITE_CRITERIA",
]
