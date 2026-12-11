"""Deterministic, JSON-serializable tools for exploring DomDown documents.

These functions use DomDown's public pipeline and the same BeautifulSoup/lxml
parser and SoupSieve selectors as the extraction stages. They never fetch URLs.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections import Counter
from dataclasses import fields
from typing import Any

import soupsieve
from bs4 import Tag
from bs4.element import NavigableString

from ._core import CriteriaError, DomdownOptions, ExtractionCriteria
from ._core.selectors import normalize_selector
from ._document import parse_html
from ._document.select import CandidateDiagnostics
from ._pipeline import HtmlToMarkdownPipeline
from .stages.clean import CleanStage


def run(
    html: str,
    *,
    options: DomdownOptions | dict[str, Any] | None = None,
    criteria: ExtractionCriteria | dict[str, Any] | str | None = None,
    max_markdown_length: int | None = None,
    include_trace: bool = True,
    include_full_criteria: bool = False,
) -> dict[str, Any]:
    """Convert HTML and return Markdown, used criteria, metadata, warnings and decision trace.

    Omit ``criteria`` to discover criteria automatically. Supply a validated
    ``ExtractionCriteria`` or its JSON-compatible object/string to apply rules.
    ``options`` configures conversion; it is separate from extraction criteria.
    Portable criteria are returned separately from document-specific replay
    metadata. ``include_full_criteria`` opts into the complete serialized replay.
    """

    try:
        _require_html(html)
        if max_markdown_length is not None:
            _validate_limit("max_markdown_length", max_markdown_length, 0, 1000000)
        if type(include_trace) is not bool:
            raise ValueError("include_trace must be a boolean")
        if type(include_full_criteria) is not bool:
            raise ValueError("include_full_criteria must be a boolean")
        parsed_options = _options_from(options)
        parsed_criteria = _criteria_from(criteria) if criteria is not None else None
        result = HtmlToMarkdownPipeline(options=parsed_options).run(html, criteria=parsed_criteria)
        markdown = result.markdown
        document = result.document
        markdown_truncated = max_markdown_length is not None and len(markdown) > max_markdown_length
        document_truncated = (
            document is not None and max_markdown_length is not None and len(document) > max_markdown_length
        )
        response = {
            "ok": True,
            "markdown": markdown[:max_markdown_length] if markdown_truncated else markdown,
            "document": document[:max_markdown_length] if document_truncated else document,
            "markdown_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
            "markdown_length": len(markdown),
            "markdown_truncated": markdown_truncated,
            "document_sha256": hashlib.sha256(document.encode("utf-8")).hexdigest() if document is not None else None,
            "document_length": len(document) if document is not None else None,
            "document_truncated": document_truncated,
            "criteria": _portable_criteria(result.criteria.to_dict()) if result.criteria else None,
            "replay": _replay_summary(result.criteria.to_dict()) if result.criteria else None,
            "metadata": _json_value(result.metadata),
            "warnings": list(result.warnings),
        }
        if include_full_criteria:
            response["criteria_full"] = result.criteria.to_dict() if result.criteria else None
        if include_trace:
            response["trace"] = result.trace.to_dict() if result.trace else None
        else:
            response["trace_omitted"] = True
        return response
    except (CriteriaError, TypeError, ValueError) as exc:
        return _error("invalid_argument", str(exc))


def discover(
    html: str,
    *,
    options: DomdownOptions | dict[str, Any] | None = None,
    max_response_chars: int = 24000,
    max_candidates: int = 20,
    include_full_criteria: bool = False,
) -> dict[str, Any]:
    """Run native parse/prepare/metadata/clean stages without Markdown conversion."""

    try:
        _require_html(html)
        _validate_limit("max_response_chars", max_response_chars, 1000, 1000000)
        _validate_limit("max_candidates", max_candidates, 1, 500)
        if type(include_full_criteria) is not bool:
            raise ValueError("include_full_criteria must be a boolean")
        pipeline = HtmlToMarkdownPipeline(options=_options_from(options))
        evidence = CandidateDiagnostics(max_items=max_candidates)
        pipeline.stages = (*pipeline.stages[:3], CleanStage(discovery_evidence=evidence))
        result = pipeline.run(html)
        exact_criteria = result.criteria.to_dict() if result.criteria else {}
        trace = result.trace.to_dict() if result.trace else {}
        candidate_rows = _discovery_candidate_rows(evidence, max_candidates)
        response = {
            "ok": True,
            "document_sha256": exact_criteria.get("document_sha256"),
            "discovery_source": trace.get("criteria_source", "discover"),
            "criteria": _portable_criteria(exact_criteria),
            "replay": _replay_summary(exact_criteria),
            "selected_root": trace.get("selected_root"),
            "selected_root_selector": next(
                (
                    row.get("selector")
                    for row in evidence
                    if row.get("selected_after_refinement") and row.get("selector")
                ),
                None,
            ),
            "candidates": candidate_rows,
            "candidate_count": evidence.considered,
            "candidates_omitted": max(0, evidence.considered - len(candidate_rows)),
            "decisions": list(trace.get("decisions", [])),
            "warnings": [w for w in result.warnings if not w.startswith("Possible empty shell:")],
            "truncated": len(evidence) > len(candidate_rows),
            "omitted_decisions": 0,
            "candidate_information": (
                "Candidates and rank components come from native choose_root."
                if evidence
                else "Native choose_root was not invoked for this document; selection came from site criteria or another native path."
            ),
        }
        if include_full_criteria:
            response["criteria_full"] = exact_criteria
        while len(json.dumps(response, ensure_ascii=False)) > max_response_chars:
            if response["candidates"]:
                response["candidates"].pop()
                response["candidates_omitted"] += 1
                response["truncated"] = True
            elif response["decisions"]:
                response["decisions"].pop()
                response["omitted_decisions"] += 1
                response["truncated"] = True
            elif include_full_criteria and response.get("criteria_full"):
                return _error(
                    "response_limit_too_small",
                    "Full replay criteria exceed max_response_chars; increase the limit or omit include_full_criteria",
                )
            else:
                return _error("response_limit_too_small", "max_response_chars is too small for discovery metadata")
        return response
    except (CriteriaError, TypeError, ValueError) as exc:
        return _error("invalid_argument", str(exc))


def criteria_schema() -> dict[str, Any]:
    """Describe tool arguments, Python constructors, and serialized criteria v1."""

    criteria_properties = {
        "schema_version": {
            "type": "integer",
            "const": 1,
            "default": 1,
            "description": "Required in serialized criteria passed to from_json().",
        },
        "include": _array_schema("CSS selectors", []),
        "exclude": _array_schema("CSS selectors", []),
        "unwrap": _array_schema("CSS selectors", []),
        "include_fallback": _array_schema("CSS selectors tried in order when include is empty", []),
        "min_words": {"type": "integer", "minimum": 0, "default": 50},
        "drop_text": _array_schema("Regular expressions matched against complete text nodes", []),
        "shared_cleanup": {"type": "string", "enum": ["auto", "force", "off"], "default": "auto"},
        "adapters": {"type": "array", "items": {"type": "object"}, "default": []},
        "document_sha256": _nullable_string(),
        "domdown_version": _nullable_string(),
        "root_node_id": {"type": ["integer", "null"], "default": None},
        "retained_node_ids": {"type": "array", "items": {"type": "integer"}, "default": []},
        "adapter_removed_node_ids": {"type": "array", "items": {"type": "integer"}, "default": []},
        "generated": {"type": "boolean", "default": False},
        "replay_key": _nullable_string(),
        "replayable": {"type": "boolean", "default": True},
        "limitations": _array_schema("Reasons exact replay is not guaranteed", []),
    }
    options_properties = {
        "base_url": _nullable_string(),
        "frontmatter_opts": {"type": "object", "additionalProperties": True, "default": {}},
        "created": _nullable_string(),
        "extract_metadata": {"type": "boolean", "default": True},
        "emit_frontmatter": {"type": "boolean", "default": True},
        "prefer_article_body": {"type": "boolean", "default": True},
        "author_priority": {
            "type": "string",
            "default": "visible",
            "description": "Metadata author preference; accepted as a string by the constructor.",
        },
        "frontmatter_tags": _array_schema("Additional frontmatter tags", []),
        "preserve_images": {"type": "boolean", "default": True},
        "preserve_tables": {"type": "boolean", "default": True},
        "preserve_code_blocks": {"type": "boolean", "default": True},
        "strip_hidden": {"type": "boolean", "default": True},
        "remove_selectors": _array_schema("CSS selectors removed during cleanup", []),
        "keep_selectors": _array_schema("CSS selectors reserved by options", []),
        "unwrap_selectors": _array_schema("CSS selectors reserved by options", []),
        "allow_external_fetches": {
            "type": "boolean",
            "default": True,
            "description": "Allows the GitHub release-assets preparation stage to fetch a fragment.",
        },
    }
    criteria_properties["adapters"] = {
        "type": "array",
        "items": {"type": "object", "additionalProperties": True},
        "default": [],
        "description": "Adapter annotations recorded by DomDown; do not use to activate arbitrary adapters.",
    }
    criteria_properties["root_node_id"]["minimum"] = 1
    criteria_properties["retained_node_ids"]["items"]["minimum"] = 1
    criteria_properties["adapter_removed_node_ids"]["items"]["minimum"] = 1
    criteria_properties["replay_key"] = {"type": ["string", "null"], "pattern": "^[a-f0-9]{64}$", "default": None}
    criteria_properties["document_sha256"] = {"type": ["string", "null"], "pattern": "^[a-f0-9]{64}$", "default": None}
    criteria_properties["domdown_version"]["description"] = "Version associated with recorded exact replay."
    criteria_properties["generated"]["description"] = "True when criteria were generated from a pipeline run."
    criteria_properties["replayable"]["description"] = "Whether the pipeline considers exact replay reproducible."
    criteria_properties["include"][
        "description"
    ] = "CSS selectors whose matches are included; union semantics. Mutually exclusive with include_fallback."
    criteria_properties["include_fallback"]["description"] += "; mutually exclusive with include."
    criteria_properties["exclude"][
        "description"
    ] = "CSS selectors whose matching elements are removed from selected content."
    criteria_properties["unwrap"][
        "description"
    ] = "CSS selectors whose matching elements are removed while retaining children."
    criteria_descriptions = {
        "schema_version": "Serialized ExtractionCriteria format version; currently only version 1 is supported.",
        "min_words": "Minimum word count used when trying include_fallback candidates.",
        "drop_text": "Regular expressions matched against complete stripped text nodes.",
        "shared_cleanup": "Controls shared cleanup for explicitly selected roots: auto, force, or off.",
        "document_sha256": "Source HTML SHA-256 recorded for same-document exact replay.",
        "domdown_version": "DomDown version recorded for exact replay compatibility.",
        "root_node_id": "Replay-only parsed node reference; not portable to another HTML document.",
        "retained_node_ids": "Replay-only node references retained by the generated extraction.",
        "adapter_removed_node_ids": "Replay-only node references removed by preparation adapters.",
        "generated": "True when DomDown generated this criterion from a run.",
        "replay_key": "Integrity key for the recorded replay payload.",
        "replayable": "Whether DomDown can reproduce this generated extraction exactly.",
        "limitations": "Reasons exact replay may not be reproducible.",
        "adapters": "Adapter annotations recorded by DomDown; they do not activate adapters.",
    }
    for name, description in criteria_descriptions.items():
        criteria_properties[name]["description"] = description
    options_descriptions = {
        "base_url": "Source URL used for metadata and resolving relative links/images.",
        "frontmatter_opts": "Per-key fallback values used when rendering frontmatter.",
        "created": "Optional creation date written to metadata/frontmatter.",
        "extract_metadata": "Enables metadata extraction.",
        "emit_frontmatter": "Includes YAML frontmatter in the rendered document.",
        "prefer_article_body": "Prefers article-like containers during root selection.",
        "author_priority": "Author metadata preference string accepted by the current constructor.",
        "frontmatter_tags": "Additional tags included in rendered frontmatter.",
        "preserve_images": "Currently declared but does not change rendering.",
        "preserve_tables": "Currently declared but does not change rendering.",
        "preserve_code_blocks": "Currently declared but does not change rendering.",
        "strip_hidden": "Currently declared; hidden-element filtering is not applied.",
        "remove_selectors": "CSS selectors removed during shared cleanup.",
        "keep_selectors": "Currently declared; does not protect elements from cleanup.",
        "unwrap_selectors": "Currently declared; use ExtractionCriteria.unwrap for selector Apply.",
        "allow_external_fetches": "Allows the GitHub release-assets preparation stage to fetch a fragment. DomdownOptions defaults to true; tool-call dictionaries default to false.",
    }
    for name, description in options_descriptions.items():
        options_properties[name]["description"] = description
    portable_example = _portable_criteria(ExtractionCriteria(include=("#article-content",)).to_dict())
    # Keep this example anchored to the public parser/validator, not a hand-built schema sample.
    ExtractionCriteria.from_json(portable_example)
    return {
        "criteria": {
            "type": "object",
            "required": ["schema_version"],
            "additionalProperties": False,
            "properties": criteria_properties,
            "description": "ExtractionCriteria v1. Portable rules are include/exclude/unwrap and related options. Replay fields are document-specific node references and are not portable.",
        },
        "options": {
            "type": "object",
            "additionalProperties": False,
            "properties": options_properties,
            "description": "DomdownOptions controls parsing, cleanup, metadata, and output shaping, independently of extraction criteria.",
        },
        "constraints": {
            "schema_version": "Must equal 1.",
            "min_words": "Non-negative integer.",
            "shared_cleanup": "One of auto, force, off.",
            "selectors": "Non-empty CSS selectors; validated by the same selector engine used by DomDown.",
            "drop_text": "Valid regular expressions matched against complete, stripped text nodes.",
            "include": "If selectors match no elements, explicit Apply falls back to generic automatic selection and emits a warning; it may still fail if no renderable content exists.",
            "include_fallback": "Mutually exclusive with include; candidates are tested in order against min_words.",
            "adapters": "Annotations only. Domdown.tools never instantiates or executes consumer-supplied adapters.",
        },
        "serialization": {
            "version": 1,
            "required_fields": ["schema_version"],
            "optional_fields": sorted(set(criteria_properties) - {"schema_version"}),
            "constructor_fields": sorted(field.name for field in fields(ExtractionCriteria)),
            "tool_run_arguments": ["html", "options", "criteria"],
            "options_constructor_fields": sorted(field.name for field in fields(DomdownOptions)),
            "tool_call_options_defaults": {"allow_external_fetches": False},
            "example": portable_example,
            "complete_serialized_example": ExtractionCriteria(include=("#article-content",)).to_dict(),
            "portable_fields": [
                "schema_version",
                "include",
                "exclude",
                "unwrap",
                "include_fallback",
                "min_words",
                "drop_text",
                "shared_cleanup",
            ],
            "replay_fields": [
                "document_sha256",
                "domdown_version",
                "root_node_id",
                "retained_node_ids",
                "adapter_removed_node_ids",
                "generated",
                "replay_key",
                "replayable",
                "limitations",
                "adapters",
            ],
            "semantics": {
                "include": "Non-empty selectors combine as a union. If none match, explicit Apply uses generic automatic selection and emits a warning; it may fail if no renderable content exists.",
                "exclude": "Empty means exclude nothing; matching descendants are removed from selected content. Unmatched exclude selectors are allowed.",
                "unwrap": "Empty means unwrap nothing; matching wrappers are removed while their children remain. The included root cannot be unwrapped.",
                "empty_criteria": "An explicit empty criterion uses generic automatic selection fallback and emits a warning; it is not equivalent to omitting criteria, which enables discovery and site rules. Serialized criteria require schema_version=1.",
                "discovery": "Omit criteria in tools.run or batch_run to discover criteria independently per document.",
                "explicit": "Portable fields can be reused across documents. Exact replay requires the complete replay metadata from the same document and DomDown version; omitting it does not guarantee equivalent output.",
            },
        },
        "field_sources": {"criteria": "ExtractionCriteria", "options": "DomdownOptions"},
    }


def dom_tree(
    html: str,
    *,
    selector: str | None = None,
    max_depth: int = 6,
    max_nodes: int = 200,
    max_text_length: int = 120,
    max_response_chars: int = 24000,
) -> dict[str, Any]:
    """Return a compact DOM tree, optionally rooted at a CSS match, with strict output limits."""

    try:
        _require_html(html)
        _validate_limit("max_depth", max_depth, 0, 100)
        _validate_limit("max_nodes", max_nodes, 1, 10000)
        _validate_limit("max_text_length", max_text_length, 0, 10000)
        _validate_limit("max_response_chars", max_response_chars, 1000, 1000000)
        soup = parse_html(html)
        root: Tag = soup.html if isinstance(soup.html, Tag) else soup
        if selector is not None:
            matches = soup.select(normalize_selector(_require_selector(selector)))
            if not matches:
                return _error("not_found", f"Selector matched no elements: {selector}")
            root = matches[0]
        count = 0
        truncation_reasons: set[str] = set()
        descendants: dict[int, int] = {}
        for element in reversed(soup.find_all(True)):
            descendants[id(element)] = sum(
                1 + descendants.get(id(child), 0) for child in element.children if isinstance(child, Tag)
            )
        paths: dict[int, str] = {}
        selectors: dict[int, str] = {}

        def path_for(node: Tag) -> str:
            cached = paths.get(id(node))
            if cached is not None:
                return cached
            parent = node.parent if isinstance(node.parent, Tag) else None
            siblings = [s for s in parent.find_all(node.name, recursive=False)] if parent else [node]
            segment = f"{node.name}:nth-of-type({siblings.index(node) + 1})"
            parent_path = path_for(parent) if parent and parent.name != "[document]" else ""
            paths[id(node)] = f"{parent_path} > {segment}" if parent_path else segment
            return paths[id(node)]

        def css_selector(node: Tag) -> str:
            cached = selectors.get(id(node))
            if cached is not None:
                return cached
            if node.get("id"):
                selectors[id(node)] = f"#{_css_escape(str(node.get('id')))}"
                return selectors[id(node)]
            classes = [str(value) for value in (node.get("class") or []) if value]
            base = node.name + "".join(f".{_css_escape(value)}" for value in classes[:2])
            siblings = (
                [s for s in node.parent.find_all(node.name, recursive=False)]
                if isinstance(node.parent, Tag)
                else [node]
            )
            if len(siblings) > 1:
                base += f":nth-of-type({siblings.index(node) + 1})"
            parent = node.parent if isinstance(node.parent, Tag) else None
            if parent and parent.name not in {"[document]", "html"}:
                base = css_selector(parent) + " > " + base
            selectors[id(node)] = base
            return base

        def encode(node: Tag, depth: int) -> dict[str, Any]:
            nonlocal count
            count += 1
            children = [child for child in node.children if isinstance(child, Tag)]
            result: dict[str, Any] = {
                "tag": node.name,
                "path": path_for(node),
                "selector": css_selector(node),
                "child_count": len(children),
                "descendant_count": descendants.get(id(node), 0),
            }
            if node.get("id") is not None:
                result["id"] = str(node.get("id"))
            classes = node.get("class") or []
            if classes:
                result["classes"] = [str(value) for value in classes]
            attrs = {
                key: _json_value(value)
                for key, value in node.attrs.items()
                if key in {"role", "aria-label", "itemprop", "data-testid"}
            }
            if attrs:
                result["attributes"] = attrs
            direct_text = " ".join(
                str(child).strip() for child in node.children if not isinstance(child, Tag) and str(child).strip()
            )
            if direct_text:
                result["text"] = direct_text[:max_text_length]
                if len(direct_text) > max_text_length:
                    result["text_truncated"] = True
            if children and depth >= max_depth:
                truncation_reasons.add("max_depth")
                result["children_truncated"] = True
                result["omitted_child_count"] = len(children)
                result["omitted_descendant_count"] = sum(1 + descendants.get(id(child), 0) for child in children)
                result["omitted_children"] = [
                    _tree_node_summary(child, css_selector, path_for, descendants.get(id(child), 0))
                    for child in children[:20]
                ]
                result["omitted_summaries_truncated"] = len(children) > 20
            else:
                encoded = []
                omitted = []
                for position, child in enumerate(children):
                    if count >= max_nodes:
                        truncation_reasons.add("max_nodes")
                        omitted = children[position:]
                        break
                    encoded.append(encode(child, depth + 1))
                result["children"] = encoded
                if omitted:
                    result["children_truncated"] = True
                    result["omitted_child_count"] = len(omitted)
                    result["omitted_descendant_count"] = sum(1 + descendants.get(id(child), 0) for child in omitted)
                    result["omitted_children"] = [
                        _tree_node_summary(child, css_selector, path_for, descendants.get(id(child), 0))
                        for child in omitted[:20]
                    ]
                    result["omitted_summaries_truncated"] = len(omitted) > 20
            return result

        tree = encode(root, 0)
        _add_tree_continuations(tree)
        payload = {
            "ok": True,
            "selector": selector,
            "tree": tree,
            "node_count": _count_tree_nodes(tree),
            "truncated": bool(truncation_reasons),
            "truncation_reasons": sorted(truncation_reasons),
        }
        serialized = json.dumps(payload, ensure_ascii=False)
        while len(serialized) > max_response_chars and _prune_one_tree_branch(tree):
            truncation_reasons.add("max_response_chars")
            _add_tree_continuations(tree)
            payload["truncated"] = True
            payload["truncation_reasons"] = sorted(truncation_reasons)
            payload["node_count"] = _count_tree_nodes(tree)
            serialized = json.dumps(payload, ensure_ascii=False)
        if len(serialized) > max_response_chars:
            return _error(
                "response_limit_too_small", "max_response_chars is too small for the root summary; use at least 1000"
            )
        return payload
    except Exception as exc:
        return _error("invalid_argument", str(exc))


def dom_query(
    html: str,
    selector: str,
    *,
    limit: int = 20,
    offset: int = 0,
    max_html_length: int = 20000,
    max_text_length: int = 2000,
    max_response_chars: int = 24000,
) -> dict[str, Any]:
    """Query CSS elements and return bounded HTML/text evidence, DOM paths, and truncation status."""

    try:
        _require_html(html)
        selector = _require_selector(selector)
        _validate_limit("limit", limit, 1, 1000)
        _validate_limit("offset", offset, 0, 10000000)
        _validate_limit("max_html_length", max_html_length, 0, 1000000)
        _validate_limit("max_text_length", max_text_length, 0, 1000000)
        _validate_limit("max_response_chars", max_response_chars, 1000, 1000000)
        soup = parse_html(html)
        matches = soup.select(normalize_selector(selector))
        elements = []
        for node in matches[offset : offset + limit]:
            element_html = str(node)
            text = node.get_text(" ", strip=True)
            path = _dom_path(node)
            elements.append(
                {
                    "tag": node.name,
                    "selector": _css_selector(node),
                    "attributes": {key: _json_value(value) for key, value in node.attrs.items()},
                    "html": element_html[:max_html_length],
                    "html_truncated": len(element_html) > max_html_length,
                    "text": text[:max_text_length],
                    "text_truncated": len(text) > max_text_length,
                    "path": path,
                }
            )
        returned_end = offset + len(elements)
        payload = {
            "ok": True,
            "selector": selector,
            "total_matches": len(matches),
            "offset": offset,
            "limit": limit,
            "elements": elements,
            "truncated": returned_end < len(matches)
            or any(element["html_truncated"] or element["text_truncated"] for element in elements),
            "has_more": returned_end < len(matches),
            "omitted_by_response_limit": 0,
        }
        while len(json.dumps(payload, ensure_ascii=False)) > max_response_chars and payload["elements"]:
            last = payload["elements"][-1]
            if len(last["html"]) > 200:
                last["html"] = last["html"][: max(100, len(last["html"]) // 2)] + "…"
                last["html_truncated"] = True
            elif len(last["text"]) > 120:
                last["text"] = last["text"][: max(60, len(last["text"]) // 2)] + "…"
                last["text_truncated"] = True
            else:
                payload["elements"].pop()
                payload["omitted_by_response_limit"] += 1
                payload["truncated"] = True
                payload["has_more"] = True
        if len(json.dumps(payload, ensure_ascii=False)) > max_response_chars:
            return _error(
                "response_limit_too_small", "max_response_chars is too small for query metadata; use at least 1000"
            )
        return payload
    except Exception as exc:
        return _error("invalid_argument", str(exc))


def dom_text_map(
    html: str | list[dict[str, Any]],
    *,
    selector: str | None = None,
    text: str | None = None,
    max_regions: int = 100,
    min_text_chars: int = 100,
    max_depth: int = 12,
    sample_chars: int = 250,
    include_metrics: bool = False,
    max_response_chars: int = 24000,
) -> dict[str, Any]:
    """Map normalized visible text to DOM regions, optionally across identified HTML documents.

    Text is the DOM's descendant text in document order with consecutive whitespace
    collapsed. Counts and text samples are Unicode character counts; ``direct_text_chars``
    counts only text nodes directly owned by the element, while descendant text excludes
    those nodes. Region metrics intentionally overlap across ancestors and descendants.
    """

    try:
        _validate_limit("max_regions", max_regions, 1, 1000)
        _validate_limit("min_text_chars", min_text_chars, 0, 1000000)
        _validate_limit("max_depth", max_depth, 0, 100)
        _validate_limit("sample_chars", sample_chars, 0, 10000)
        if type(include_metrics) is not bool:
            raise ValueError("include_metrics must be a boolean")
        _validate_limit("max_response_chars", max_response_chars, 1000, 1000000)
        if text is not None and (not isinstance(text, str) or not text.strip()):
            raise ValueError("text must be a non-empty string or null")
        if isinstance(html, str):
            documents = [{"id": "document", "html": html}]
            single = True
        elif isinstance(html, list):
            if not html or len(html) > 500:
                raise ValueError("html document list must contain 1 to 500 documents")
            documents = html
            single = False
        else:
            raise TypeError("html must be a string or an array of {id, html} documents")

        ids: set[str] = set()
        results = []
        for document in documents:
            if not isinstance(document, dict) or set(document) != {"id", "html"}:
                raise ValueError("each html document must contain exactly id and html")
            document_id = document["id"]
            if not isinstance(document_id, str) or not document_id.strip() or len(document_id) > 256:
                raise ValueError("document id must be a non-empty string up to 256 characters")
            if document_id in ids:
                raise ValueError(f"duplicate document id: {document_id}")
            ids.add(document_id)
            _require_html(document["html"])
            results.append(
                _dom_text_map_document(
                    document_id,
                    document["html"],
                    selector,
                    text,
                    max_regions,
                    min_text_chars,
                    max_depth,
                    sample_chars,
                    include_metrics,
                )
            )

        if single:
            payload = results[0]
            payload.update({"ok": True, "text_semantics": _TEXT_MAP_SEMANTICS})
        else:
            payload = {
                "ok": True,
                "documents": results,
                "document_count": len(results),
                "region_count": sum(len(item.get("regions", [])) for item in results),
                "text_match_count": sum(len(item.get("text_matches", [])) for item in results),
                "text_semantics": _TEXT_MAP_SEMANTICS,
            }
        payload["truncated"] = any(
            item.get("regions_truncated") or item.get("text_matches_truncated") for item in results
        )
        payload["truncation_reasons"] = sorted(
            {reason for item in results for reason in item.get("region_truncation_reasons", [])}
        )
        while len(json.dumps(payload, ensure_ascii=False)) > max_response_chars:
            target = next((item for item in reversed(results) if item.get("regions")), None)
            if target is None:
                target = next((item for item in reversed(results) if item.get("text_matches")), None)
                if target is None:
                    return _error("response_limit_too_small", "max_response_chars is too small for result metadata")
                target["text_matches"].pop()
                target["text_matches_truncated"] = True
                target["omitted_text_matches"] = target.get("omitted_text_matches", 0) + 1
                reason = "max_response_chars_text_matches"
            else:
                target["regions"].pop()
                target["regions_truncated"] = True
                target["regions_returned"] = len(target["regions"])
                target["omitted_regions"] = target.get("omitted_regions", 0) + 1
                reason = "max_response_chars_regions"
            payload["truncated"] = True
            if reason not in payload["truncation_reasons"]:
                payload["truncation_reasons"].append(reason)
            payload["omitted_regions"] = payload.get("omitted_regions", 0) + (reason.endswith("regions"))
            payload["omitted_text_matches"] = payload.get("omitted_text_matches", 0) + (reason.endswith("text_matches"))
        if not single:
            payload["region_count"] = sum(len(item.get("regions", [])) for item in results)
            payload["text_match_count"] = sum(len(item.get("text_matches", [])) for item in results)
        return payload
    except (CriteriaError, TypeError, ValueError, soupsieve.SelectorSyntaxError) as exc:
        return _error("invalid_argument", str(exc))


_TEXT_MAP_SEMANTICS = (
    "Visible text is read in DOM order; whitespace collapses within inline content and block boundaries become spaces. "
    "script, style, noscript, template, svg, canvas, iframe, object and embed are excluded. "
    "Region metrics overlap and must not be summed."
)


_NON_TEXT_TAGS = {"script", "style", "noscript", "template", "svg", "canvas", "iframe", "object", "embed"}
_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "ul",
}


def _visible_dom_text(node: Tag) -> str:
    chunks: list[str] = []
    for child in node.descendants:
        if isinstance(child, NavigableString):
            if any(isinstance(parent, Tag) and parent.name in _NON_TEXT_TAGS for parent in child.parents):
                continue
            value = str(child)
            if value:
                chunks.append(value)
        elif isinstance(child, Tag) and child.name in _BLOCK_TAGS:
            chunks.append(" ")
    return " ".join("".join(chunks).split())


def _css_selector(node: Tag) -> str:
    if node.get("id"):
        return f"#{_css_escape(str(node.get('id')))}"
    classes = [str(value) for value in (node.get("class") or []) if value]
    segment = node.name + "".join(f".{_css_escape(value)}" for value in classes[:2])
    parent = node.parent if isinstance(node.parent, Tag) else None
    siblings = parent.find_all(node.name, recursive=False) if parent else [node]
    if len(siblings) > 1:
        segment += f":nth-of-type({siblings.index(node) + 1})"
    if parent and parent.name not in {"[document]", "html"}:
        return _css_selector(parent) + " > " + segment
    return segment


def _dom_text_map_document(
    document_id: str,
    html: str,
    selector: str | None,
    query: str | None,
    max_regions: int,
    min_text_chars: int,
    max_depth: int,
    sample_chars: int,
    include_metrics: bool,
) -> dict[str, Any]:
    soup = parse_html(html)
    if selector is None:
        root = soup.body if isinstance(soup.body, Tag) else (soup.html if isinstance(soup.html, Tag) else soup)
    else:
        selected = soup.select(normalize_selector(_require_selector(selector)))
        if not selected:
            return {
                "id": document_id,
                "ok": False,
                "error": {"code": "not_found", "message": f"Selector matched no elements: {selector}"},
            }
        root = selected[0]

    paths: dict[int, str] = {}
    css: dict[int, str] = {}

    def path(node: Tag) -> str:
        if id(node) not in paths:
            parent = node.parent if isinstance(node.parent, Tag) else None
            siblings = parent.find_all(node.name, recursive=False) if parent else [node]
            segment = f"{node.name}:nth-of-type({siblings.index(node) + 1})"
            prefix = path(parent) if parent and parent.name != "[document]" else ""
            paths[id(node)] = f"{prefix} > {segment}" if prefix else segment
        return paths[id(node)]

    def css_selector(node: Tag) -> str:
        if id(node) not in css:
            if node.get("id"):
                css[id(node)] = f"#{_css_escape(str(node.get('id')))}"
            else:
                classes = [str(value) for value in (node.get("class") or []) if value]
                segment = node.name + "".join(f".{_css_escape(value)}" for value in classes[:2])
                parent = node.parent if isinstance(node.parent, Tag) else None
                siblings = parent.find_all(node.name, recursive=False) if parent else [node]
                if len(siblings) > 1:
                    segment += f":nth-of-type({siblings.index(node) + 1})"
                css[id(node)] = (
                    css_selector(parent) + " > " + segment
                    if parent and parent.name not in {"[document]", "html"}
                    else segment
                )
        return css[id(node)]

    def normalized(value: str) -> str:
        return " ".join(value.split())

    all_elements = soup.find_all(True)
    elements = [node for node in all_elements if node is root or (isinstance(root, Tag) and root in node.parents)]
    document_order = {id(node): index for index, node in enumerate(all_elements)}
    scope_depth = len(path(root).split(" > ")) - 1 if isinstance(root, Tag) else -1
    regions = []
    omitted_by_depth = 0
    omitted_by_region_limit = 0
    for order, node in enumerate(elements):
        depth = len(path(node).split(" > ")) - 1 - scope_depth
        all_text = _visible_dom_text(node)
        if len(all_text) < min_text_chars:
            continue
        if depth > max_depth:
            omitted_by_depth += 1
            continue
        direct = normalized("".join(str(child) for child in node.children if isinstance(child, NavigableString)))
        descendant_chars = max(0, len(all_text) - len(direct))
        link_chars = sum(len(normalized(link.get_text("", strip=False))) for link in node.find_all("a"))
        text_start = all_text[:sample_chars]
        text_end = all_text[-sample_chars:] if sample_chars else ""
        overlap = max(0, len(text_start) + len(text_end) - len(all_text))
        if overlap:
            text_end = text_end[overlap:]
        parent = node.parent if isinstance(node.parent, Tag) and node.parent.name != "[document]" else None
        parent_selector = css_selector(parent) if parent else None
        region = {
            "selector": css_selector(node),
            "dom_path": path(node),
            "tag": node.name,
            "id": str(node.get("id")) if node.get("id") is not None else None,
            "classes": [str(value) for value in (node.get("class") or [])],
            "parent_selector": parent_selector,
            "document_order": document_order.get(id(node), order),
            "depth": depth,
            "text_chars": len(all_text),
            "text_start": text_start,
            "text_end": text_end,
            "text_truncated": len(text_start) + len(text_end) < len(all_text),
        }
        if include_metrics:
            region.update(
                {
                    "direct_text_chars": min(len(direct), len(all_text)),
                    "descendant_text_chars": descendant_chars,
                    "paragraphs": len(node.find_all("p")) + (node.name == "p"),
                    "headings": len(node.find_all(re.compile(r"^h[1-6]$"))) + bool(re.fullmatch(r"h[1-6]", node.name)),
                    "links": len(node.find_all("a")) + (node.name == "a"),
                    "link_text_ratio": round(link_chars / len(all_text), 6) if all_text else 0.0,
                    "text_density": round(len(all_text) / max(1, len(str(node))), 6),
                    "images": len(node.find_all("img")) + (node.name == "img"),
                    "tables": len(node.find_all("table")) + (node.name == "table"),
                    "code_blocks": len(node.find_all("pre"))
                    + sum(1 for code in node.find_all("code") if code.find_parent("pre") is None)
                    + (node.name == "pre")
                    + (node.name == "code" and node.find_parent("pre") is None),
                }
            )
        # Suppress generic ancestors that repeat almost all text in a displayed child.
        if node.name not in {
            "article",
            "main",
            "section",
            "nav",
            "header",
            "footer",
            "aside",
            "p",
            "li",
            "blockquote",
            "pre",
            "table",
        }:
            if any(
                isinstance(child, Tag)
                and len(_visible_dom_text(child)) >= len(all_text) * 0.9
                and len(_visible_dom_text(child)) >= min_text_chars
                for child in node.find_all(True, recursive=True)
            ):
                continue
        regions.append(region)
        if len(regions) >= max_regions:
            omitted_by_region_limit = sum(
                len(normalized(later.get_text("", strip=False))) >= min_text_chars for later in elements[order + 1 :]
            )
            break

    matches = []
    if query is not None:
        needle = normalized(query)
        for node in elements:
            node_text = _visible_dom_text(node)
            # Keep the smallest containing element, including matches spanning inline nodes.
            if any(isinstance(child, Tag) and needle in _visible_dom_text(child) for child in node.children):
                continue
            ancestors = []
            parent = node.parent if isinstance(node.parent, Tag) else None
            while parent and parent.name != "[document]":
                ancestors.append({"tag": parent.name, "selector": css_selector(parent), "dom_path": path(parent)})
                parent = parent.parent if isinstance(parent.parent, Tag) else None
            position = 0
            while (position := node_text.find(needle, position)) >= 0:
                context_node = node
                parent = node.parent if isinstance(node.parent, Tag) else None
                while parent and parent.name != "[document]":
                    parent_text = _visible_dom_text(parent)
                    parent_position = parent_text.find(needle)
                    if parent_position >= 0:
                        context_node = parent
                    if (
                        parent_position >= 0
                        and parent_position > 0
                        and parent_position + len(needle) < len(parent_text)
                    ):
                        break
                    else:
                        parent = parent.parent if isinstance(parent.parent, Tag) else None
                context_text = _visible_dom_text(context_node)
                match_position = context_text.find(needle)
                context_start = max(0, match_position - sample_chars)
                context_end = min(len(context_text), match_position + len(needle) + sample_chars)
                matches.append(
                    {
                        "text": query,
                        "selector": css_selector(node),
                        "dom_path": path(node),
                        "context_selector": _css_selector(context_node),
                        "context_before": context_text[context_start:match_position],
                        "context_after": context_text[match_position + len(needle) : context_end],
                        "ancestors": ancestors,
                    }
                )
                position += len(needle)
    return {
        "id": document_id,
        "ok": True,
        "selector": selector,
        "regions": regions,
        "regions_returned": len(regions),
        "regions_truncated": bool(omitted_by_depth or omitted_by_region_limit),
        "omitted_regions": omitted_by_depth + omitted_by_region_limit,
        "region_truncation_reasons": [
            reason
            for reason, count in (("max_depth", omitted_by_depth), ("max_regions", omitted_by_region_limit))
            if count
        ],
        "text_matches": matches,
        "text_matches_truncated": False,
    }


def criteria_match(
    documents: list[dict[str, str]],
    criteria: ExtractionCriteria | dict[str, Any] | str,
    *,
    sample_limit: int = 5,
    sample_text_length: int = 160,
    include_pipeline_effects: bool = True,
    include_pipeline_trace: bool = False,
    max_response_chars: int = 24000,
) -> dict[str, Any]:
    """Measure original-DOM selector matches and separately expose pipeline effects.

    A DOM match is static evidence and does not by itself mean the element is
    retained in or removed from Markdown. The optional pipeline section uses
    DomDown's own trace to report actual extraction decisions.
    """

    try:
        normalized = _documents_from(documents)
        parsed = _criteria_from(criteria)
        _validate_limit("sample_limit", sample_limit, 0, 100)
        _validate_limit("sample_text_length", sample_text_length, 0, 10000)
        _validate_limit("max_response_chars", max_response_chars, 1000, 1000000)
        if type(include_pipeline_effects) is not bool or type(include_pipeline_trace) is not bool:
            raise ValueError("include_pipeline_effects and include_pipeline_trace must be booleans")
        selectors = [
            (kind, selector) for kind in ("include", "exclude", "unwrap") for selector in getattr(parsed, kind)
        ]
        selectors.extend(("include_fallback", selector) for selector in parsed.include_fallback)
        summary: dict[tuple[str, str], dict[str, Any]] = {
            pair: {"type": pair[0], "selector": pair[1], "documents_with_matches": 0, "total_matches": 0}
            for pair in selectors
        }
        output = []
        for document in normalized:
            soup = parse_html(document["html"])
            entries = []
            node_sets: list[tuple[str, list[Tag]]] = []
            for kind, selector in selectors:
                try:
                    matches = soup.select(normalize_selector(selector))
                except Exception as exc:
                    return _error("invalid_selector", f"{selector!r}: {exc}")
                pair = (kind, selector)
                summary[pair]["total_matches"] += len(matches)
                summary[pair]["documents_with_matches"] += bool(matches)
                node_sets.append((f"{kind}:{selector}", matches))
                samples = []
                for node in matches[:sample_limit]:
                    text = node.get_text(" ", strip=True)
                    samples.append(
                        {
                            "tag": node.name,
                            "path": _dom_path(node),
                            "text": text[:sample_text_length],
                            "text_truncated": len(text) > sample_text_length,
                        }
                    )
                entries.append(
                    {
                        "type": kind,
                        "selector": selector,
                        "match_count": len(matches),
                        "no_matches": not matches,
                        "elements": samples,
                        "elements_truncated": len(matches) > sample_limit,
                    }
                )
            overlaps = []
            for index, (left_name, left_nodes) in enumerate(node_sets):
                for right_name, right_nodes in node_sets[index + 1 :]:
                    same = contained_left = contained_right = 0
                    for left_node in left_nodes:
                        for right_node in right_nodes:
                            if left_node is right_node:
                                same += 1
                            elif left_node in right_node.parents:
                                contained_left += 1
                            elif right_node in left_node.parents:
                                contained_right += 1
                    independent = max(0, len(left_nodes) * len(right_nodes) - same - contained_left - contained_right)
                    relation_counts = {
                        name: count
                        for name, count in (
                            ("same_nodes", same),
                            ("left_contains_right", contained_left),
                            ("right_contains_left", contained_right),
                            ("independent", independent),
                        )
                        if count
                    }
                    if not left_nodes or not right_nodes:
                        relation = "no_matches"
                    elif len(relation_counts) > 1:
                        relation = "mixed"
                    else:
                        relation = next(iter(relation_counts), "independent")
                    overlaps.append(
                        {
                            "left": left_name,
                            "right": right_name,
                            "relation": relation,
                            "same_node_pairs": same,
                            "left_contains_right_pairs": contained_left,
                            "right_contains_left_pairs": contained_right,
                            "independent_pairs": independent,
                            "relation_counts": relation_counts,
                            "pipeline_deduplicates_outermost": bool(same or contained_left or contained_right),
                        }
                    )
            item: dict[str, Any] = {"id": document["id"], "original_dom": {"selectors": entries, "overlaps": overlaps}}
            if include_pipeline_effects:
                execution = run(document["html"], criteria=parsed)
                trace = execution.get("trace")
                item["pipeline"] = {
                    "ok": execution["ok"],
                    "effects": _decision_summary(trace),
                    "warnings": execution.get("warnings", []),
                    **({"error": execution["error"]} if not execution["ok"] else {}),
                }
                if include_pipeline_trace:
                    item["pipeline"]["trace"] = trace
                else:
                    item["pipeline"]["trace_omitted"] = True
            output.append(item)
        payload = {
            "ok": True,
            "documents": output,
            "selector_summary": list(summary.values()),
            "selector_count": len(summary),
            "documents_omitted": 0,
            "selector_summary_omitted": 0,
            "truncated": False,
            "match_semantics": "Original DOM matches are static selector evidence; pipeline trace reports actual decisions separately.",
        }
        while len(json.dumps(payload, ensure_ascii=False)) > max_response_chars:
            if _trim_one_criteria_match_detail(payload):
                payload["truncated"] = True
                continue
            if payload["documents"]:
                payload["documents"].pop()
                payload["documents_omitted"] += 1
                payload["truncated"] = True
                continue
            if payload["selector_summary"]:
                payload["selector_summary"].pop()
                payload["selector_summary_omitted"] += 1
                payload["truncated"] = True
                continue
            return _error(
                "response_limit_too_small", "max_response_chars is too small for criteria summary; use at least 1000"
            )
        return payload
    except Exception as exc:
        return _error("invalid_argument", str(exc))


def batch_run(
    documents: list[dict[str, Any]],
    *,
    options: DomdownOptions | dict[str, Any] | None = None,
    criteria: ExtractionCriteria | dict[str, Any] | str | None = None,
    compact: bool = False,
    max_markdown_length: int = 20000,
    include_trace: bool = True,
    max_response_chars: int = 24000,
) -> dict[str, Any]:
    """Convert many documents independently through :func:`run` with common rules.

    Each item requires ``id`` and ``html``; an item-level ``base_url`` overrides
    the shared options. Compact results omit Markdown and traces but keep hashes,
    criteria, metadata, warnings and per-document status.
    """

    try:
        if not isinstance(documents, list) or len(documents) > 500:
            raise ValueError("documents must be an array of at most 500 entries")
        common = _options_from(options)
        parsed = _criteria_from(criteria) if criteria is not None else None
        _validate_limit("max_markdown_length", max_markdown_length, 0, 1000000)
        _validate_limit("max_response_chars", max_response_chars, 1000, 1000000)
        if type(compact) is not bool or type(include_trace) is not bool:
            raise ValueError("compact and include_trace must be booleans")
        results = []
        errors = warning_count = 0
        common_dict = _option_dict(common)
        seen_ids: set[str] = set()
        for index, item in enumerate(documents):
            raw_id = item.get("id") if isinstance(item, dict) else None
            doc_id = raw_id if isinstance(raw_id, str) else str(index)
            if (
                not isinstance(item, dict)
                or set(item) - {"id", "html", "base_url"}
                or "id" not in item
                or "html" not in item
                or not isinstance(item.get("id"), str)
                or not item.get("id")
                or len(item.get("id", "")) > 256
                or item.get("id") in seen_ids
                or not isinstance(item.get("html"), str)
                or ("base_url" in item and not isinstance(item["base_url"], str))
            ):
                execution = _error(
                    "invalid_document",
                    "Each document requires a unique non-empty string id, string html, and optional string base_url",
                )
            else:
                seen_ids.add(doc_id)
                try:
                    per_doc = {**common_dict}
                    if item.get("base_url"):
                        per_doc["base_url"] = item["base_url"]
                    execution = run(item["html"], options=per_doc, criteria=parsed)
                except Exception as exc:
                    execution = _error("invalid_argument", str(exc))
            if not execution["ok"]:
                errors += 1
                results.append({"id": doc_id, "ok": False, "error": execution["error"]})
                continue
            markdown = execution["markdown"]
            warnings = execution["warnings"]
            warning_count += len(warnings)
            structure = _markdown_structure(markdown)
            trace = execution.get("trace")
            decisions = trace.get("decisions", []) if isinstance(trace, dict) else []
            result = {
                "id": doc_id,
                "ok": True,
                "criteria": execution["criteria"],
                "replay": execution.get("replay"),
                "html_sha256": hashlib.sha256(item["html"].encode("utf-8")).hexdigest(),
                "markdown_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
                "markdown_length": len(markdown),
                "structure": _structure_counts(structure),
                "warnings": warnings,
                "decision_summary": _decision_summary(trace),
                "decision_summary_truncated": len(decisions) > 20,
                "omitted_decisions": max(0, len(decisions) - 20),
            }
            if not compact:
                result["metadata"] = execution["metadata"]
                result["markdown"] = markdown[:max_markdown_length]
                result["markdown_truncated"] = len(markdown) > max_markdown_length
                if include_trace:
                    result["trace"] = execution["trace"]
            results.append(result)
        payload = {
            "ok": True,
            "results": results,
            "summary": {
                "documents": len(documents),
                "processed": len(documents) - errors,
                "errors": errors,
                "warnings": warning_count,
                "compact": compact,
            },
        }
        payload["response_truncated"] = False
        payload["results_omitted"] = 0
        payload["omitted_information"] = (
            ["full criteria replay node IDs", "full metadata", "full trace", "Markdown"] if compact else []
        )
        while len(json.dumps(payload, ensure_ascii=False)) > max_response_chars:
            target = next((entry for entry in reversed(results) if entry.get("decision_summary")), None)
            if target:
                target["decision_summary"].pop()
                target["decision_summary_truncated"] = True
                target["omitted_decisions"] = target.get("omitted_decisions", 0) + 1
            elif not compact and any(entry.get("trace") for entry in results):
                target = next(entry for entry in reversed(results) if entry.get("trace"))
                target.pop("trace")
                target["trace_omitted_by_response_limit"] = True
            elif not compact and any(entry.get("metadata") for entry in results):
                target = next(entry for entry in reversed(results) if entry.get("metadata"))
                target.pop("metadata")
                target["metadata_omitted_by_response_limit"] = True
            elif not compact and any(entry.get("markdown") for entry in results):
                target = next(entry for entry in reversed(results) if entry.get("markdown"))
                markdown = target["markdown"]
                target["markdown"] = markdown[: max(0, len(markdown) // 2)]
                target["markdown_truncated"] = True
                target["markdown_response_truncated"] = True
            elif payload["results"]:
                payload["results"].pop()
                payload["results_omitted"] += 1
            else:
                return _error("response_limit_too_small", "max_response_chars cannot fit batch summary")
            payload["response_truncated"] = True
        return payload
    except Exception as exc:
        return _error("invalid_argument", str(exc))


def compare(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    max_differences: int = 100,
    max_text_length: int = 400,
    compact: bool = False,
    max_response_chars: int = 24000,
) -> dict[str, Any]:
    """Compare two DomDown results with explicit baseline/candidate direction and hashes."""

    try:
        _validate_limit("max_differences", max_differences, 0, 10000)
        _validate_limit("max_text_length", max_text_length, 1, 10000)
        _validate_limit("max_response_chars", max_response_chars, 1000, 1000000)
        if type(compact) is not bool:
            raise ValueError("compact must be a boolean")
        left, right = _comparison_result(baseline), _comparison_result(candidate)
        left_hash = hashlib.sha256(left["markdown"].encode("utf-8")).hexdigest()
        right_hash = hashlib.sha256(right["markdown"].encode("utf-8")).hexdigest()
        left_structure = _markdown_structure(left["markdown"])
        right_structure = _markdown_structure(right["markdown"])
        details: dict[str, Any] = {}
        for key in ("headings", "tables", "code_blocks"):
            details[key] = _directional_counter(
                left_structure[key], right_structure[key], max_text_length, max_differences
            )
        details["headings"] = _directional_headings(
            left_structure["headings"], right_structure["headings"], max_text_length, max_differences
        )
        details["text"] = _directional_text(
            left_structure["text_blocks"], right_structure["text_blocks"], max_text_length, max_differences
        )
        details["links"] = _directional_links(
            left_structure["links"], right_structure["links"], max_text_length, max_differences
        )
        details["link_destinations"] = _directional_counter(
            left_structure["link_destinations"], right_structure["link_destinations"], max_text_length, max_differences
        )
        details["images"] = _directional_pairs(
            left_structure["images"], right_structure["images"], max_text_length, max_differences
        )
        details["warnings"] = _directional_counter(
            Counter(left["warnings"]), Counter(right["warnings"]), max_text_length, max_differences
        )
        details["criteria"] = {
            "baseline": _bounded_value(left.get("criteria"), max_text_length),
            "candidate": _bounded_value(right.get("criteria"), max_text_length),
            "different": left.get("criteria") != right.get("criteria"),
        }
        identifiers = {
            "baseline_id": left.get("id"),
            "candidate_id": right.get("id"),
            "baseline_sha256": left_hash,
            "candidate_sha256": right_hash,
        }
        budget = min(max_differences, 20) if compact else max_differences
        detail_count = _limit_detail_budget(details, budget)
        payload = {
            "ok": True,
            "extractions": identifiers,
            "markdown_identical": left_hash == right_hash,
            "counts": {"baseline": _structure_counts(left_structure), "candidate": _structure_counts(right_structure)},
            "links": {
                "baseline_occurrences": sum(left_structure["links"].values()),
                "candidate_occurrences": sum(right_structure["links"].values()),
                "baseline_unique_destinations": len(left_structure["link_destinations"]),
                "candidate_unique_destinations": len(right_structure["link_destinations"]),
            },
            "details": details,
            "detail_count": detail_count,
            "details_returned_limit": budget,
            "details_omitted": max(0, detail_count - budget),
            "truncated": detail_count > budget or _has_clipped(details),
            "compact": compact,
            "response_truncated": False,
        }
        while len(json.dumps(payload, ensure_ascii=False)) > max_response_chars and _trim_compare_detail(details):
            payload["response_truncated"] = True
            payload["truncated"] = True
            payload["details_omitted"] += 1
        if len(json.dumps(payload, ensure_ascii=False)) > max_response_chars:
            return _error(
                "response_limit_too_small", "max_response_chars is too small for comparison metadata; use at least 1000"
            )
        return payload
    except Exception as exc:
        return _error("invalid_argument", str(exc))


def _documents_from(documents: Any) -> list[dict[str, str]]:
    if not isinstance(documents, list) or not documents or len(documents) > 500:
        raise ValueError("documents must be a non-empty array of at most 500 entries")
    normalized = []
    seen = set()
    for index, document in enumerate(documents):
        if not isinstance(document, dict) or set(document) != {"id", "html"}:
            raise ValueError("Each document must contain exactly string id and html fields")
        if (
            not isinstance(document["id"], str)
            or not document["id"]
            or len(document["id"]) > 256
            or document["id"] in seen
        ):
            raise ValueError("document ids must be unique non-empty strings of at most 256 characters")
        _require_html(document["html"])
        seen.add(document["id"])
        normalized.append({"id": document["id"], "html": document["html"]})
    return normalized


def _trim_one_criteria_match_detail(payload: dict[str, Any]) -> bool:
    for document in reversed(payload["documents"]):
        pipeline = document.get("pipeline")
        if isinstance(pipeline, dict) and pipeline.get("effects"):
            pipeline["effects"].pop()
            pipeline["effects_truncated"] = True
            pipeline["effects_omitted"] = pipeline.get("effects_omitted", 0) + 1
            return True
        trace = pipeline.get("trace") if isinstance(pipeline, dict) else None
        if isinstance(trace, dict) and trace.get("decisions"):
            trace["decisions"].pop()
            trace["truncated"] = True
            trace["decisions_omitted"] = trace.get("decisions_omitted", 0) + 1
            return True
        original = document.get("original_dom", {})
        for entry in reversed(original.get("selectors", [])):
            if entry.get("elements"):
                entry["elements"].pop()
                entry["elements_truncated"] = True
                entry["elements_omitted_by_response_limit"] = entry.get("elements_omitted_by_response_limit", 0) + 1
                return True
    return False


def _criteria_from(value: ExtractionCriteria | dict[str, Any] | str) -> ExtractionCriteria:
    if isinstance(value, dict):
        allowed = {field.name for field in fields(ExtractionCriteria)}
        unknown = set(value) - allowed
        if unknown:
            name = sorted(unknown)[0]
            raise ValueError(
                f"criteria.{name}: unknown ExtractionCriteria field. Allowed fields: {', '.join(sorted(allowed))}"
            )
        if "schema_version" not in value:
            raise ValueError("criteria.schema_version: required in serialized ExtractionCriteria")
    try:
        return ExtractionCriteria.from_json(value)
    except CriteriaError as exc:
        raise ValueError(f"criteria: {exc}") from exc


def _option_dict(options: DomdownOptions) -> dict[str, Any]:
    return {field.name: getattr(options, field.name) for field in fields(DomdownOptions)}


def _comparison_result(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("each comparison input must be a DomDown result object")
    markdown = value.get("markdown")
    if not isinstance(markdown, str):
        raise ValueError("each comparison result must include a markdown string")
    if value.get("markdown_truncated") is True:
        raise ValueError("markdown is truncated; increase batch_run.max_markdown_length before comparing")
    warnings = value.get("warnings", [])
    if not isinstance(warnings, list) or any(not isinstance(item, str) for item in warnings):
        raise ValueError("result warnings must be an array of strings")
    criteria = value.get("criteria")
    identifier = value.get("id")
    if identifier is not None and not isinstance(identifier, str):
        raise ValueError("result id must be a string when provided")
    if identifier is not None and len(identifier) > 256:
        raise ValueError("result id must be at most 256 characters")
    return {"id": identifier, "markdown": markdown, "criteria": criteria, "warnings": warnings}


def _markdown_structure(markdown: str) -> dict[str, Any]:
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    headings: list[tuple[int, str]] = []
    links: Counter[tuple[str, str]] = Counter()
    images: Counter[tuple[str, str]] = Counter()
    tables: Counter[str] = Counter()
    code_blocks: Counter[str] = Counter()
    blocks: Counter[str] = Counter()
    text_blocks: Counter[str] = Counter()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if line.startswith("```") or line.startswith("~~~"):
            fence = line[:3]
            body = [line]
            index += 1
            while index < len(lines):
                body.append(lines[index])
                close = lines[index].lstrip().startswith(fence)
                index += 1
                if close:
                    break
            code_blocks["\n".join(body)] += 1
            blocks["\n".join(body)] += 1
            continue
        if re.match(r"^\s{0,3}#{1,6}\s+", line):
            marker = re.match(r"^\s{0,3}(#{1,6})\s+", line)
            heading = re.sub(r"^\s{0,3}#{1,6}\s+", "", line).strip()
            headings.append((len(marker.group(1)), heading))
            blocks["heading:" + heading] += 1
            index += 1
            continue
        if index + 1 < len(lines) and "|" in line and re.match(r"^\s*\|?\s*:?-{3,}", lines[index + 1]):
            table = [line, lines[index + 1]]
            index += 2
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                table.append(lines[index])
                index += 1
            value = "\n".join(table)
            tables[value] += 1
            blocks["table:" + value] += 1
            continue
        paragraph = [line]
        index += 1
        while index < len(lines) and lines[index].strip() and not lines[index].startswith(("#", "```", "~~~")):
            if index + 1 < len(lines) and "|" in lines[index] and re.match(r"^\s*\|?\s*:?-{3,}", lines[index + 1]):
                break
            paragraph.append(lines[index])
            index += 1
        text = " ".join(part.strip() for part in paragraph)
        for image in re.findall(r"!\[([^\]]*)\]\(([^)]+)\)", text):
            images[image] += 1
        for link in re.findall(r"(?<!!)\[([^\]]*)\]\(([^)]+)\)", text):
            links[link] += 1
        prose = re.sub(r"!?\[[^\]]*\]\([^)]+\)", " ", text)
        prose = " ".join(prose.split())
        if prose:
            blocks[prose] += 1
            text_blocks[prose] += 1
    return {
        "blocks": blocks,
        "headings": Counter(headings),
        "links": links,
        "link_destinations": Counter(destination for _, destination in links.elements()),
        "images": images,
        "tables": tables,
        "code_blocks": code_blocks,
        "text_blocks": text_blocks,
    }


def _counter_delta(left: Counter, right: Counter) -> tuple[list[Any], list[Any]]:
    removed, added = [], []
    for value in sorted(set(left) | set(right), key=repr):
        removed.extend([value] * max(0, left[value] - right[value]))
        added.extend([value] * max(0, right[value] - left[value]))
    return removed, added


def _directional_counter(left: Counter, right: Counter, max_length: int, limit: int) -> dict[str, Any]:
    only_left, only_right = _counter_delta(left, right)
    common_count = sum((left & right).values())
    return {
        "only_in_baseline": [_bounded_value(item, max_length) for item in only_left[:limit]],
        "only_in_candidate": [_bounded_value(item, max_length) for item in only_right[:limit]],
        "common_count": common_count,
        "baseline_count": sum(left.values()),
        "candidate_count": sum(right.values()),
        "omitted_baseline": max(0, len(only_left) - limit),
        "omitted_candidate": max(0, len(only_right) - limit),
    }


def _directional_headings(left: Counter, right: Counter, max_length: int, limit: int) -> dict[str, Any]:
    left_levels: dict[str, list[int]] = {}
    right_levels: dict[str, list[int]] = {}
    for level, text in left:
        left_levels.setdefault(text, []).extend([level] * left[(level, text)])
    for level, text in right:
        right_levels.setdefault(text, []).extend([level] * right[(level, text)])
    modified = []
    for text in sorted(set(left_levels) & set(right_levels)):
        old, new = left_levels[text], right_levels[text]
        for baseline_level, candidate_level in zip(old, new):
            if baseline_level != candidate_level:
                modified.append({"baseline_level": baseline_level, "candidate_level": candidate_level, "text": text})
    only_left, only_right = _counter_delta(left, right)
    for item in modified:
        only_left.remove((item["baseline_level"], item["text"]))
        only_right.remove((item["candidate_level"], item["text"]))
    return {
        "only_in_baseline": [_bounded_value(item, max_length) for item in only_left[:limit]],
        "only_in_candidate": [_bounded_value(item, max_length) for item in only_right[:limit]],
        "modified": [
            {
                "baseline": {"level": item["baseline_level"], "text": _clip(item["text"], max_length)},
                "candidate": {"level": item["candidate_level"], "text": _clip(item["text"], max_length)},
            }
            for item in modified[:limit]
        ],
        "common_count": sum((left & right).values()),
        "baseline_count": sum(left.values()),
        "candidate_count": sum(right.values()),
        "omitted_baseline": max(0, len(only_left) - limit),
        "omitted_candidate": max(0, len(only_right) - limit),
        "omitted_modified": max(0, len(modified) - limit),
    }


def _directional_pairs(left: Counter, right: Counter, max_length: int, limit: int) -> dict[str, Any]:
    only_left, only_right = _counter_delta(left, right)
    return {
        "only_in_baseline": [_bounded_value(item, max_length) for item in only_left[:limit]],
        "only_in_candidate": [_bounded_value(item, max_length) for item in only_right[:limit]],
        "common_count": sum((left & right).values()),
        "baseline_count": sum(left.values()),
        "candidate_count": sum(right.values()),
        "omitted_baseline": max(0, len(only_left) - limit),
        "omitted_candidate": max(0, len(only_right) - limit),
    }


def _directional_links(
    left: Counter[tuple[str, str]], right: Counter[tuple[str, str]], max_length: int, limit: int
) -> dict[str, Any]:
    only_left, only_right = _counter_delta(left, right)
    modifications = _link_text_changes(left, right, max_length)
    for item in modifications:
        old_link = (item["before"], item["destination"])
        new_link = (item["after"], item["destination"])
        if old_link in only_left:
            only_left.remove(old_link)
        if new_link in only_right:
            only_right.remove(new_link)
    return {
        "only_in_baseline": [
            {"text": _clip(item[0], max_length), "destination": _clip(item[1], max_length)}
            for item in only_left[:limit]
        ],
        "only_in_candidate": [
            {"text": _clip(item[0], max_length), "destination": _clip(item[1], max_length)}
            for item in only_right[:limit]
        ],
        "modified_text": [
            {"baseline_value": item["before"], "candidate_value": item["after"], "destination": item["destination"]}
            for item in modifications[:limit]
        ],
        "common_count": sum((left & right).values()),
        "baseline_count": sum(left.values()),
        "candidate_count": sum(right.values()),
        "omitted_baseline": max(0, len(only_left) - limit),
        "omitted_candidate": max(0, len(only_right) - limit),
        "omitted_modified": max(0, len(modifications) - limit),
    }


def _directional_text(left: Counter, right: Counter, max_length: int, limit: int) -> dict[str, Any]:
    base = _directional_counter(left, right, max_length, limit)
    changes = _text_block_changes(left, right, max_length)
    modified = []
    for item in changes:
        before = item["before"]
        after = item["after"]
        if before in base["only_in_baseline"]:
            base["only_in_baseline"].remove(before)
        if after in base["only_in_candidate"]:
            base["only_in_candidate"].remove(after)
        modified.append({"baseline_value": before, "candidate_value": after})
    base["modified"] = modified[:limit]
    base["omitted_modified"] = max(0, len(changes) - limit)
    return base


def _bounded_value(value: Any, max_length: int) -> Any:
    if isinstance(value, str):
        return _clip(value, max_length)
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], int):
        return {"level": value[0], "text": _clip(str(value[1]), max_length)}
    if isinstance(value, (tuple, list)):
        output = [_bounded_value(item, max_length) for item in value[:50]]
        if len(value) > 50:
            output.append("…")
        return output
    if isinstance(value, dict):
        output = {str(key): _bounded_value(item, max_length) for key, item in list(value.items())[:50]}
        if len(value) > 50:
            output["__omitted_fields__"] = len(value) - 50
        return output
    return value


def _limit_detail_budget(details: dict[str, Any], budget: int) -> int:
    total = 0
    remaining = budget
    for section in details.values():
        if not isinstance(section, dict):
            continue
        section_total = 0
        section_kept = 0
        for key in ("only_in_baseline", "only_in_candidate", "modified", "modified_text"):
            values = section.get(key)
            if not isinstance(values, list):
                continue
            original = len(values)
            take = min(original, remaining)
            section[key] = values[:take]
            remaining -= take
            section_total += original
            section_kept += take
        total += sum(value for key, value in section.items() if key.startswith("omitted_") and isinstance(value, int))
        total += section_total
        response_omitted = section_total - section_kept
        if response_omitted:
            section["omitted_by_response_limit"] = response_omitted
    return total


def _has_clipped(value: Any) -> bool:
    if isinstance(value, str):
        return value.endswith("…")
    if isinstance(value, dict):
        return "__omitted_fields__" in value or any(_has_clipped(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_clipped(item) for item in value)
    return False


def _trim_compare_detail(details: dict[str, Any]) -> bool:
    for section in reversed(list(details.values())):
        if not isinstance(section, dict):
            continue
        for key in ("only_in_candidate", "only_in_baseline", "modified", "modified_text"):
            values = section.get(key)
            if isinstance(values, list) and values:
                values.pop()
                section["omitted_by_response_limit"] = section.get("omitted_by_response_limit", 0) + 1
                return True
    return False


def _text_block_changes(left: Counter, right: Counter, max_length: int) -> list[dict[str, str]]:
    left_values = [value for value in left.elements() if not value.startswith(("heading:", "table:"))]
    right_values = [value for value in right.elements() if not value.startswith(("heading:", "table:"))]
    matcher = difflib.SequenceMatcher(a=left_values, b=right_values, autojunk=False)
    changes = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        old = "\n".join(left_values[i1:i2])
        new = "\n".join(right_values[j1:j2])
        changes.append(
            {
                "change": "modified" if old and new else "removed" if old else "added",
                "before": _clip(old, max_length),
                "after": _clip(new, max_length),
            }
        )
    return changes


def _link_text_changes(
    left: Counter[tuple[str, str]], right: Counter[tuple[str, str]], max_length: int
) -> list[dict[str, str]]:
    left_by_destination: dict[str, Counter[str]] = {}
    right_by_destination: dict[str, Counter[str]] = {}
    for (text, destination), count in left.items():
        left_by_destination.setdefault(destination, Counter())[text] += count
    for (text, destination), count in right.items():
        right_by_destination.setdefault(destination, Counter())[text] += count
    changes = []
    for destination in sorted(set(left_by_destination) & set(right_by_destination)):
        removed, added = _counter_delta(left_by_destination[destination], right_by_destination[destination])
        for old_text, new_text in zip(removed, added):
            changes.append(
                {
                    "change": "modified",
                    "destination": _clip(destination, max_length),
                    "before": _clip(old_text, max_length),
                    "after": _clip(new_text, max_length),
                }
            )
    return changes


def _structure_counts(structure: dict[str, Any]) -> dict[str, int]:
    return {
        "headings": sum(structure["headings"].values()),
        "links": sum(structure["links"].values()),
        "unique_link_destinations": len(structure["link_destinations"]),
        "images": sum(structure["images"].values()),
        "tables": sum(structure["tables"].values()),
        "code_blocks": sum(structure["code_blocks"].values()),
        "text_blocks": sum(structure["text_blocks"].values()),
    }


def _decision_summary(trace: Any) -> list[dict[str, Any]]:
    if not isinstance(trace, dict):
        return []
    summary = []
    for decision in trace.get("decisions", []):
        if not isinstance(decision, dict):
            continue
        summary.append(
            {
                key: decision[key]
                for key in (
                    "action",
                    "method",
                    "selector",
                    "matches",
                    "status",
                    "nodes_removed",
                    "nodes_unwrapped",
                    "duplicates_removed",
                    "include",
                    "exclude",
                    "unwrap",
                )
                if key in decision
            }
        )
    return summary[:20]


def _clip(value: str, length: int) -> str:
    return value if len(value) <= length else value[:length] + "…"


def _portable_criteria(value: dict[str, Any]) -> dict[str, Any]:
    """Return selector rules that can be reused on another HTML document."""
    return {
        "schema_version": value.get("schema_version", 1),
        "include": list(value.get("include", [])),
        "exclude": list(value.get("exclude", [])),
        "unwrap": list(value.get("unwrap", [])),
        "include_fallback": list(value.get("include_fallback", [])),
        "min_words": value.get("min_words", 50),
        "drop_text": list(value.get("drop_text", [])),
        "shared_cleanup": value.get("shared_cleanup", "auto"),
    }


def _replay_summary(value: dict[str, Any]) -> dict[str, Any]:
    """Summarize document-bound replay metadata without returning node ID lists."""
    return {
        "generated": bool(value.get("generated", False)),
        "replayable": bool(value.get("replayable", True)),
        "document_sha256": value.get("document_sha256"),
        "domdown_version": value.get("domdown_version"),
        "root_node_id": value.get("root_node_id"),
        "retained_node_count": len(value.get("retained_node_ids", [])),
        "adapter_removed_node_count": len(value.get("adapter_removed_node_ids", [])),
        "replay_key": value.get("replay_key"),
        "limitations": list(value.get("limitations", [])),
    }


def _discovery_candidate_rows(evidence: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    rows = []
    for item in evidence[:limit]:
        node = item.get("node")
        if not item.get("selector"):
            continue
        text = item.get("sample_text", "")
        text_start = text[:160]
        text_end = text[-160:] if len(text) > 160 else ""
        overlap = max(0, len(text_start) + len(text_end) - len(text))
        if overlap:
            text_end = text_end[overlap:]
        rows.append(
            {
                "selector": item["selector"],
                "dom_path": item.get("dom_path"),
                "tag": item.get("tag"),
                "id": item.get("id"),
                "classes": item.get("classes", []),
                "native_rank": item.get("native_rank"),
                "native_rank_score": item.get("native_rank_score"),
                "native_metrics": item.get("metrics", {}),
                "decision": item.get("decision"),
                "selected_after_refinement": item.get("selected_after_refinement", False),
                "phase": item.get("phase"),
                "text_start": text_start,
                "text_end": text_end,
                "text_truncated": len(text_start) + len(text_end) < len(text),
            }
        )
    return rows


def _tree_node_summary(node: Tag, selector_builder: Any, path_builder: Any, descendant_count: int) -> dict[str, Any]:
    children = [child for child in node.children if isinstance(child, Tag)]
    return {
        "tag": node.name,
        "path": path_builder(node),
        "selector": selector_builder(node),
        "child_count": len(children),
        "descendant_count": descendant_count,
    }


def _count_tree_nodes(node: dict[str, Any]) -> int:
    return 1 + sum(_count_tree_nodes(child) for child in node.get("children", []))


def _add_tree_continuations(node: dict[str, Any]) -> None:
    if node.get("children_truncated"):
        shown = len(node.get("children", []))
        summarized = len(node.get("omitted_children", []))
        node["continue_with"] = {
            "tool": "dom_query",
            "selector": f"{node['selector']} > *",
            "offset": shown + summarized,
            "limit": 20,
        }
    for child in node.get("children", []):
        _add_tree_continuations(child)


def _prune_one_tree_branch(node: dict[str, Any]) -> bool:
    children = node.get("children", [])
    for child in reversed(children):
        if _prune_one_tree_branch(child):
            return True
    if children:
        removed = children.pop()
        summary = {key: removed.get(key) for key in ("tag", "path", "selector", "child_count", "descendant_count")}
        omitted = node.setdefault("omitted_children", [])
        if len(omitted) < 20:
            omitted.insert(0, summary)
        else:
            node["omitted_summaries_truncated"] = True
        node["omitted_child_count"] = node.get("omitted_child_count", 0) + 1
        node["omitted_descendant_count"] = (
            node.get("omitted_descendant_count", 0) + 1 + (removed.get("descendant_count") or 0)
        )
        node["children_truncated"] = True
        return True
    omitted = node.get("omitted_children", [])
    if omitted:
        omitted.pop()
        node["omitted_summaries_truncated"] = True
        return True
    return False


def _dom_path(node: Tag) -> str:
    parts = []
    current: Tag | None = node
    while isinstance(current, Tag):
        if current.name == "[document]":
            break
        siblings = (
            [sibling for sibling in current.parent.find_all(current.name, recursive=False)]
            if isinstance(current.parent, Tag)
            else [current]
        )
        parts.append(f"{current.name}:nth-of-type({siblings.index(current) + 1})")
        current = current.parent if isinstance(current.parent, Tag) else None
    return " > ".join(reversed(parts))


def _css_escape(value: str) -> str:
    return soupsieve.escape(value)


def _options_from(value: DomdownOptions | dict[str, Any] | None) -> DomdownOptions:
    if value is None or isinstance(value, DomdownOptions):
        return value or DomdownOptions(allow_external_fetches=False)
    if not isinstance(value, dict):
        raise TypeError("options must be DomdownOptions, an object, or null")
    names = {field.name for field in fields(DomdownOptions)}
    unknown = set(value) - names
    if unknown:
        key = sorted(unknown)[0]
        raise ValueError(f"options.{key}: unknown DomdownOptions field. Allowed fields: {', '.join(sorted(names))}")
    boolean_fields = {
        "extract_metadata",
        "emit_frontmatter",
        "prefer_article_body",
        "preserve_images",
        "preserve_tables",
        "preserve_code_blocks",
        "strip_hidden",
        "allow_external_fetches",
    }
    string_fields = {"base_url", "created", "author_priority"}
    sequence_fields = {"frontmatter_tags", "remove_selectors", "keep_selectors", "unwrap_selectors"}
    for key, item in value.items():
        if key in boolean_fields and type(item) is not bool:
            raise ValueError(f"options.{key}: expected a boolean")
        if key in string_fields and item is not None and not isinstance(item, str):
            raise ValueError(f"options.{key}: expected a string or null")
        if key in sequence_fields:
            if not isinstance(item, (list, tuple)) or any(not isinstance(entry, str) for entry in item):
                raise ValueError(f"options.{key}: expected an array of strings")
        if key == "frontmatter_opts" and not isinstance(item, dict):
            raise ValueError("options.frontmatter_opts: expected an object")
    normalized = {
        key: tuple(item) if key in sequence_fields and isinstance(item, list) else item for key, item in value.items()
    }
    values = {"allow_external_fetches": False, **normalized}
    return DomdownOptions(**values)


def _validate_limit(name: str, value: int, minimum: int, maximum: int) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer from {minimum} to {maximum}")


def _require_html(html: str) -> None:
    if not isinstance(html, str):
        raise TypeError("html must be a string")


def _require_selector(selector: str) -> str:
    if not isinstance(selector, str) or not selector.strip():
        raise ValueError("selector must be a non-empty CSS selector")
    return selector


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if hasattr(value, "__dataclass_fields__"):
        from dataclasses import asdict

        return _json_value(asdict(value))
    return str(value)


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _nullable_string() -> dict[str, Any]:
    return {"type": ["string", "null"], "default": None}


def _array_schema(description: str, default: list[Any]) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "string", "minLength": 1},
        "default": default,
        "description": description,
    }


_criteria_json_schema = criteria_schema()["criteria"]
_options_json_schema = criteria_schema()["options"]
_tool_options_schema = json.loads(json.dumps(_options_json_schema))
_tool_options_schema["properties"]["allow_external_fetches"]["default"] = False
_tool_options_schema["properties"]["allow_external_fetches"][
    "description"
] = "Tool default is false; enable only to permit GitHub release fragment requests."
_document_schema = {
    "type": "object",
    "required": ["id", "html"],
    "additionalProperties": False,
    "properties": {"id": {"type": "string", "minLength": 1, "maxLength": 256}, "html": {"type": "string"}},
}
_batch_document_schema = {
    "type": "object",
    "required": ["id", "html"],
    "additionalProperties": False,
    "properties": {
        **_document_schema["properties"],
        "base_url": {"type": "string", "description": "Per-document override for options.base_url."},
    },
}
_criteria_argument_schema = {
    "oneOf": [_criteria_json_schema, {"type": "string"}, {"type": "null"}],
    "description": "Omit for discovery; serialized objects require schema_version=1.",
}
_required_criteria_argument_schema = {
    "oneOf": [_criteria_json_schema, {"type": "string"}],
    "description": "Provide ExtractionCriteria v1 as a serialized object or JSON string.",
}
_result_schema = {
    "type": "object",
    "required": ["markdown"],
    "properties": {
        "id": {"type": "string", "maxLength": 256},
        "markdown": {"type": "string"},
        "markdown_sha256": {"type": "string"},
        "markdown_truncated": {"type": "boolean"},
        "criteria": {"type": ["object", "null"]},
        "warnings": {"type": "array", "items": {"type": "string"}},
    },
}

TOOLS = [
    {
        "name": "run",
        "description": "Convert one HTML document; omit criteria for discovery or provide serialized ExtractionCriteria. Options control conversion, not the result format.",
        "parameters": {
            "type": "object",
            "required": ["html"],
            "additionalProperties": False,
            "properties": {
                "html": {"type": "string", "description": "Original HTML string."},
                "options": _tool_options_schema,
                "criteria": _criteria_argument_schema,
                "max_markdown_length": {
                    "type": ["integer", "null"],
                    "minimum": 0,
                    "maximum": 1000000,
                    "default": None,
                    "description": "Optional response-only character cap for markdown and document; hashes and full lengths remain available.",
                },
                "include_trace": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to include the full pipeline trace in the response.",
                },
                "include_full_criteria": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include document-bound replay node IDs in criteria_full; the default returns portable rules plus a replay summary.",
                },
            },
        },
    },
    {
        "name": "criteria_schema",
        "description": "Return versioned ExtractionCriteria and DomdownOptions contracts, including a valid serialized example.",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {}},
    },
    {
        "name": "dom_tree",
        "description": "Inspect a bounded DOM hierarchy. Use returned selectors to continue with dom_tree or dom_query.",
        "parameters": {
            "type": "object",
            "required": ["html"],
            "additionalProperties": False,
            "properties": {
                "html": {"type": "string"},
                "selector": {"type": ["string", "null"], "description": "Optional CSS root selector."},
                "max_depth": {"type": "integer", "minimum": 0, "maximum": 100, "default": 6},
                "max_nodes": {"type": "integer", "minimum": 1, "maximum": 10000, "default": 200},
                "max_text_length": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 120},
                "max_response_chars": {
                    "type": "integer",
                    "minimum": 1000,
                    "maximum": 1000000,
                    "default": 24000,
                    "description": "Hard response-size limit in characters.",
                },
            },
        },
    },
    {
        "name": "dom_query",
        "description": "Query elements by CSS selector with attributes, DOM path, HTML/text samples, and pagination.",
        "parameters": {
            "type": "object",
            "required": ["html", "selector"],
            "additionalProperties": False,
            "properties": {
                "html": {"type": "string"},
                "selector": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 20},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "max_html_length": {"type": "integer", "minimum": 0, "default": 20000},
                "max_text_length": {"type": "integer", "minimum": 0, "default": 2000},
                "max_response_chars": {"type": "integer", "minimum": 1000, "maximum": 1000000, "default": 24000},
            },
        },
    },
    {
        "name": "criteria_match",
        "description": "Measure selector matches on original DOMs; optional pipeline traces separately report extraction effects.",
        "parameters": {
            "type": "object",
            "required": ["documents", "criteria"],
            "additionalProperties": False,
            "properties": {
                "documents": {"type": "array", "minItems": 1, "maxItems": 500, "items": _document_schema},
                "criteria": _required_criteria_argument_schema,
                "sample_limit": {"type": "integer", "minimum": 0, "maximum": 100, "default": 5},
                "sample_text_length": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 160},
                "include_pipeline_effects": {"type": "boolean", "default": True},
                "include_pipeline_trace": {"type": "boolean", "default": False},
                "max_response_chars": {"type": "integer", "minimum": 1000, "maximum": 1000000, "default": 24000},
            },
        },
    },
    {
        "name": "batch_run",
        "description": "Run DomDown independently per document. Compact results retain hashes, metrics, criteria, warnings and decision summaries without full Markdown or trace.",
        "parameters": {
            "type": "object",
            "required": ["documents"],
            "additionalProperties": False,
            "properties": {
                "documents": {"type": "array", "maxItems": 500, "items": _batch_document_schema},
                "options": _tool_options_schema,
                "criteria": _criteria_argument_schema,
                "compact": {"type": "boolean", "default": False},
                "max_markdown_length": {"type": "integer", "minimum": 0, "maximum": 1000000, "default": 20000},
                "include_trace": {
                    "type": "boolean",
                    "default": True,
                    "description": "Includes full traces only when compact is false.",
                },
                "max_response_chars": {"type": "integer", "minimum": 1000, "maximum": 1000000, "default": 24000},
            },
        },
    },
    {
        "name": "compare",
        "description": "Compare baseline and candidate results. Every difference is oriented explicitly; reports evidence, never quality scores.",
        "parameters": {
            "type": "object",
            "required": ["baseline", "candidate"],
            "additionalProperties": False,
            "properties": {
                "baseline": _result_schema,
                "candidate": _result_schema,
                "max_differences": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 100},
                "max_text_length": {"type": "integer", "minimum": 1, "maximum": 10000, "default": 400},
                "compact": {"type": "boolean", "default": False},
                "max_response_chars": {"type": "integer", "minimum": 1000, "maximum": 1000000, "default": 24000},
            },
        },
    },
    {
        "name": "dom_text_map",
        "description": "Map normalized DOM text to bounded regions and optionally locate a literal text fragment, including across inline elements.",
        "parameters": {
            "type": "object",
            "required": ["html"],
            "additionalProperties": False,
            "properties": {
                "html": {
                    "description": "One HTML string, or an array of identified {id, html} documents.",
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "minItems": 1, "maxItems": 500, "items": _batch_document_schema},
                    ],
                },
                "selector": {
                    "type": ["string", "null"],
                    "default": None,
                    "description": "Optional CSS selector limiting inspection to its first matched element.",
                },
                "text": {
                    "type": ["string", "null"],
                    "default": None,
                    "description": "Optional literal text fragment to find, including across inline elements.",
                },
                "max_regions": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 100},
                "min_text_chars": {"type": "integer", "minimum": 0, "maximum": 1000000, "default": 100},
                "max_depth": {"type": "integer", "minimum": 0, "maximum": 100, "default": 12},
                "sample_chars": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 250},
                "include_metrics": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include direct/descendant text and structural metrics.",
                },
                "max_response_chars": {"type": "integer", "minimum": 1000, "maximum": 1000000, "default": 24000},
            },
        },
    },
    {
        "name": "discover",
        "description": "Run native automatic discovery and return replayable criteria, selected-root evidence, pipeline decisions, metrics, and warnings without returning Markdown.",
        "parameters": {
            "type": "object",
            "required": ["html"],
            "additionalProperties": False,
            "properties": {
                "html": {"type": "string", "description": "Original HTML string; discovery does not fetch URLs."},
                "options": _tool_options_schema,
                "max_response_chars": {
                    "type": "integer",
                    "minimum": 1000,
                    "maximum": 1000000,
                    "default": 24000,
                    "description": "Response character cap; decision rows may be omitted and counted when necessary.",
                },
                "max_candidates": {"type": "integer", "minimum": 1, "maximum": 500, "default": 20},
                "include_full_criteria": {"type": "boolean", "default": False},
            },
        },
    },
]

__all__ = [
    "run",
    "criteria_schema",
    "dom_tree",
    "dom_query",
    "criteria_match",
    "batch_run",
    "compare",
    "dom_text_map",
    "discover",
    "TOOLS",
]
