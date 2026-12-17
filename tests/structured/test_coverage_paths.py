"""Focused edge-path coverage for the structured and semantic APIs."""

from __future__ import annotations

import pytest

from domdown.structured import html_to_json, iter_links, iter_text_units, structured_to_semantic_json
from domdown.structured.addressing import address_semantic_document
from domdown.structured.extractor import extract_blocks
from domdown.structured.serializer import _json_value
from domdown.structured.tokenization import add_token_counts
from domdown.structured.traversal import iter_logical_blocks, logical_text


def test_semantic_input_validation_and_identity_errors():
    for bad in (None, [], {"blocks": None}):
        with pytest.raises(TypeError):
            structured_to_semantic_json(bad)
    with pytest.raises(TypeError):
        structured_to_semantic_json({"blocks": []}, segment_sentences=1)
    with pytest.raises(ValueError, match="tokenizer_name requires"):
        structured_to_semantic_json({"blocks": []}, tokenizer_name="words")
    with pytest.raises(ValueError, match="non-empty string"):
        structured_to_semantic_json({"blocks": []}, document_id=" ")
    with pytest.raises(ValueError, match="detailed=True"):
        structured_to_semantic_json({"blocks": []}, detailed=True, document_id="doc")
    with pytest.raises(ValueError, match="only for compact"):
        structured_to_semantic_json({"blocks": []}, detailed=True, tokenizer=lambda s: s)


def test_addressing_handles_invalid_metadata_blocks_and_identity_fallbacks():
    invalid = {"metadata": [], "blocks": "not-a-list"}
    assert address_semantic_document(invalid) is invalid
    caller = {"metadata": [], "blocks": [None, {"type": "heading", "level": 2, "text": "Title"}]}
    address_semantic_document(caller, document_id="caller-id")
    assert caller["document_id"] == "caller-id"
    assert caller["blocks"][1]["id"] == "b2"
    fallback = {"metadata": {"title": "No locator"}, "blocks": []}
    address_semantic_document(fallback)
    assert fallback["identity_strategy"] == "content_hash_fallback"
    source_url = {"metadata": {"source": "https://example.test/a?x=1"}, "blocks": []}
    address_semantic_document(source_url)
    assert source_url["identity_strategy"] == "source_url"


def test_addressing_nested_lists_quotes_unknowns_tables_and_sentence_text():
    doc = {
        "metadata": {"canonical_url": "https://example.test"},
        "blocks": [
            {
                "type": "list",
                "items": [
                    "plain",
                    7,
                    None,
                    {
                        "blocks": [
                            {"type": "paragraph", "text": "nested", "sentences": ["One.", 4]},
                        ]
                    },
                ],
            },
            {
                "type": "table",
                "variant": "complex",
                "rows": [
                    {"cells": [None, {"blocks": [{"type": "paragraph", "text": "cell"}]}]},
                ],
                "caption_sentences": ["Caption."],
            },
            {"type": "quote", "blocks": [{"type": "heading", "text": "Quoted heading"}]},
            {"type": "unknown", "content": [{"type": "paragraph", "text": "unknown child"}]},
            {"type": "image", "alt_sentences": [{"text": "Description."}], "title_sentences": ["Title."]},
        ],
    }
    result = address_semantic_document(doc)
    assert result["blocks"][0]["items"][1]["text"] == "7"
    assert result["blocks"][0]["items"][3]["blocks"][0]["id"] == "b1.i4.b1"
    assert result["blocks"][1]["rows"][0]["cells"][1]["id"] == "b2.r1.c2"
    assert result["blocks"][2]["blocks"][0]["parent_block_id"] == "b3"
    assert result["blocks"][3]["content"][0]["parent_block_id"] == "b4"
    assert result["blocks"][4]["alt_sentences"][0]["id"] == "b5.alt.s1"
    assert result["blocks"][4]["title_sentences"][0]["id"] == "b5.title.s1"


def test_extractor_preserves_special_inline_block_and_table_variants():
    blocks = extract_blocks(
        __import__("bs4")
        .BeautifulSoup(
            """<article><p><span class='kept'>Text</span><ins>new</ins><small>small</small>
        <sub>x</sub><sup>2</sup><s>old</s><wbr><br></p><p><kbd>key<br>next</kbd></p>
        <ol start='bad'>loose<li><p>one</p><pre>x</pre></li></ol>
        <table><caption>Caption</caption><tbody><tr><td>A</td></tr></tbody></table>
        <picture><source srcset='a 1x'><img alt='pic'></picture><hr class='rule'></article>""",
            "html.parser",
        )
        .article
    )
    assert any(block["type"] == "unknown" and block["tag"] == "span" for block in blocks[0]["content"])

    def contains_type(value, expected):
        if isinstance(value, dict):
            return value.get("type") == expected or any(contains_type(child, expected) for child in value.values())
        if isinstance(value, list):
            return any(contains_type(child, expected) for child in value)
        return False

    assert contains_type(blocks[0], "break")
    assert blocks[1]["content"][0]["type"] == "inline_code"
    assert blocks[2]["start"] == "bad" and blocks[2]["content"]
    assert blocks[3]["caption"]
    assert blocks[4]["sources"] == [{"srcset": "a 1x"}]
    assert blocks[5]["tag"] == "hr"


def test_preparation_json_rejects_bad_embedded_image_option():
    with pytest.raises(TypeError, match="must be a bool"):
        html_to_json("<p>text</p>", omit_embedded_image_data="yes")


def test_semantic_projection_covers_atomic_types_tables_audio_links_and_wrappers():
    source = {
        "metadata": {"title": "T"},
        "blocks": [
            {
                "type": "list",
                "ordered": True,
                "start": 3,
                "items": [
                    {"blocks": [{"type": "text", "content": ["item"]}, {"type": "image", "src": "i", "alt": "alt"}]},
                ],
            },
            {"type": "table", "rows": []},
            {
                "type": "table",
                "rows": [
                    {
                        "cells": [
                            {"header": True, "blocks": [{"type": "text", "content": ["H"]}]},
                            {"blocks": []},
                        ]
                    }
                ],
                "caption": ["Table caption"],
            },
            {
                "type": "table",
                "rows": [
                    {
                        "cells": [
                            {
                                "colspan": 2,
                                "blocks": [
                                    {"type": "preformatted", "text": "raw\n"},
                                ],
                            }
                        ]
                    }
                ],
            },
            {"type": "quote", "blocks": [{"type": "text", "content": ["Quoted"]}]},
            {"type": "quote", "blocks": [{"type": "image", "alt": "img"}]},
            {"type": "unknown", "tag": "hr"},
            {"type": "unknown", "tag": "nav", "attributes": {"aria-label": "Table of Contents"}, "content": []},
            {
                "type": "unknown",
                "tag": "nav",
                "attributes": {"aria-label": "Table of Contents"},
                "content": [
                    {"type": "list", "items": [{"blocks": [{"type": "link", "href": "#intro", "content": ["Intro"]}]}]},
                ],
            },
            {"type": "unknown", "tag": "a", "attributes": {"href": "https://example.test"}, "content": ["anchor"]},
            {"type": "unknown", "tag": "audio", "attributes": {"src": "audio.mp3", "controls": True}},
            {
                "type": "unknown",
                "tag": "audio",
                "attributes": {},
                "content": [{"type": "text", "content": ["transcript"]}],
            },
            {
                "type": "unknown",
                "tag": "span",
                "attributes": {"id": "wrapper"},
                "content": [{"type": "text", "content": ["transparent"]}],
            },
            {"type": "unknown", "tag": "custom-x", "attributes": {"role": "note", "id": "x"}, "content": ["fallback"]},
            {"type": "image", "src": "image.png", "link_href": "https://example.test/image"},
            {"type": "break", "kind": "word"},
            {"type": "link", "href": "https://example.test/download", "content": ["download"]},
        ],
    }
    out = structured_to_semantic_json(source, segment_sentences=False)
    kinds = [block["type"] for block in out["blocks"]]
    assert "divider" in kinds and "toc" in kinds and "audio" in kinds
    assert next(block for block in out["blocks"] if block["type"] == "audio")["sources"]
    assert next(block for block in out["blocks"] if block.get("tag") == "custom-x")["attributes"] == {
        "role": "note",
        "id": "x",
    }
    assert (
        next(block for block in out["blocks"] if block.get("src") == "image.png")["link"]
        == "https://example.test/image"
    )


def test_inline_semantic_normalization_renders_styles_math_and_zero_width_links():
    source = {
        "blocks": [
            {
                "type": "text",
                "content": [
                    "bold ",
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"style": "font-weight: 700"},
                        "content": ["text"],
                    },
                    " italic ",
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"style": "font-style: italic"},
                        "content": ["text"],
                    },
                    " code ",
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"style": "font-family: monospace"},
                        "content": ["token"],
                    },
                    " deleted ",
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"style": "text-decoration: line-through"},
                        "content": ["old"],
                    },
                    " math ",
                    {"type": "unknown", "tag": "math", "content": [{"type": "unknown", "tag": "mi", "content": ["x"]}]},
                    {"type": "unknown", "tag": "a", "attributes": {"href": "https://example.test"}, "content": []},
                ],
            }
        ]
    }
    result = structured_to_semantic_json(source, segment_sentences=False, text_format="markdown")
    text = result["blocks"][0]["text"]
    assert "**text**" in text and "*text*" in text and "`token`" in text and "~~old~~" in text
    assert "math" in text and "https://example.test" in text


def test_metadata_migration_and_semantic_filtering_paths():
    source = {
        "metadata": {},
        "blocks": [
            {
                "type": "text",
                "content": [
                    {"type": "unknown", "tag": "span", "attributes": {"class": "byline"}, "content": ["Ada Lovelace"]},
                    {
                        "type": "unknown",
                        "tag": "time",
                        "attributes": {"datetime": "2026-01-02"},
                        "content": ["Jan 2, 2026"],
                    },
                    "10 min read",
                ],
            },
            {"type": "text", "content": ["Advertisement"], "content_hint": "editorial"},
            {
                "type": "unknown",
                "tag": "span",
                "attributes": {"class": "duration"},
                "content": [{"type": "unknown", "tag": "i", "attributes": {"class": "clock"}}],
            },
        ],
    }
    result = structured_to_semantic_json(source, segment_sentences=False)
    assert result["metadata"].get("author")
    assert result["metadata"].get("published")
    assert all("text" not in block or block["text"] != "10 min read" for block in result["blocks"])


def test_semantic_metadata_fallback_credit_and_preformatted_links(monkeypatch):
    import domdown.structured.semantic as semantic

    monkeypatch.setattr(semantic, "ensure_sentencex_available", lambda: None)
    monkeypatch.setattr(
        semantic, "normalize_language", lambda _value: (_ for _ in ()).throw(ValueError("unsupported language"))
    )
    source = {
        "metadata": "invalid metadata",
        "blocks": [
            {"type": "image", "src": "figure.png", "alt": "Diagram"},
            {
                "type": "text",
                "content": [
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"class": "CaptionedContent-CreditTo"},
                        "content": ["Photo credit"],
                    }
                ],
            },
            {
                "type": "preformatted",
                "text": "curl https://example.test",
                "links": [{"href": "https://example.test", "text": "site"}],
            },
            {"type": "text", "content": ["ordinary text"]},
        ],
    }
    output = semantic.structured_to_semantic_json(source)
    assert output["metadata"] == {}
    assert output["blocks"][0]["credit"] == "Photo credit"
    assert output["blocks"][1]["type"] == "preformatted"
    assert output["blocks"][1]["links"][0]["href"] == "https://example.test"
    assert "unsupported language" in output["limitations"]


def test_segmentation_empty_ranges_and_all_additional_text_paths(monkeypatch):
    import domdown.structured.semantic as semantic

    monkeypatch.setattr(semantic, "ensure_sentencex_available", lambda: None)
    monkeypatch.setattr(semantic, "normalize_language", lambda value: (value or "en", "metadata"))
    monkeypatch.setattr(semantic, "sentence_ranges", lambda text, *_args, **_kwargs: [])
    empty = semantic.structured_to_semantic_json(
        {"metadata": {"language": "en"}, "blocks": [{"type": "text", "content": ["Keep the complete text."]}]}
    )
    assert empty["blocks"][0]["text"] == "Keep the complete text."

    def split(text, *_args, **_kwargs):
        midpoint = len(text) // 2
        return [{"start": 0, "end": midpoint}, {"start": midpoint, "end": len(text)}]

    monkeypatch.setattr(semantic, "sentence_ranges", split)
    result = semantic.structured_to_semantic_json(
        {
            "metadata": {"language": "en"},
            "blocks": [
                {
                    "type": "list",
                    "items": [
                        {"blocks": [{"type": "text", "content": ["First. Second."]}]},
                        {"blocks": [{"type": "text", "content": ["Nested. More."]}]},
                    ],
                },
                {"type": "quote", "text": "Quoted. More."},
                {"type": "image", "alt": "Diagram. Details.", "title": "Title. Details."},
                {"type": "table", "rows": [], "caption": ["Caption. Details."]},
                {"type": "unknown", "tag": "div", "content": [{"type": "text", "content": ["Wrapped. More."]}]},
            ],
        }
    )
    assert result["blocks"][0]["items"][0]["sentences"]
    assert result["blocks"][2]["alt_sentences"]
    assert result["blocks"][2]["title_sentences"]
    additional = [
        {"type": "caption", "text": "Caption. Details.", "_logical_text": "Caption. Details."},
        {"type": "table", "caption": "Caption. Details.", "_logical_text": "Caption. Details."},
    ]
    semantic._segment_additional_text(additional, "en", [])
    assert additional[0]["sentences"] and additional[1]["caption_sentences"]


def test_semantic_styles_unknown_attributes_and_markdown_fallbacks():
    import domdown.structured.semantic as semantic

    warnings = []
    normalized = semantic._compact_inline_annotations(
        {
            "type": "text",
            "content": [
                {"type": "small", "content": ["tiny"]},
                {"type": "unknown", "tag": "math", "content": ["x"]},
                {
                    "type": "unknown",
                    "tag": "a",
                    "attributes": {"href": "/x", "target": "_blank", "class": "drop"},
                    "content": ["label"],
                },
                {
                    "type": "unknown",
                    "tag": "span",
                    "attributes": {"style": "color:red", "aria-label": "meaning"},
                    "content": ["span"],
                },
                {
                    "type": "unknown",
                    "tag": "span",
                    "attributes": {"id": "base-ui-:abc", "role": "button"},
                    "content": ["button"],
                },
            ],
        },
        "tinyxlabelspanbutton",
        warnings,
        0,
    )
    assert any(item["type"] == "math" for item in normalized)
    assert any(item["type"] == "link" and item["href"] == "/x" for item in normalized)
    assert not any(item.get("attributes", {}).get("id", "").startswith("base-ui") for item in normalized)
    assert semantic._compact_inline_attributes("span", {"aria-label": "x", "role": "presentation"}) == {
        "aria-label": "x"
    }
    rendered = semantic._render_range(
        "ins small sub sup",
        [
            {"type": "inserted", "start": 0, "end": 3},
            {"type": "small", "start": 4, "end": 9},
            {"type": "subscript", "start": 10, "end": 13},
            {"type": "superscript", "start": 14, "end": 17},
        ],
        0,
        17,
        warnings,
    )
    assert "<ins>ins</ins>" in rendered and "<small>small</small>" in rendered
    assert "<sub>sub</sub>" in rendered and "<sup>sup</sup>" in rendered


def test_semantic_atomic_helpers_cover_toc_audio_and_unsupported_fallbacks():
    import domdown.structured.semantic as semantic

    warnings = []
    assert (
        semantic._compact_table(
            {
                "rows": [
                    {
                        "cells": [
                            {"header": True, "blocks": [{"type": "text", "content": ["A"]}]},
                            {"blocks": [{"type": "text", "content": ["B"]}]},
                        ]
                    }
                ]
            },
            warnings,
        )
        is None
    )
    assert (
        semantic._compact_table(
            {
                "rows": [
                    {"cells": [{"blocks": [{"type": "text", "content": ["A"]}]}]},
                    {"cells": [{"header": True, "blocks": [{"type": "text", "content": ["H"]}]}]},
                ]
            },
            warnings,
        )
        is None
    )
    audio = semantic._compact_audio(
        {"attributes": {}, "content": [{"tag": "source", "attributes": {"src": "a.mp3", "type": "audio/mpeg"}}]},
        warnings,
    )
    assert audio == {"type": "audio", "sources": [{"src": "a.mp3", "type": "audio/mpeg"}]}
    assert semantic._compact_audio({"attributes": {}, "content": []}, warnings) is None
    assert (
        semantic._compact_link(
            {"attributes": {"href": "/download", "aria-label": "download"}, "content": []}, warnings
        )["aria_label"]
        == "download"
    )
    assert (
        semantic._compact_link({"href": "/label", "attributes": {}, "content": ["label"]}, warnings)["text"] == "label"
    )
    entries = semantic._toc_entries(
        {"type": "list", "items": [{"blocks": [{"type": "link", "href": "#x", "content": ["X"]}]}]}, warnings
    )
    assert entries == [{"text": "X", "url": "#x"}]
    assert (
        semantic._compact_math({"content": [{"type": "unknown", "tag": "semantics", "content": []}]})["type"] == "math"
    )
    assert semantic._compact_unknown({"tag": "custom", "attributes": {}, "content": []}, warnings) is None


def test_byline_and_interface_exclusion_require_structural_evidence():
    import domdown.structured.semantic as semantic

    byline = {
        "type": "text",
        "content": [
            {"type": "unknown", "tag": "span", "attributes": {"class": "author"}, "content": ["Ada Lovelace"]},
            {"type": "unknown", "tag": "time", "attributes": {"datetime": "2026-02-01"}, "content": ["Feb 1"]},
            {"type": "unknown", "tag": "span", "content": ["5 min read"]},
        ],
    }
    metadata = {}
    semantic._migrate_block_metadata(byline, metadata)
    assert metadata == {"published": "2026-02-01", "reading_time_minutes": 5, "author": ["Ada Lovelace"]}
    ad = {
        "type": "text",
        "content": [
            {
                "type": "unknown",
                "tag": "span",
                "attributes": {"class": "screen-reader-text"},
                "content": ["Advertisement"],
            }
        ],
    }
    assert semantic._semantic_exclusion_reason(ad, []) == "advertising_accessibility_label"
    editorial = {"type": "text", "content": ["Advertisement"]}
    assert semantic._semantic_exclusion_reason(editorial, []) is None


def test_embedded_empty_link_image_and_hard_break_preservation():
    import domdown.structured.semantic as semantic

    warnings = []
    empty = semantic._compact_embedded(
        {
            "type": "text",
            "content": [
                {"type": "link", "href": "/empty", "content": []},
                {"type": "break"},
            ],
        },
        warnings,
    )
    assert empty["type"] == "paragraph"
    assert any(item["type"] == "hard_break" for item in empty["_inline_annotations"])
    rendered = semantic._render_range(
        "",
        [
            {"type": "link", "start": 0, "end": 0, "href": "/empty"},
            {"type": "image", "start": 0, "end": 0, "src": "i.png", "alt": "", "link_href": "/image"},
        ],
        0,
        0,
        warnings,
    )
    assert "[](/empty)" in rendered and "![" in rendered and "/image" in rendered
    assert semantic._compact_embedded({"type": "break", "kind": "word"}, warnings) is None
    assert list(semantic._walk_embedded({"type": "strong", "content": [{"type": "image", "src": "i"}]})) == [
        {"type": "image", "src": "i"}
    ]


def test_segment_additional_text_catches_segmenter_failures(monkeypatch):
    import domdown.structured.semantic as semantic

    def fail(*_args, **_kwargs):
        raise RuntimeError("segmenter failed")

    monkeypatch.setattr(semantic, "sentence_ranges", fail)
    blocks = [{"type": "paragraph", "text": "First. Second."}]
    warnings = []
    semantic._segment_additional_text(blocks, "en", warnings)
    assert "sentences" not in blocks[0]
    assert "segmentation unavailable" in warnings[0]


def test_sentencex_adapter_validates_offsets_protects_tokens_and_splits_quotes(monkeypatch):
    import sys
    from types import SimpleNamespace

    from domdown.structured.sentencex_adapter import (
        SentenceSegmentationError,
        _protect_structured_punctuation,
        _split_multi_sentence_quotations,
        normalize_language,
        sentence_ranges,
    )

    assert normalize_language("  es_ES ") == ("es", "metadata")
    assert normalize_language("") == ("en", "fallback")
    with pytest.raises(ValueError):
        normalize_language("english_US")

    text = "Visit https://example.com/a.b then run `v1.2`."
    masked = _protect_structured_punctuation(text, [(6, 28)], [(38, 43)])
    assert masked[6:28].count("\ue000") >= 1
    assert "https://example.com/a.b" in text

    calls = []

    def boundaries(language, value):
        calls.append(value)
        if value == "One. Two.":
            return [
                {"start_index": 0, "end_index": 5, "text": "One. "},
                {"start_index": 5, "end_index": 9, "text": "Two."},
            ]
        return [{"start_index": 0, "end_index": len(value), "text": value}]

    fake = SimpleNamespace(get_sentence_boundaries=boundaries)
    monkeypatch.setitem(sys.modules, "sentencex", fake)
    split_text = '"One. Two." she said.'
    outer = [{"start_index": 0, "end_index": len(split_text), "text": split_text}]
    result = _split_multi_sentence_quotations(split_text, "en", outer, [], fake)
    assert len(result) == 2
    assert calls[0] == "One. Two."

    ranges = sentence_ranges("One. Two.", "en")
    assert ranges == [{"start": 0, "end": 4}, {"start": 5, "end": 9}]
    fake.get_sentence_boundaries = lambda *_args: ["malformed"]
    with pytest.raises(SentenceSegmentationError, match="unexpected shape"):
        sentence_ranges("x", "en")
    fake.get_sentence_boundaries = lambda *_args: [{"start_index": 1, "end_index": 2, "text": "z"}]
    with pytest.raises(SentenceSegmentationError, match="did not align"):
        sentence_ranges("x", "en")


def test_code_math_toc_and_editorial_interface_evidence_paths():
    import domdown.structured.semantic as semantic

    assert semantic._classify_preformatted_code({"language_hint": "rust", "text": "output"}) == "rust"
    assert semantic._classify_preformatted_code({"text": "#!/usr/bin/env -S python3 -u\nprint(1)"}) == "python"
    assert semantic._classify_preformatted_code({"text": "#!/usr/bin/custom-runtime\nbody"}) == ""
    assert semantic._classify_preformatted_code({"text": "# parser.py\nimport os\ndef main():\n pass"}) == "python"
    assert semantic._classify_preformatted_code({"text": "# notes.txt\nplain output"}) is None

    math = semantic._math_data(
        {
            "tag": "math",
            "attributes": {"display": "block", "aria-label": "equation", "style": "ignored"},
            "content": [
                {
                    "tag": "semantics",
                    "content": [
                        {"tag": "annotation", "attributes": {"encoding": "application/x-tex"}, "content": ["x^2"]}
                    ],
                },
            ],
        }
    )
    assert math == {"format": "latex", "text": "x^2", "attributes": {"aria-label": "equation"}, "display": "block"}
    mathml = semantic._math_data(
        {
            "tag": "math",
            "attributes": {"display": "inline"},
            "content": [{"tag": "mi", "attributes": {"mathvariant": "bold", "class": "drop"}, "content": ["x&y"]}],
        }
    )
    assert mathml["format"] == "mathml" and "mathvariant" in mathml["text"] and mathml["display"] == "inline"

    toc = {
        "type": "unknown",
        "tag": "nav",
        "attributes": {"aria-label": "Table of Contents"},
        "content": [
            {"type": "list", "items": [{"blocks": [{"type": "link", "href": "#intro", "content": ["Intro"]}]}]},
        ],
    }
    compact = semantic._compact_atomic(toc, [])
    assert compact == {"type": "toc", "items": [{"text": "Intro", "url": "#intro"}]}
    assert (
        semantic._compact_atomic(
            {"type": "unknown", "tag": "nav", "attributes": {"aria-label": "Table of Contents"}, "content": []}, []
        )
        is None
    )

    label = {
        "type": "text",
        "content": [
            {
                "type": "unknown",
                "tag": "span",
                "attributes": {"class": "ab-title__pre"},
                "content": ["Related Products"],
            }
        ],
    }
    card = {"type": "unknown", "tag": "a", "attributes": {"class": "l-linkcard", "href": "/product"}, "content": []}
    assert semantic._semantic_exclusion_reason(label, [card]) == "related_products_label"
    assert semantic._semantic_exclusion_reason(card, [], [label]) == "related_product_card"
    duration = {
        "type": "unknown",
        "tag": "span",
        "attributes": {"class": "duration"},
        "content": [{"type": "image", "alt": "clock icon"}],
    }
    assert semantic._semantic_exclusion_reason(duration, []) == "reading_time_indicator"
    assert (
        semantic._semantic_exclusion_reason(
            {
                "type": "table",
                "rows": [
                    {
                        "cells": [
                            {"blocks": [{"type": "text", "content": [{"type": "strong", "content": ["Topics"]}]}]},
                            {"blocks": []},
                        ]
                    }
                ],
            },
            [],
        )
        == "single_label_layout_table"
    )


def test_embedded_link_and_wrapper_fallbacks_preserve_meaningful_content():
    import domdown.structured.semantic as semantic

    warnings = []
    linked_image = semantic._compact_link(
        {"href": "/target", "content": [{"type": "image", "src": "/image", "alt": "Diagram"}]}, warnings
    )
    assert linked_image == {"type": "image", "src": "/image", "alt": "Diagram", "link": "/target"}
    retained_anchor = semantic._compact_link({"attributes": {"aria-label": "Accessible link"}, "content": []}, warnings)
    assert retained_anchor["type"] == "unknown" and retained_anchor["attributes"]["aria-label"] == "Accessible link"
    nested_link = semantic._compact_link(
        {
            "href": "/complex",
            "attributes": {},
            "content": [
                {"type": "list", "items": [{"blocks": [{"type": "text", "content": ["Nested"]}]}]},
            ],
        },
        warnings,
    )
    assert nested_link["blocks"][0]["type"] == "list"
    assert semantic._is_transparent_wrapper({"tag": "span", "attributes": {"class": "layout"}})
    assert not semantic._is_transparent_wrapper({"tag": "span", "attributes": {"id": "meaningful-anchor"}})
    assert semantic._compact_embedded_sequence([None, " ", {"type": "break", "kind": "word"}], warnings) == []


def test_inline_semantic_text_fallbacks_and_zero_width_atom_paths(monkeypatch):
    import domdown.structured.semantic as semantic

    warnings = []
    for kind, content in [
        ("inline_code", {"text": "code"}),
        ("strong", {"content": ["bold"]}),
        ("emphasis", {"content": ["italic"]}),
        ("deleted", {"content": ["removed"]}),
        ("inserted", {"content": ["added"]}),
        ("small", {"content": ["small"]}),
        ("subscript", {"content": ["2"]}),
        ("superscript", {"content": ["3"]}),
        ("break", {"kind": "hard"}),
        ("break", {"kind": "word"}),
    ]:
        value = semantic._compact_embedded({"type": kind, **content}, warnings)
        assert value is None or value

    empty_image = semantic._compact_embedded(
        {"type": "text", "content": [{"type": "image", "src": "/asset.svg", "alt": ""}]},
        warnings,
    )
    assert isinstance(empty_image, list)
    assert any(item["type"] == "image" and item["src"] == "/asset.svg" for item in empty_image)
    assert semantic._compact_inline_attributes("span", object()) == {}
    assert semantic._semantic_attributes(object()) == {}
    assert semantic._style_semantic_type("font-weight: normal; color: red") is None
    assert semantic._render_math_inline({"format": "mathml", "text": "<math/>"}) == "<math/>"


def test_link_iterator_exposes_all_link_shapes_and_token_counts():
    doc = {
        "blocks": [
            {
                "type": "paragraph",
                "id": "b1",
                "links": [
                    {"id": "b1.l1", "href": "/inline", "text": "inline", "sentence_id": "b1.s1"},
                    {"href": "", "text": "ignored"},
                    None,
                ],
            },
            {"type": "link", "id": "b2", "url": "/standalone", "text": "Report", "section_id": "s1"},
            {"type": "unknown", "id": "b3", "tag": "a", "attributes": {"href": "/unknown"}, "content": ["Anchor"]},
            {"type": "image", "id": "b4", "alt": "Photo", "link": "/image"},
            {
                "type": "unknown",
                "id": "b5",
                "tag": "div",
                "content": [
                    {
                        "type": "paragraph",
                        "id": "b5.p",
                        "links": [{"href": "/nested", "text": "nested", "sentence_ids": ["b5.p.s1"]}],
                    }
                ],
            },
        ],
        "token_counts": {"b1.l1": 1, "b2": 1, "b3.l1": 1, "b4.link": 1, "b5.p.l1": 1},
    }
    links = list(iter_links(doc))
    assert [link["href"] for link in links] == ["/inline", "/standalone", "/unknown", "/image", "/nested"]
    assert all(link["tokens"] == 1 for link in links)
    unknown_link = next(link for link in links if link["href"] == "/nested")
    assert "sentence_ids" not in unknown_link


def test_text_unit_filtering_respects_source_types_containers_and_quotes():
    document = {
        "blocks": [
            {
                "type": "paragraph",
                "id": "p",
                "text": "Narrative.",
                "sentences": [{"id": "p.s1", "position": 1, "text": "Narrative."}],
            },
            {"type": "link", "id": "link", "blocks": [{"type": "image", "id": "linked-image", "alt": "Description"}]},
            {"type": "quote", "id": "quote", "sentences": [{"id": "quote.s1", "position": 1, "text": "Quote."}]},
            {
                "type": "table",
                "id": "table",
                "caption": "Caption",
                "caption_sentences": [{"id": "table.caption.s1", "position": 1, "text": "Caption."}],
                "headers": ["Header"],
                "rows": [["cell"]],
            },
        ],
    }
    sentences = list(iter_text_units(document, granularity="sentence", include={"paragraph", "quote"}))
    assert {unit["id"] for unit in sentences} == {"p.s1", "quote.s1"}
    assert list(iter_text_units(document, block_include={"table"}, include={"table_header", "table_cell"}))
    assert not list(iter_text_units(document, block_exclude={"table"}, section_id="missing"))
    assert list(iter_text_units(document, exclude={"link"}))


def test_text_consumption_covers_unknown_audio_quote_and_malformed_cells():
    doc = {
        "blocks": [
            {"type": "unknown", "id": "b1", "tag": "a", "attributes": {"href": "/x"}, "content": ["Anchor"]},
            {"type": "image", "id": "b2", "alt": "Alt", "link": "/img"},
            {
                "type": "audio",
                "id": "b3",
                "aria_label": "Listen",
                "title": "Listen",
                "description": "Audio description",
                "transcript": "Transcript",
            },
            {"type": "quote", "id": "b4", "sentences": [{"id": "b4.s1", "position": 1, "text": "One."}, "invalid"]},
            {"type": "quote", "id": "b5", "blocks": [{"type": "paragraph", "text": "nested"}]},
            {
                "type": "table",
                "id": "b6",
                "variant": "complex",
                "rows": [None, {"cells": [None, {"blocks": [{"type": "paragraph", "text": "cell"}]}]}],
            },
            {
                "type": "unknown",
                "id": "b7",
                "tag": "div",
                "content": [],
                "attributes": {"aria-label": "Accessible name"},
            },
        ]
    }
    units = list(iter_text_units(doc, granularity="sentence"))
    assert {unit["type"] for unit in units} >= {
        "image_alt",
        "audio_description",
        "audio_transcript",
        "sentence",
        "table_cell",
        "unknown",
    }
    links = list(iter_links(doc))
    assert [link["href"] for link in links] == ["/x", "/img"]


def test_tokenizer_callable_errors_and_complex_table_counts():
    doc = {
        "blocks": [
            {
                "type": "table",
                "id": "b1",
                "rows": [
                    {
                        "cells": [
                            {"blocks": [{"type": "paragraph", "text": "A"}, {"type": "code", "text": "B"}]},
                        ]
                    }
                ],
            }
        ]
    }
    add_token_counts(doc, lambda text: iter(text.split()), tokenizer_name="iter-words-v1")
    assert doc["token_counts"]["b1"] >= 1
    for callback, error in [
        (lambda _text: True, TypeError),
        (lambda _text: "not tokens", TypeError),
        (lambda _text: 1.5, TypeError),
        (lambda _text: -1, ValueError),
    ]:
        with pytest.raises(error):
            add_token_counts(
                {"blocks": [{"type": "paragraph", "id": "b1", "text": "x"}]}, callback, tokenizer_name="test"
            )
    with pytest.raises(ValueError, match="requires tokenizer_name"):
        add_token_counts({"blocks": []}, lambda value: value.split())


def test_token_filter_validation_and_budget_edges():
    from domdown.structured import iter_blocks

    document = {
        "blocks": [
            {"type": "paragraph", "id": "b1", "text": "one", "section_id": "s1"},
            {"type": "code", "id": "b2", "text": "two"},
        ],
        "token_counts": {"b1": 1, "b2": 2},
    }
    assert list(iter_blocks(document, block_include={"paragraph"})) == [dict(document["blocks"][0], tokens=1)]
    assert list(iter_blocks(document, section_id="s1")) == [dict(document["blocks"][0], tokens=1)]
    assert list(iter_blocks(document, token_budget=1)) == [dict(document["blocks"][0], tokens=1)]
    for kwargs in (
        {"include": ["paragraph"]},
        {"min_tokens": -1},
        {"min_tokens": 2, "max_tokens": 1},
        {"block_exclude": "code"},
    ):
        with pytest.raises((TypeError, ValueError)):
            list(iter_blocks(document, **kwargs))
    with pytest.raises(ValueError, match="token counts"):
        list(iter_text_units({"blocks": [{"type": "paragraph", "text": "x"}]}, min_tokens=1))


def test_logical_traversal_handles_invalid_and_empty_atoms():
    with pytest.raises(TypeError, match="must be a list"):
        list(iter_logical_blocks({"blocks": "bad"}))
    doc = {
        "blocks": [
            {"type": "text", "content": [" ", {"type": "inline_code", "content": [{"type": "break"}]}]},
            {"type": "text", "content": [{"type": "link", "content": []}, {"type": "image", "alt": "x"}]},
            {"type": "text", "content": [{"type": "break", "kind": "word"}]},
            {
                "type": "unknown",
                "tag": "span",
                "content": [
                    {"type": "text", "content": ["A"]},
                    {
                        "type": "unknown",
                        "tag": "span",
                        "content": [{"type": "text", "content": ["B"]}, {"type": "caption", "content": ["C"]}],
                    },
                ],
            },
        ]
    }
    units = list(iter_logical_blocks(doc))
    assert any(unit.type == "image" for unit in units)
    assert logical_text({"type": "text", "content": ["  text  "]}) == "text"
    assert logical_text({"type": "preformatted", "text": "  exact\n"}) == "  exact\n"


def test_json_value_recurses_through_sequences_and_mappings():
    assert _json_value((1, {"key": (2, 3)})) == [1, {"key": [2, 3]}]


def test_tokenizer_resolution_and_block_text_edge_paths(monkeypatch):
    import sys
    from types import SimpleNamespace

    import domdown.structured.tokenization as tokenization

    with pytest.raises(ValueError, match="only used with a callable"):
        tokenization._resolve_tokenizer("encoding", "custom")
    with pytest.raises(TypeError, match="must be an encoding name"):
        tokenization._resolve_tokenizer(object(), None)

    fake = SimpleNamespace(get_encoding=lambda name: (_ for _ in ()).throw(KeyError(name)))
    monkeypatch.setitem(sys.modules, "tiktoken", fake)
    with pytest.raises(ValueError, match="Unsupported tiktoken encoding"):
        tokenization._resolve_tokenizer("missing", None)

    class OddTokenizer:
        tokenizer_name = "odd"

        def __call__(self, _text):
            return iter((1, 2))

    document = {"blocks": [{"type": "paragraph", "text": "hello"}]}
    add_token_counts(document, OddTokenizer())
    assert document["tokenization"]["tokenizer"] == "odd"
    assert document["total_tokens"] == 2

    with pytest.raises(TypeError, match="not a string"):
        add_token_counts({"blocks": []}, lambda _text: "bad", tokenizer_name="bad")
    with pytest.raises(ValueError, match="negative"):
        add_token_counts({"blocks": []}, lambda _text: -1, tokenizer_name="negative")


def test_traversal_handles_non_mapping_and_unusual_inline_values():
    assert [unit.block for unit in iter_logical_blocks({"blocks": [None, "ignored", {}]})] == [{}]
    assert logical_text({"type": "preformatted", "text": 42}) == ""
    assert logical_text({"type": "quote", "text": "atomic"}) is None
    assert logical_text({"type": "text", "content": "  keep edge  "}) == "keep edge"
    assert logical_text({"type": "text", "content": [" ", {"type": "inline_code", "text": " x "}, " "]}) == "x"
    assert logical_text({"type": "text", "content": ["left \t", {"type": "break"}, " right"]}) == "left\nright"


def test_traversal_projects_only_eligible_wrapper_content():
    from domdown.structured.traversal import _is_transparent_flow_wrapper, _narrative_flow_count

    assert not _is_transparent_flow_wrapper({"type": "unknown", "tag": "span", "content": "invalid"})
    assert (
        _narrative_flow_count(
            {
                "type": "unknown",
                "tag": "div",
                "content": [
                    {"type": "text", "content": ["hidden"]},
                ],
            }
        )
        == 0
    )
    assert (
        _narrative_flow_count(
            {
                "type": "unknown",
                "tag": "span",
                "content": [
                    {"type": "text", "content": ["one"]},
                    {"type": "image"},
                    {"type": "text", "content": ["two"]},
                ],
            }
        )
        == 2
    )


def test_serializer_json_value_preserves_scalars_and_normalizes_mapping_keys():
    assert _json_value(None) is None
    assert _json_value({1: ["value"]}) == {"1": ["value"]}


def test_serializer_handles_empty_context_and_deduplicates_diagnostics():
    from domdown._core import DomdownOptions, ExtractionCriteria, PipelineContext
    from domdown.structured.serializer import serialize_context

    context = PipelineContext(
        html="",
        options=DomdownOptions(),
        warnings=["same", "same"],
        reproducibility_limitations=["known"],
        extraction_criteria=ExtractionCriteria(limitations=("known", "criteria")),
    )
    result = serialize_context(context)
    assert result["blocks"] == []
    assert result["warnings"] == ["same"]
    assert result["limitations"] == ["known", "criteria"]


def test_tokenizer_reports_optional_dependency_and_invalid_results(monkeypatch):
    import builtins

    import domdown.structured.tokenization as tokenization

    original_import = builtins.__import__

    def without_tiktoken(name, *args, **kwargs):
        if name == "tiktoken":
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_tiktoken)
    with pytest.raises(ImportError, match=r"domdown\[tokens\]"):
        tokenization._resolve_tokenizer("encoding", None)

    with pytest.raises(ValueError, match="requires tokenizer_name"):
        tokenization._resolve_tokenizer(lambda _text: [], None)
    with pytest.raises(TypeError, match="sequence or non-negative integer"):
        add_token_counts({"blocks": []}, lambda _text: 1.5, tokenizer_name="float")


def test_traversal_preserves_atoms_from_empty_text_and_breaks():
    doc = {
        "blocks": [
            {
                "type": "text",
                "content": [
                    {"type": "inline_code", "text": " ", "content": [{"type": "break"}]},
                    {"type": "unknown", "content": []},
                ],
            }
        ]
    }
    assert [unit.type for unit in iter_logical_blocks(doc)] == ["inline_code", "unknown"]
    assert logical_text({"type": "text", "content": ["before \t", {"type": "break"}, " \tafter"]}) == "before\nafter"


def test_tokenizer_counts_link_ids_and_all_table_shapes(monkeypatch):
    import sys
    from types import SimpleNamespace

    import domdown.structured.tokenization as tokenization

    monkeypatch.setattr(tokenization, "version", lambda _package: "1.2")
    encoding = SimpleNamespace(encode=lambda text: list(text.split()))
    monkeypatch.setitem(sys.modules, "tiktoken", SimpleNamespace(get_encoding=lambda _name: encoding))
    document = {
        "blocks": [
            {
                "type": "table",
                "id": "b1",
                "headers": ["head", 2],
                "rows": [
                    ["a", "b"],
                    {"cells": [None, {"blocks": [{"type": "paragraph", "text": "cell"}]}]},
                ],
                "caption": "caption",
            },
            {
                "type": "paragraph",
                "id": "b2",
                "text": "link text",
                "links": [{"id": "link-1", "href": "/target", "text": "target"}],
            },
        ],
    }
    add_token_counts(document, "fake-encoding")
    assert document["tokenization"]["version"] == "1.2"
    assert document["token_counts"]["link-1"] > 0
    assert document["token_counts"]["b1"] > 0
