from __future__ import annotations

import json

import pytest

from domdown import DomdownOptions, ExtractionCriteria, HtmlToMarkdownPipeline
from domdown.structured import SCHEMA_VERSION, SEMANTIC_SCHEMA_VERSION, html_to_json, iter_logical_blocks, logical_text


def _sample_html() -> str:
    return """<!doctype html>
    <html><head><title>Structured Example</title><link rel="canonical" href="https://example.test/story"></head>
    <body><main><article>
      <h1>Technical analysis</h1>
      <p>The <strong>application</strong> was analyzed. See <a href="/guide">the guide</a>, then call <code>check()</code>.</p>
      <div>Direct text <span>with inline text</span><p>Nested paragraph.</p>After paragraph.</div>
      <pre class="language-python">def example():\n    return True\n</pre>
      <ul><li>First<ul><li>Nested item</li></ul></li><li>Second</li></ul>
      <table><thead><tr><th scope="col">Name</th><th colspan="2">Value</th></tr></thead>
        <tbody><tr><td>Alpha</td><td>One</td><td>Two</td></tr></tbody></table>
      <blockquote><p>A quoted statement.</p></blockquote>
      <figure><img data-src="/image.png" alt="Diagram"><figcaption>System diagram</figcaption></figure>
      <figure><custom-frame><div><img src="/nested.png" alt=""></div><custom-caption><div><figcaption><em>Nested caption</em></figcaption></div></custom-caption></custom-frame></figure>
      <details open><summary>More details</summary><pre>preserved\n  with spaces\n</pre></details>
    </article></main></body></html>"""


def _all_blocks(value):
    if isinstance(value, dict):
        if "type" in value:
            yield value
        for key, child in value.items():
            if key != "type":
                yield from _all_blocks(child)
    elif isinstance(value, list):
        for child in value:
            yield from _all_blocks(child)


def _flatten_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(_flatten_text(item) for item in value)
    if isinstance(value, dict):
        if value.get("type") == "preformatted":
            return value.get("text", "")
        if value.get("type") == "inline_code":
            return value.get("text", "")
        if "content" in value:
            return _flatten_text(value["content"])
        parts = []
        for key in ("blocks", "items", "rows", "cells"):
            if key in value:
                parts.append(_flatten_text(value[key]))
        return "".join(parts)
    return ""


def test_html_to_json_uses_prepared_metadata_urls_and_ordered_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_markdown(*_args, **_kwargs):
        raise AssertionError("structured extraction must stop before Markdown rendering")

    monkeypatch.setattr("domdown.stages.markdown.render_markdown", fail_markdown)
    result = html_to_json(_sample_html(), DomdownOptions(base_url="https://example.test/story"))

    assert result["schema_version"] == SCHEMA_VERSION == 2
    assert SEMANTIC_SCHEMA_VERSION == 6
    assert result["metadata"]["title"] == "Structured Example"
    assert result["metadata"]["canonical_url"] == "https://example.test/story"
    blocks = result["blocks"]
    assert [block["type"] for block in blocks] == [
        "heading",
        "text",
        "text",
        "text",
        "text",
        "preformatted",
        "list",
        "table",
        "quote",
        "image",
        "image",
        "unknown",
    ]
    text_block = blocks[1]
    assert {part.get("type") for part in text_block["content"] if isinstance(part, dict)} == {
        "strong",
        "link",
        "inline_code",
    }
    link = next(part for part in text_block["content"] if isinstance(part, dict) and part.get("type") == "link")
    assert link["href"] == "https://example.test/guide"
    assert blocks[5] == {
        "type": "preformatted",
        "language_hint": "python",
        "text": "def example():\n    return True\n",
    }
    assert blocks[6]["items"][0]["blocks"][1]["items"][0]["blocks"][0]["content"] == ["Nested item"]
    assert blocks[7]["rows"][0]["cells"][1]["colspan"] == 2
    assert blocks[9]["src"] == "https://example.test/image.png"
    assert blocks[9]["alt"] == "Diagram"
    assert blocks[9]["caption"] == ["System diagram"]
    unknown = blocks[-1]
    nested_pre = [block for block in _all_blocks(unknown) if block["type"] == "preformatted"]
    assert nested_pre[0]["text"] == "preserved\n  with spaces\n"
    assert json.dumps(result, ensure_ascii=False)


def test_figure_captions_survive_nested_custom_markup_and_empty_alt_stays_empty() -> None:
    result = html_to_json(
        '<article><figure><custom-frame><div><img src="/nested.png" alt=""></div>'
        "<custom-caption><div><figcaption><em>Nested </em><custom-label>caption</custom-label></figcaption></div>"
        "</custom-caption></custom-frame></figure></article>"
    )
    image = next(block for block in result["blocks"] if block["type"] == "image")
    assert image["alt"] == ""
    assert image["caption"] == [
        {"type": "emphasis", "content": ["Nested "]},
        {
            "type": "unknown",
            "tag": "custom-label",
            "attributes": {},
            "content": [{"type": "text", "content": ["caption"]}],
        },
    ]


def test_figure_caption_stays_unassociated_with_multiple_images_and_preserves_picture_sources() -> None:
    result = html_to_json(
        '<article><figure><picture><source srcset="/wide.webp 2x">'
        '<img src="/one.png" alt="One"></picture><div>Before <img src="/two.png" alt="Two"> after</div>'
        "<div><figcaption>Composite caption</figcaption><p>Figure note</p></div></figure>"
        '<figure><img src="/bare.png" alt="Bare"></figure>'
        "<figcaption>Standalone caption</figcaption></article>"
    )
    images = [block for block in result["blocks"] if block["type"] == "image"]
    captions = [block for block in result["blocks"] if block["type"] == "caption"]
    assert images[0]["sources"][0]["srcset"] == "/wide.webp 2x"
    assert [image["src"] for image in images] == ["/one.png", "/two.png", "/bare.png"]
    assert not any("caption" in image for image in images)
    assert [block["content"] for block in captions] == [["Composite caption"], ["Standalone caption"]]
    ordered_content = [
        (block["type"], block.get("content", [None])[0] if block.get("type") == "text" else block.get("src"))
        for block in result["blocks"]
        if block["type"] in {"text", "image"}
    ]
    assert ordered_content == [
        ("image", "/one.png"),
        ("text", "Before"),
        ("image", "/two.png"),
        ("text", "after"),
        ("text", "Figure note"),
        ("image", "/bare.png"),
    ]
    assert any(block.get("content") == ["Figure note"] for block in result["blocks"])


def test_preformatted_text_is_exact_from_prepared_dom() -> None:
    html = "<article><p>Body text stays prose.</p><pre><code> one\n    two\n\n</code></pre></article>"
    result = html_to_json(html)
    pre = next(block for block in result["blocks"] if block["type"] == "preformatted")
    assert pre["text"] == " one\n    two\n\n"


def test_logical_text_keeps_inline_order_and_structure() -> None:
    result = html_to_json(
        "<article><p>The application uses <strong>HTTP</strong>. It loads "
        '<code>example.dll</code> from <a href="/guide">the guide</a>.</p></article>'
    )
    blocks = list(iter_logical_blocks(result))
    assert len(blocks) == 1
    assert blocks[0].is_narrative
    assert blocks[0].text == "The application uses HTTP. It loads example.dll from the guide."
    assert blocks[0].block is result["blocks"][0]
    assert any(part.get("type") == "link" for part in blocks[0].block["content"] if isinstance(part, dict))


def test_logical_text_preserves_spaces_at_inline_boundaries() -> None:
    result = html_to_json(
        '<article><p><strong>One </strong><a href="/two">two </a>' "<code>three </code><em>four</em>.</p></article>"
    )
    block = next(iter_logical_blocks(result))
    assert block.text == "One two three four."
    assert block.block["content"][0]["content"] == ["One "]
    assert block.block["content"][1]["content"] == ["two "]


def test_breaks_are_consistent_and_keep_consecutive_positions() -> None:
    result = html_to_json(
        "<article><p>one<br>two<br><br>three</p><div>four<br>five</div>"
        "<ul><li>six<br>seven</li></ul><table><tr><td>eight<br>nine</td></tr></table></article>"
    )
    blocks = list(iter_logical_blocks(result))
    assert blocks[0].text == "one\ntwo\n\nthree"
    assert blocks[1].text == "four\nfive"
    assert [block.type for block in blocks] == ["text", "text", "list", "table"]
    assert sum(1 for block in _all_blocks(result["blocks"]) if block["type"] == "break") == 6
    assert not any(block["type"] == "unknown" and block.get("tag") == "br" for block in _all_blocks(result["blocks"]))


def test_inline_semantics_attributes_and_math_remain_preserved() -> None:
    result = html_to_json(
        '<article><p>A <span class="note" aria-label="note">B</span> '
        '<small title="small">C</small><sup data-ref="1">1</sup><sub>2</sub> '
        '<math aria-label="x squared"><msup><mi>x</mi><mn>2</mn></msup></math> D</p></article>'
    )
    paragraph = result["blocks"][0]
    assert logical_text(paragraph) == "A B C12"
    kinds = [item.get("type") for item in paragraph["content"] if isinstance(item, dict)]
    assert "unknown" in kinds  # attributed span wrapper
    assert "small" in kinds and "superscript" in kinds and "subscript" in kinds
    span = next(item for item in paragraph["content"] if isinstance(item, dict) and item.get("type") == "unknown")
    assert span["attributes"]["aria-label"] == "note"
    assert span["content"] == ["B"]
    math = next(block for block in result["blocks"] if block.get("tag") == "math")
    assert math["attributes"]["aria-label"] == "x squared"
    assert math["content"][0]["tag"] == "msup"


def test_logical_traversal_keeps_nested_structures_atomic_and_does_not_mutate() -> None:
    result = html_to_json(
        "<article><p>Intro.</p><table><tr><td><p>Cell.</p><pre> x\n  y\n</pre>"
        "<table><tr><td>Inner.</td></tr></table></td></tr></table>"
        "<ul><li><p>List prose.</p><ul><li>Nested.</li></ul></li></ul>"
        "<blockquote><p>Quoted.</p></blockquote><custom-wrap><p>Unknown child.</p></custom-wrap></article>"
    )
    before = json.dumps(result, ensure_ascii=False, sort_keys=True)
    blocks = list(iter_logical_blocks(result))
    assert [block.type for block in blocks] == ["text", "table", "list", "quote", "unknown"]
    assert [block.text for block in blocks] == ["Intro.", None, None, None, None]
    assert blocks[1].block["rows"][0]["cells"][0]["blocks"][1]["text"] == " x\n  y\n"
    assert blocks[2].block["items"][0]["blocks"][1]["items"][0]["blocks"][0]["content"] == ["Nested."]
    assert json.dumps(result, ensure_ascii=False, sort_keys=True) == before


def test_transparent_wrappers_whitespace_and_unicode_text() -> None:
    result = html_to_json(
        "<article><div>Привет <span>мир</span>. 中文 <em>内容</em> 🌍</div>"
        "<p>First line<br />Second<br><br>Fourth</p><p> \n </p></article>"
    )
    blocks = list(iter_logical_blocks(result))
    assert [block.text for block in blocks] == ["Привет мир. 中文 内容 🌍", "First line\nSecond\n\nFourth"]
    assert all(block.type == "text" for block in blocks)


def test_data_image_payload_omission_is_explicit_and_opt_in() -> None:
    html = '<article><p>Image</p><img src="data:image/png;base64,AAAA" alt="diagram">'
    full = html_to_json(html)
    compact = html_to_json(html, omit_embedded_image_data=True)
    image = next(block for block in full["blocks"] if block["type"] == "image")
    omitted = next(block for block in compact["blocks"] if block["type"] == "image")
    assert image["src"] == "data:image/png;base64,AAAA"
    assert omitted["src"] is None and omitted["src_omitted"] == "data_uri"
    assert omitted["alt"] == "diagram"
    assert json.dumps(compact, ensure_ascii=False)


def test_markdown_pipeline_does_not_invoke_structured_extraction_or_traversal(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args, **_kwargs):
        raise AssertionError("Markdown conversion must remain independent of structured JSON")

    monkeypatch.setattr("domdown.structured.extractor.extract_blocks", fail)
    monkeypatch.setattr("domdown.structured.traversal.iter_logical_blocks", fail)
    result = HtmlToMarkdownPipeline().run("<article><p>Markdown still works.</p></article>")
    assert "Markdown still works." in result.markdown


def test_preformatted_adapter_output_and_embedded_links_are_preserved() -> None:
    github_html = """
    <html><head><meta property="og:site_name" content="GitHub">
    <meta property="og:url" content="https://github.com/acme/project/blob/main/example.py">
    <meta name="route-controller" content="blob"></head><body>
    <script data-target="react-app.embeddedData">{"payload":{"blob":{"rawLines":["def f():", "    return 1"]}}}</script>
    </body></html>
    """
    github_result = html_to_json(github_html)
    assert github_result["blocks"] == [
        {
            "type": "preformatted",
            "text": "def f():\n    return 1",
        }
    ]

    linked_pre = html_to_json("<article><pre><code>&lt;x&gt; <a href='/ref'>ref</a>\n  indented</code></pre></article>")
    pre = linked_pre["blocks"][0]
    assert pre["text"] == "<x> ref\n  indented"
    assert pre["links"] == [{"href": "/ref", "text": "ref"}]


def test_inline_code_preserves_single_and_consecutive_hard_breaks() -> None:
    result = html_to_json("<article><p>Run <code>first<br><br><span>second</span></code> now.</p></article>")
    paragraph = next(iter_logical_blocks(result))
    code = next(part for part in paragraph.block["content"] if isinstance(part, dict))
    assert code == {"type": "inline_code", "text": "first\n\nsecond"}
    assert paragraph.text == "Run first\n\nsecond now."


def test_code_kbd_and_samp_preserve_nested_breaks_and_edge_whitespace() -> None:
    result = html_to_json(
        "<article><p><code>  first<strong><br>second</strong>  </code> | "
        "<kbd>key<em><br>combo</em></kbd> | "
        "<samp>out<span><br>put</span></samp></p>"
        "<pre><code>  fixed\n    indent\n</code></pre></article>"
    )
    paragraph, pre = result["blocks"]
    inline_code = [item for item in paragraph["content"] if isinstance(item, dict)]

    assert [item["text"] for item in inline_code] == ["  first\nsecond ", "key\ncombo", "out\nput"]
    assert logical_text(paragraph) == "  first\nsecond  | key\ncombo | out\nput"
    assert pre["text"] == "  fixed\n    indent\n"


def test_empty_logical_text_units_do_not_hide_meaningful_inline_atoms() -> None:
    result = html_to_json(
        '<article><p><strong></strong><a href="/empty" title="target"></a></p>'
        '<p><img src="/diagram.png" alt="Diagram"></p>'
        "<p><br></p><p>   </p><p>Visible text.</p></article>"
    )
    blocks = list(iter_logical_blocks(result))

    assert [block.type for block in blocks] == ["link", "image", "break", "text"]
    assert [block.text for block in blocks] == [None, None, None, "Visible text."]
    # Empty text wrappers are omitted from the logical projection, while the
    # serialized representation continues to preserve links, images and breaks.
    assert "/empty" in json.dumps(result["blocks"])
    assert "/diagram.png" in json.dumps(result["blocks"])
    assert any(block.get("type") == "break" for block in _all_blocks(result["blocks"]))


def test_story_title_h1_survives_cleaning_without_synthesis() -> None:
    result = html_to_json(
        "<html><head><title>Metadata title</title></head><body><main><article>"
        '<h1 class="story-title">Source article title</h1>'
        "<p>First paragraph.</p></article></main></body></html>"
    )
    headings = [
        logical_text(block) for block in result["blocks"] if block.get("type") == "heading" and block.get("level") == 1
    ]
    assert headings == ["Source article title"]


def test_inline_code_hard_breaks_survive_table_extraction() -> None:
    result = html_to_json(
        "<article><table><tr><td><code>seagull-game-security<br>seagull-lab<br>"
        "seagull-license-security<br>seagull-memory<br>seagull-pentest<br>"
        "seagull-reverse</code></td></tr></table></article>",
        DomdownOptions(base_url="https://research.checkpoint.com/"),
    )
    expected = (
        "seagull-game-security\nseagull-lab\nseagull-license-security\n"
        "seagull-memory\nseagull-pentest\nseagull-reverse"
    )
    matches = [
        block["text"]
        for block in _all_blocks(result["blocks"])
        if block.get("type") == "inline_code" and "seagull-game-security" in block.get("text", "")
    ]
    assert matches == [expected]
    assert matches[0].count("\n") == 5


def test_structural_boilerplate_is_removed_but_editorial_mentions_remain() -> None:
    synthetic = html_to_json(
        "<html><head><link rel='canonical' href='https://research.checkpoint.com/report'></head>"
        "<body><main><article><p>Editorially discuss Advertisement and GO UP as words.</p>"
        "<div class='back-to-top'><a href='#single-post'>GO UP</a></div>"
        "<div class='button-wrap center'><a class='button' href='/latest-publications/'>"
        "BACK TO ALL POSTS</a></div></article></main></body></html>"
    )
    assert _flatten_text(synthetic["blocks"]) == "Editorially discuss Advertisement and GO UP as words."


def test_skip_navigation_is_removed_by_structure_not_its_label() -> None:
    result = html_to_json(
        "<main><div class='skip-links'><a href='#main-content'>Skip to main content</a></div>"
        "<article><p>The phrase Skip to main content appears in the article.</p></article></main>"
    )
    text = _flatten_text(result["blocks"])
    assert text == "The phrase Skip to main content appears in the article."


def test_explicit_criteria_are_applied_before_structured_extraction() -> None:
    html = "<article><div id='keep'><p>Keep this.</p></div><div id='drop'><p>Drop this.</p></div></article>"
    result = html_to_json(html, criteria=ExtractionCriteria(include=("article",), exclude=("#drop",)))
    assert "Keep this." in _flatten_text(result["blocks"])
    assert "Drop this." not in _flatten_text(result["blocks"])


def test_block_order_and_text_ownership_match_prepared_dom() -> None:
    html = "<article>before <div>inside</div> after<p>paragraph</p><section>tail</section></article>"
    pipeline = HtmlToMarkdownPipeline()
    context, next_stage = pipeline._prepare_context(html)
    result = html_to_json(html)
    assert getattr(pipeline.stages[next_stage], "name", None) == "markdown"
    expected = " ".join((context.document.get_text(" ", strip=True)).split())
    observed = " ".join(_flatten_text(result["blocks"]).split())
    assert observed == expected


def test_unknown_wrappers_preserve_nested_pre_blocks() -> None:
    result = html_to_json(
        "<article><details data-kind='example'><summary>Read more</summary><pre>x\n  y</pre></details></article>"
    )
    unknown = result["blocks"][0]
    assert unknown["type"] == "unknown"
    assert unknown["attributes"]["data-kind"] == "example"
    assert [block["type"] for block in _all_blocks(unknown)].count("preformatted") == 1


def test_transparent_attributed_span_projects_only_flow_blocks_in_order() -> None:
    result = html_to_json(
        '<article><span class="cms" data-section="story">'
        "<p>First paragraph.</p><span class='nested'><p>Nested paragraph.</p>"
        "<p>Second nested paragraph.</p></span>"
        "<table><tr><td>Atomic cell.</td></tr></table>"
        "<ul><li>Atomic item.</li></ul><pre>  fixed\n</pre>"
        "<math aria-label='x squared'><msup><mi>x</mi><mn>2</mn></msup></math>"
        "<custom-wrap><p>Do not expose this descendant.</p></custom-wrap>"
        "</span></article>"
    )
    before = json.dumps(result, ensure_ascii=False, sort_keys=True)
    blocks = list(iter_logical_blocks(result))

    assert [block.type for block in blocks] == [
        "text",
        "text",
        "text",
        "table",
        "list",
        "preformatted",
        "unknown",
        "unknown",
    ]
    assert [block.text for block in blocks] == [
        "First paragraph.",
        "Nested paragraph.",
        "Second nested paragraph.",
        None,
        None,
        "  fixed\n",
        None,
        None,
    ]
    assert [block.index for block in blocks] == list(range(len(blocks)))
    assert blocks[0].wrappers[0]["attributes"] == {"class": ["cms"], "data-section": "story"}
    assert [wrapper.get("attributes", {}).get("class") for wrapper in blocks[1].wrappers] == [["cms"], ["nested"]]
    assert [wrapper.get("attributes", {}).get("class") for wrapper in blocks[2].wrappers] == [["cms"], ["nested"]]
    assert blocks[-2].block["tag"] == "math"
    assert blocks[-1].block["tag"] == "custom-wrap"
    assert "Do not expose this descendant." in json.dumps(blocks[-1].block)
    assert json.dumps(result, ensure_ascii=False, sort_keys=True) == before


def test_single_text_block_in_attributed_span_stays_atomic() -> None:
    document = {
        "blocks": [
            {
                "type": "unknown",
                "tag": "span",
                "attributes": {"class": ["byline"]},
                "content": [{"type": "text", "content": ["Author name"]}],
            }
        ]
    }
    blocks = list(iter_logical_blocks(document))
    assert len(blocks) == 1
    assert blocks[0].type == "unknown"
    assert blocks[0].block["tag"] == "span"
    assert blocks[0].text is None


def test_transparent_cms_wrappers_expose_nested_paragraphs_once() -> None:
    paragraphs = [f"Editorial paragraph {index:02}." for index in range(1, 56)]
    body = "".join(f"<p>{text}</p>" for text in paragraphs)
    result = html_to_json(f'<article><span class="wysiwyg-parsed-content">{body}</span></article>')
    wrapper = next(block for block in result["blocks"] if block.get("type") == "unknown" and block.get("tag") == "span")
    expected_blocks = [child for child in wrapper["content"] if isinstance(child, dict) and child.get("type") == "text"]
    logical = list(iter_logical_blocks(result))
    narrative = [block for block in logical if block.is_narrative]

    assert len(expected_blocks) == len(paragraphs)
    assert len(narrative) == len(paragraphs)
    assert [block.block for block in narrative] == expected_blocks
    assert [block.text for block in narrative] == paragraphs
    assert all(block.wrappers[0] is wrapper for block in narrative)
    assert not any(block.type == "unknown" and block.block is wrapper for block in logical)
    assert len({id(block.block) for block in narrative}) == len(paragraphs)


def test_empty_and_malformed_html_returns_serializable_document() -> None:
    empty = html_to_json("")
    malformed = html_to_json("<main><p>Unclosed <a href='/x'>link")
    assert empty["blocks"] == []
    assert "link" in json.dumps(malformed)
    json.dumps(empty)


def test_markdown_pipeline_remains_available_after_shared_prepare_refactor() -> None:
    result = HtmlToMarkdownPipeline(DomdownOptions(emit_frontmatter=False)).run(_sample_html())
    assert "```python" in (result.document or "")
    assert "https://example.test/guide" in (result.document or "")
