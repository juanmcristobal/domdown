from __future__ import annotations

import copy
import importlib.util
import json

import pytest

from domdown.structured import (
    html_to_json,
    html_to_semantic_json as _html_to_semantic_json,
    iter_logical_blocks,
    structured_to_semantic_json as _structured_to_semantic_json,
)


# These tests pin the schema-v1 compatibility contract. New compact-default
# behavior is covered in test_semantic_compact.py.
def html_to_semantic_json(*args, **kwargs):
    return _html_to_semantic_json(*args, detailed=True, **kwargs)


def structured_to_semantic_json(*args, **kwargs):
    return _structured_to_semantic_json(*args, detailed=True, **kwargs)


requires_sentencex = pytest.mark.skipif(
    importlib.util.find_spec("sentencex") is None,
    reason="SentenceX is an optional dependency; install domdown[sentencex] to run segmentation tests",
)


@pytest.mark.parametrize(
    ("language", "html", "expected"),
    [
        (
            "en",
            "<p>First sentence. Second sentence.</p>",
            ["First sentence.", "Second sentence."],
        ),
        (
            "es-ES",
            "<p>Primera oración. ¿Qué ocurre? Fin.</p>",
            ["Primera oración.", "¿Qué ocurre?", "Fin."],
        ),
    ],
)
@requires_sentencex
def test_semantic_projection_keeps_paragraph_group_and_sentence_spans(
    language, html, expected
):
    semantic = html_to_semantic_json(
        f"<html lang='{language}'><body>{html}</body></html>"
    )
    paragraphs = [block for block in semantic["blocks"] if block["type"] == "paragraph"]

    assert len(paragraphs) == 1
    paragraph = paragraphs[0]
    assert [
        paragraph["text"][span["start"] : span["end"]]
        for span in paragraph["sentences"]
    ] == expected
    assert semantic["segmentation"]["status"] == "enabled"
    assert semantic["segmentation"]["language"] == language.split("-")[0].lower()
    assert all(
        0 <= span["start"] < span["end"] <= len(paragraph["text"])
        for span in paragraph["sentences"]
    )


@requires_sentencex
def test_semantic_projection_offsets_preserve_inline_annotations_and_repeated_links():
    semantic = html_to_semantic_json(
        '<html lang="en"><body><p>The <strong>same</strong> <a href="/one">term</a> and '
        '<a href="/two">term</a> use <code>foo.bar()</code>.</p></body></html>',
        # URL resolution is covered by the same preparation path as html_to_json.
    )
    paragraph = semantic["blocks"][0]
    links = [
        annotation
        for annotation in paragraph["annotations"]
        if annotation["type"] == "link"
    ]

    assert paragraph["text"] == "The same term and term use foo.bar()."
    assert [paragraph["text"][item["start"] : item["end"]] for item in links] == [
        "term",
        "term",
    ]
    assert [item["href"] for item in links] == ["/one", "/two"]
    assert any(item["type"] == "strong" for item in paragraph["annotations"])
    assert any(item["type"] == "inline_code" for item in paragraph["annotations"])


@requires_sentencex
def test_semantic_projection_handles_hard_breaks_without_forcing_a_boundary():
    document = html_to_json(
        '<html lang="en"><body><p>First line<br>continues. Next.</p></body></html>'
    )
    semantic = structured_to_semantic_json(document)
    paragraph = semantic["blocks"][0]

    assert paragraph["text"] == "First line\ncontinues. Next."
    assert [
        paragraph["text"][span["start"] : span["end"]]
        for span in paragraph["sentences"]
    ] == [
        "First line\ncontinues.",
        "Next.",
    ]
    assert any(
        item["type"] == "hard_break"
        and paragraph["text"][item["start"] : item["end"]] == "\n"
        for item in paragraph["annotations"]
    )


@requires_sentencex
def test_semantic_projection_protects_atomic_blocks_and_preserves_exact_preformatted_text():
    html = (
        '<html lang="en"><body><h2>Section</h2><p>Intro.</p>'
        '<pre class="language-python">  def f():\n\n    return 2.4.8\n</pre>'
        '<table><tr><th rowspan="2">A</th><td><a href="/x">cell</a></td></tr></table>'
        '<ol start="3"><li><p>List text.</p><ul><li>Nested</li></ul></li></ol>'
        '<figure><img src="/image" alt="Diagram"><figcaption>Caption</figcaption></figure>'
        "<blockquote><p>Quote text.</p></blockquote></body></html>"
    )
    structured = html_to_json(html)
    semantic = structured_to_semantic_json(structured)

    assert [block["type"] for block in semantic["blocks"]] == [
        "heading",
        "paragraph",
        "preformatted",
        "table",
        "list",
        "image",
        "caption",
        "quote",
    ]
    assert semantic["blocks"][2]["text"] == "  def f():\n\n    return 2.4.8\n"
    assert semantic["blocks"][2]["language_hint"] == "python"
    assert semantic["blocks"][3]["rows"][0]["cells"][0]["rowspan"] == 2
    assert semantic["blocks"][4]["items"][0]["blocks"][1]["type"] == "list"
    assert semantic["blocks"][5]["alt"] == "Diagram"
    assert semantic["blocks"][7]["blocks"][0]["content"] == ["Quote text."]
    # Protected descendants are kept only inside their owning atomic structure.
    assert [block.type for block in iter_logical_blocks(structured)] == [
        "heading",
        "text",
        "preformatted",
        "table",
        "list",
        "image",
        "caption",
        "quote",
    ]


@requires_sentencex
def test_semantic_projection_supports_language_fallback_and_no_segmentation():
    missing_language = html_to_semantic_json("<article><p>One. Two.</p></article>")
    paragraph = missing_language["blocks"][0]
    assert missing_language["segmentation"]["language"] == "en"
    assert missing_language["segmentation"]["language_source"] == "fallback"
    assert paragraph.get("sentence_status", "segmented") == "segmented"
    assert any("English fallback" in item for item in missing_language["limitations"])

    not_requested = html_to_semantic_json(
        "<html lang='en'><p>One. Two.</p></html>", segment_sentences=False
    )
    assert not_requested["blocks"][0]["sentences"] == []
    assert not_requested["blocks"][0]["sentence_status"] == "not_requested"


def test_invalid_language_is_reported_without_claiming_segmentation():
    semantic = html_to_semantic_json(
        "<p>Unsegmented intact paragraph.</p>", language="English language"
    )
    assert semantic["blocks"][0]["sentence_status"] == "unsupported_language"
    assert semantic["blocks"][0]["sentences"] == []
    assert any(
        "Unsupported language identifier" in item for item in semantic["limitations"]
    )


@requires_sentencex
def test_semantic_projection_is_deterministic_and_does_not_mutate_structured_document():
    structured = html_to_json(
        '<html lang="en"><body><span class="cms"><p>A <sup data-n="1">2</sup>.</p>'
        '<p><a href="/same">Same</a> and <a href="/same">Same</a>.</p></span></body></html>'
    )
    before = copy.deepcopy(structured)
    first = structured_to_semantic_json(structured)
    second = structured_to_semantic_json(structured)

    assert structured == before
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        second, ensure_ascii=False, sort_keys=True
    )
    paragraphs = [block for block in first["blocks"] if block["type"] == "paragraph"]
    assert len(paragraphs) == 2
    assert all(
        block["source_wrappers"][0]["attributes"]["class"] == ["cms"]
        for block in paragraphs
    )
    assert any(item["type"] == "superscript" for item in paragraphs[0]["annotations"])


@requires_sentencex
def test_transparent_wrappers_are_summarized_and_math_remains_atomic():
    semantic = html_to_semantic_json(
        '<html lang="en"><span class="cms" data-part="story"><p>First.</p><p>Second.</p></span>'
        '<math aria-label="x squared"><msup><mi>x</mi><mn>2</mn></msup></math></html>'
    )
    assert [block["type"] for block in semantic["blocks"]] == [
        "paragraph",
        "paragraph",
        "unknown",
    ]
    assert semantic["blocks"][0]["source_wrappers"] == [
        {
            "type": "transparent_wrapper",
            "tag": "span",
            "attributes": {"class": ["cms"], "data-part": "story"},
        }
    ]
    assert "First." not in json.dumps(semantic["blocks"][0]["source_wrappers"])
    math = semantic["blocks"][2]
    assert math["tag"] == "math"
    assert math["attributes"]["aria-label"] == "x squared"
    assert math["content"][0]["tag"] == "msup"


@requires_sentencex
def test_zero_width_heading_anchor_keeps_its_destination_after_edge_trim():
    semantic = html_to_semantic_json(
        '<html lang="en"><h2><a href="#section">'
        '<span class="header-link"></span></a> Section title</h2></html>'
    )
    heading = semantic["blocks"][0]
    link = next(item for item in heading["annotations"] if item["type"] == "link")
    assert heading["text"] == "Section title"
    assert link["href"] == "#section"
    assert link["start"] == link["end"] == 0


@requires_sentencex
def test_embedded_image_payload_policy_is_preserved_in_semantic_projection():
    html = '<html lang="en"><p>Diagram <img src="data:image/png;base64,AAAA" alt="A chart"></p></html>'
    kept = html_to_semantic_json(html)
    omitted = html_to_semantic_json(html, omit_embedded_image_data=True)
    kept_image = next(item for item in kept["blocks"] if item["type"] == "image")
    omitted_image = next(item for item in omitted["blocks"] if item["type"] == "image")
    assert kept_image["src"] == "data:image/png;base64,AAAA"
    assert omitted_image["src"] is None
    assert omitted_image["src_omitted"] == "data_uri"
    assert omitted_image["alt"] == "A chart"


@requires_sentencex
def test_semantic_pipeline_does_not_render_markdown_and_structured_json_is_unchanged(
    monkeypatch,
):
    def fail_markdown(*_args, **_kwargs):
        raise AssertionError("semantic JSON must not invoke Markdown")

    monkeypatch.setattr("domdown.stages.markdown.render_markdown", fail_markdown)
    html = '<html lang="en"><body><p>Text. More text.</p></body></html>'
    structured_before = html_to_json(html)
    semantic = html_to_semantic_json(html)
    assert semantic["blocks"][0]["text"] == "Text. More text."
    assert html_to_json(html) == structured_before


def test_markdown_pipeline_does_not_invoke_structured_extraction_or_sentencex(
    monkeypatch,
):
    from domdown import DomdownOptions, HtmlToMarkdownPipeline

    def fail_structured(*_args, **_kwargs):
        raise AssertionError("Markdown must not invoke structured extraction")

    monkeypatch.setattr("domdown.structured.extractor.extract_blocks", fail_structured)
    monkeypatch.setattr(
        "domdown.structured.sentencex_adapter.sentence_ranges", fail_structured
    )
    result = HtmlToMarkdownPipeline(DomdownOptions(emit_frontmatter=False)).run(
        "<article><p>Markdown still works.</p></article>"
    )
    assert result.document.strip() == "Markdown still works."


@requires_sentencex
def test_paragraph_and_sentence_offsets_use_unicode_codepoints_and_keep_gaps():
    semantic = html_to_semantic_json('<html lang="en"><p>😀 Café.<br>Next.</p></html>')
    paragraph = semantic["blocks"][0]
    assert [
        paragraph["text"][span["start"] : span["end"]]
        for span in paragraph["sentences"]
    ] == ["😀 Café.", "Next."]
    first, second = paragraph["sentences"]
    assert paragraph["text"][first["end"] : second["start"]] == "\n"
    assert first["start"] == 0
    assert len(paragraph["text"][: first["end"]]) == first["end"]


def test_sentencex_missing_dependency_has_installation_guidance(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def import_without_sentencex(name, *args, **kwargs):
        if name == "sentencex":
            raise ImportError("not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_sentencex)
    with pytest.raises(ImportError, match=r"pip install domdown\[sentencex\]"):
        html_to_semantic_json('<html lang="en"><p>Needs segmentation.</p></html>')


def test_structured_and_non_segmenting_semantic_apis_work_without_sentencex(
    monkeypatch,
):
    import builtins

    real_import = builtins.__import__

    def import_without_sentencex(name, *args, **kwargs):
        if name == "sentencex":
            raise ImportError("not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_sentencex)
    html = '<html lang="en"><p>Complete text.</p></html>'
    assert html_to_json(html)["blocks"][0]["type"] == "text"
    semantic = html_to_semantic_json(html, segment_sentences=False)
    assert semantic["blocks"][0]["text"] == "Complete text."
    assert semantic["blocks"][0]["sentence_status"] == "not_requested"


@requires_sentencex
def test_sentencex_technical_control_examples_are_not_split_inside_identifiers():
    cases = [
        (
            "We use version 2.4.8. Another sentence.",
            ["We use version 2.4.8.", "Another sentence."],
        ),
        (
            "e.g. this works. The U.S. team agrees.",
            ["e.g. this works.", "The U.S. team agrees."],
        ),
        (
            "Visit example.com. See https://example.com/a.b. Done.",
            ["Visit example.com.", "See https://example.com/a.b.", "Done."],
        ),
        (
            "Use example[.]com and 192.168.1.1. Next.",
            ["Use example[.]com and 192.168.1.1.", "Next."],
        ),
        (
            "Edit AGENTS.md or shared-core.js. Next.",
            ["Edit AGENTS.md or shared-core.js.", "Next."],
        ),
        (
            "Call chrome.scripting.executeScript(). Done.",
            ["Call chrome.scripting.executeScript().", "Done."],
        ),
        ("CVE-2024-12345 is fixed. Next.", ["CVE-2024-12345 is fixed.", "Next."]),
    ]
    for text, expected in cases:
        semantic = html_to_semantic_json(f'<html lang="en"><p>{text}</p></html>')
        paragraph = semantic["blocks"][0]
        assert [
            paragraph["text"][span["start"] : span["end"]]
            for span in paragraph["sentences"]
        ] == expected


@requires_sentencex
def test_url_period_protection_uses_structured_link_offsets_and_restores_exact_text():
    semantic = html_to_semantic_json(
        '<html lang="en"><p>Read <a href="https://example.com/a.b">'
        "https://example.com/a.b</a>. Then continue.</p></html>"
    )
    paragraph = semantic["blocks"][0]
    assert [
        paragraph["text"][span["start"] : span["end"]]
        for span in paragraph["sentences"]
    ] == [
        "Read https://example.com/a.b.",
        "Then continue.",
    ]
    assert "\ue000" not in paragraph["text"]
    link = next(item for item in paragraph["annotations"] if item["type"] == "link")
    assert paragraph["text"][link["start"] : link["end"]] == "https://example.com/a.b"


@pytest.mark.parametrize("tag", ["code", "kbd", "samp"])
@requires_sentencex
def test_inline_code_like_spans_protect_internal_sentence_marks(tag):
    semantic = html_to_semantic_json(
        f'<html lang="en"><p>The literal <{tag}>foo. Bar</{tag}> remains intact. Next.</p></html>'
    )
    paragraph = semantic["blocks"][0]
    assert [
        paragraph["text"][span["start"] : span["end"]]
        for span in paragraph["sentences"]
    ] == [
        "The literal foo. Bar remains intact.",
        "Next.",
    ]
    code = next(
        item for item in paragraph["annotations"] if item["type"] == "inline_code"
    )
    assert paragraph["text"][code["start"] : code["end"]] == "foo. Bar"
