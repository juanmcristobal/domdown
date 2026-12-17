from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from domdown import html_to_markdown
from domdown.structured import html_to_json
from domdown.structured import html_to_semantic_json as _html_to_semantic_json
from domdown.structured import structured_to_semantic_json as _structured_to_semantic_json


def _strip_addressing(value):
    """Keep v4 content assertions focused on projection, not v5 address fields."""
    if isinstance(value, list):
        return [_strip_addressing(item) for item in value]
    if not isinstance(value, dict):
        return value
    addressing = {
        "id",
        "position",
        "role",
        "section_id",
        "parent_section_id",
        "parent_block_id",
        "hash",
        "content_hash",
        "document_id",
        "document_hash",
        "hashing_version",
        "identity_strategy",
    }
    if value.get("type") == "list_item":
        if "blocks" in value:
            return {"blocks": _strip_addressing(value["blocks"])}
        return value.get("text", "")
    is_block = isinstance(value.get("type"), str)
    result = {
        key: _strip_addressing(item)
        for key, item in value.items()
        if not (is_block and key in addressing)
        and key not in {"document_id", "document_hash", "hashing_version", "identity_strategy"}
    }
    if value.get("type") == "paragraph" and isinstance(value.get("sentences"), list):
        result["sentences"] = [
            sentence["text"] if isinstance(sentence, dict) else sentence for sentence in value["sentences"]
        ]
    return result


def html_to_semantic_json(*args, **kwargs):
    if not kwargs.get("detailed"):
        kwargs.setdefault("text_format", "markdown")
    result = _html_to_semantic_json(*args, **kwargs)
    return result if result.get("schema_version") == 1 else _strip_addressing(result)


def structured_to_semantic_json(*args, **kwargs):
    if not kwargs.get("detailed"):
        kwargs.setdefault("text_format", "markdown")
    result = _structured_to_semantic_json(*args, **kwargs)
    return result if result.get("schema_version") == 1 else _strip_addressing(result)


requires_sentencex = pytest.mark.skipif(
    importlib.util.find_spec("sentencex") is None,
    reason="optional SentenceX dependency",
)


@requires_sentencex
def test_default_semantic_schema_has_explicit_renderable_sentences_and_inline_markdown():
    result = _html_to_semantic_json(
        '<html lang="en"><p>The <strong>malware uses</strong> <code>HTTP</code>. '
        'Read <a href="https://example.com">the report</a>.</p></html>',
        text_format="markdown",
    )
    assert result["schema_version"] == 6
    paragraph = result["blocks"][0]
    assert paragraph["type"] == "paragraph"
    assert "text" not in paragraph and paragraph["id"] == "b1"
    assert [sentence["text"] for sentence in paragraph["sentences"]] == [
        "The **malware uses** `HTTP`.",
        "Read [the report](https://example.com).",
    ]


def test_non_segmenting_mode_uses_text_for_unsegmented_paragraph():
    result = html_to_semantic_json("<p>First line<br>second line without punctuation</p>", segment_sentences=False)
    assert result["blocks"] == [
        {
            "type": "paragraph",
            "text": "First line  \nsecond line without punctuation",
        }
    ]


def test_unsegmented_nested_atomic_paragraph_uses_text_not_sentences():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "list",
                    "ordered": False,
                    "items": [{"blocks": [{"type": "text", "content": ["One. Two. Three."]}]}],
                }
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"][0]["items"] == ["One. Two. Three."]
    assert "sentences" not in json.dumps(result)


def test_segmentation_alignment_failure_returns_text_and_warning(monkeypatch):
    import domdown.structured.semantic as semantic

    def fail(*_args, **_kwargs):
        raise semantic.SentenceSegmentationError("alignment failed")

    monkeypatch.setattr(semantic, "sentence_ranges", fail)
    monkeypatch.setattr(semantic, "ensure_sentencex_available", lambda: None)
    result = structured_to_semantic_json(
        {
            "metadata": {"language": "en"},
            "blocks": [{"type": "text", "content": ["Whole paragraph."]}],
        }
    )
    assert result["blocks"] == [{"type": "paragraph", "text": "Whole paragraph."}]
    assert "sentences" not in result["blocks"][0]
    assert "sentence segmentation unavailable" in result["warnings"][0]


@requires_sentencex
def test_formatting_spanning_sentence_boundaries_is_closed_per_sentence():
    result = html_to_semantic_json('<html lang="en"><p><strong>First sentence. Second sentence.</strong></p></html>')
    assert result["blocks"][0]["sentences"] == [
        "**First sentence.**",
        "**Second sentence.**",
    ]


@requires_sentencex
def test_multi_sentence_direct_quote_recovers_internal_boundary_without_rewriting_text():
    text = '"Changing these algorithms is something that’s been done before. It’s a complex process that takes years," Regenscheid said.'
    result = html_to_semantic_json(f'<html lang="en"><p>{text}</p></html>')
    assert result["blocks"][0]["sentences"] == [
        '"Changing these algorithms is something that’s been done before.',
        'It’s a complex process that takes years," Regenscheid said.',
    ]


@requires_sentencex
def test_detailed_semantic_v1_keeps_legacy_quote_boundary_policy():
    text = '"Changing these algorithms is something that’s been done before. It’s a complex process that takes years," Regenscheid said.'
    structured = html_to_json(f'<html lang="en"><p>{text}</p></html>')
    detailed = structured_to_semantic_json(structured, detailed=True)
    assert len(detailed["blocks"][0]["sentences"]) == 1


@requires_sentencex
def test_single_sentence_quote_stays_whole_and_technical_quotes_are_protected():
    result = html_to_semantic_json(
        '<html lang="en"><p>He said “Stop now.” Then left.</p>' '<p>Run <code>call("a.b")</code>. Then exit.</p></html>'
    )
    assert result["blocks"][0]["sentences"] == [
        "He said “Stop now.”",
        "Then left.",
    ]
    assert result["blocks"][1]["sentences"] == [
        'Run `call("a.b")`.',
        "Then exit.",
    ]


@requires_sentencex
def test_linked_inline_code_keeps_both_the_code_mark_and_destination():
    result = html_to_semantic_json(
        '<html lang="en"><p>Run <a href="https://example.com"><code>tool</code></a>.</p></html>'
    )
    assert result["blocks"][0]["sentences"] == ["Run [`tool`](https://example.com)."]


@requires_sentencex
def test_link_nested_inside_inline_code_keeps_its_destination():
    result = html_to_semantic_json('<html lang="en"><p>Contact <code><a href="/email">email</a></code>.</p></html>')
    assert result["blocks"][0]["sentences"] == ["Contact [`email`](/email)."]


def test_styled_monospace_span_does_not_hide_nested_link_destination():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "text",
                    "content": [
                        "Check ",
                        {
                            "type": "unknown",
                            "tag": "span",
                            "attributes": {"style": "font-family: 'courier new', courier, monospace;"},
                            "content": [
                                {
                                    "type": "link",
                                    "href": "https://example.com/file",
                                    "content": ["example.dll"],
                                }
                            ],
                        },
                        ".",
                    ],
                }
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"][0]["text"] == "Check [`example.dll`](https://example.com/file)."


@requires_sentencex
def test_literal_strikethrough_markers_are_escaped_in_plain_text():
    result = html_to_semantic_json('<html lang="en"><p>The literal ~~marker~~ must remain text.</p></html>')
    assert result["blocks"][0]["sentences"] == [r"The literal \~\~marker\~\~ must remain text."]


def _walk_mappings_for_test(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_mappings_for_test(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_mappings_for_test(child)


@requires_sentencex
def test_presentation_wrappers_are_transparent_and_photo_credit_attaches_to_image():
    from domdown.structured import html_to_json

    html = """<html lang="en"><main><article>
      <h1 class="story-title">Getting Past the Post-Quantum Cryptography Discovery Phase</h1>
      <figure><img src="/quantum.jpg" alt="Quantum computer">
        <span class="CaptionedContent-CreditTo">Source: Peter Hansen via Getty Images</span>
      </figure>
      <p><span class="ContentText ContentText_variant_bodyNormal" data-testid="content-text">
        Recent numbers back up his observations.</span></p>
      <p>Worthless Now, Priceless Later</p>
    </article></main></html>"""
    structured = html_to_json(html)
    structured_before = copy.deepcopy(structured)
    semantic = html_to_semantic_json(html)

    assert structured == structured_before
    assert semantic["blocks"][0] == {
        "type": "heading",
        "text": "Getting Past the Post-Quantum Cryptography Discovery Phase",
        "level": 1,
    }
    image = next(block for block in semantic["blocks"] if block["type"] == "image")
    assert image["credit"] == "Source: Peter Hansen via Getty Images"
    paragraphs = [block for block in semantic["blocks"] if block["type"] == "paragraph"]
    assert not any("Source: Peter Hansen" in sentence for block in paragraphs for sentence in block["sentences"])
    assert any(
        sentence == "Recent numbers back up his observations."
        for block in paragraphs
        for sentence in block["sentences"]
    )
    assert any(sentence == "Worthless Now, Priceless Later" for block in paragraphs for sentence in block["sentences"])
    assert not any(
        "<span" in sentence or "data-testid" in sentence for block in paragraphs for sentence in block["sentences"]
    )
    assert not any("<span" in block.get("text", "") for block in semantic["blocks"] if block["type"] == "heading")


@requires_sentencex
def test_structural_interface_components_are_excluded_but_editorial_content_remains():
    structured = {
        "metadata": {"language": "en"},
        "blocks": [
            {"type": "heading", "level": 1, "content": ["Resent email phishing bypass"]},
            {
                "type": "unknown",
                "tag": "span",
                "attributes": {"class": ["duration"]},
                "content": [{"type": "image", "alt": "Clock Icon"}, "10 min read"],
            },
            {
                "type": "text",
                "content": [
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"class": ["ab-title__pre"]},
                        "content": ["Related Products"],
                    }
                ],
            },
            {
                "type": "unknown",
                "tag": "a",
                "attributes": {"class": ["l-linkcard"], "href": "/products/mail"},
                "content": ["Email security product"],
            },
            {
                "type": "table",
                "rows": [
                    {
                        "cells": [
                            {
                                "blocks": [
                                    {
                                        "type": "text",
                                        "content": [{"type": "strong", "content": ["Related Unit 42 Topics"]}],
                                    }
                                ]
                            },
                            {"blocks": []},
                        ]
                    }
                ],
            },
            {"type": "text", "content": ["Customers are better protected by checking the sender domain."]},
            {
                "type": "text",
                "content": [
                    "Inspect the ",
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"style": "font-family: 'courier new', courier, monospace;"},
                        "content": ["Resent-*"],
                    },
                    " header.",
                ],
            },
            {
                "type": "list",
                "ordered": False,
                "items": [{"blocks": [{"type": "text", "content": ["Verify the sender."]}]}],
            },
        ],
    }
    semantic = structured_to_semantic_json(structured)
    assert not any(block["type"] == "table" for block in semantic["blocks"])
    assert not any("Related Products" in str(block) for block in semantic["blocks"])
    assert not any("min read" in str(block) or "Clock Icon" in str(block) for block in semantic["blocks"])
    assert not any(block.get("type") == "unknown" for block in semantic["blocks"])
    assert any(
        block.get("type") == "paragraph"
        and "customers are better protected"
        in (block.get("text", "") + " " + " ".join(block.get("sentences", []))).casefold()
        for block in semantic["blocks"]
    )
    assert any(
        "`Resent-*`" in (block.get("text", "") + " " + " ".join(block.get("sentences", [])))
        for block in semantic["blocks"]
        if block["type"] == "paragraph"
    )
    assert any(block.get("type") == "list" for block in semantic["blocks"])


@requires_sentencex
def test_presentational_spans_drop_attributes_while_meaningful_inline_styles_map_to_markdown():
    result = html_to_semantic_json(
        '<html lang="en"><p><span class="layout" data-testid="x">Plain</span> '
        '<span style="font-weight: 700">bold</span> <span style="font-style: italic">italic</span> '
        '<span style="text-decoration: line-through">deleted</span> '
        '<span style="font-family: courier, monospace">Resent-*</span> '
        '<a href="/article" data-page-track="true">link</a></p></html>'
    )
    sentence = result["blocks"][0]["sentences"][0]
    assert sentence == "Plain **bold** *italic* ~~deleted~~ `Resent-*` [link](/article)"


@requires_sentencex
def test_generated_ui_ids_and_button_roles_do_not_leak_into_inline_text():
    result = html_to_semantic_json(
        '<html lang="en"><p>Inspect <span id="base-ui-:R74iilpnl6:" '
        'role="button">vector</span>, then continue.</p></html>'
    )
    sentence = result["blocks"][0]["sentences"][0]
    assert sentence == "Inspect vector, then continue."
    assert "data-testid" not in sentence and "data-page-track" not in sentence and "<span" not in sentence


def test_simple_table_with_empty_cell_compacts_and_complex_table_keeps_structure():
    simple = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "table",
                    "rows": [
                        {
                            "cells": [
                                {
                                    "header": False,
                                    "blocks": [{"type": "text", "content": ["Topic"]}],
                                },
                                {"header": False, "blocks": []},
                            ]
                        }
                    ],
                }
            ]
        },
        segment_sentences=False,
    )
    assert simple["blocks"] == [{"type": "table", "variant": "simple", "rows": [["Topic", ""]]}]
    complex_doc = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "table",
                    "rows": [
                        {
                            "cells": [
                                {
                                    "header": True,
                                    "rowspan": 2,
                                    "blocks": [{"type": "text", "content": ["A"]}],
                                }
                            ]
                        }
                    ],
                }
            ]
        },
        segment_sentences=False,
    )
    fallback = complex_doc["blocks"][0]
    assert (
        fallback["type"] == "table"
        and fallback["rows"][0]["cells"][0]["rowspan"] == 2
        and fallback["rows"][0]["cells"][0]["blocks"] == [{"type": "paragraph", "text": "A"}]
    )


def test_unknown_fallback_is_compact_and_retains_only_semantic_attributes():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "aside",
                    "attributes": {
                        "class": ["component"],
                        "style": "color:red",
                        "data-testid": "widget",
                        "aria-label": "Notice",
                    },
                    "content": [{"type": "text", "content": ["Useful notice."]}],
                }
            ]
        },
        segment_sentences=False,
    )
    block = result["blocks"][0]
    assert block == {
        "type": "unknown",
        "tag": "aside",
        "attributes": {"aria-label": "Notice"},
        "content": [{"type": "paragraph", "text": "Useful notice."}],
    }


def test_unknown_fallback_compacts_nested_links_and_transparent_spans():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "aside",
                    "attributes": {"class": ["widget"]},
                    "content": [
                        {
                            "type": "unknown",
                            "tag": "span",
                            "attributes": {"class": ["layout"]},
                            "content": [
                                {
                                    "type": "link",
                                    "href": "https://example.com",
                                    "content": ["Read the report"],
                                }
                            ],
                        },
                        {
                            "type": "unknown",
                            "tag": "a",
                            "attributes": {
                                "class": ["icon-link"],
                                "href": "https://example.org/profile",
                            },
                            "content": [
                                {
                                    "type": "unknown",
                                    "tag": "span",
                                    "attributes": {"class": ["icon"]},
                                    "content": [],
                                }
                            ],
                        },
                        {
                            "type": "unknown",
                            "tag": "a",
                            "attributes": {"href": "https://example.net/profile"},
                            "content": [
                                {
                                    "type": "image",
                                    "src": "https://example.net/avatar.png",
                                    "alt": "Author avatar",
                                }
                            ],
                        },
                    ],
                }
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"] == [
        {
            "type": "unknown",
            "tag": "aside",
            "content": [
                {
                    "type": "link",
                    "url": "https://example.com",
                    "text": "Read the report",
                },
                {"type": "link", "url": "https://example.org/profile"},
                {
                    "type": "image",
                    "src": "https://example.net/avatar.png",
                    "alt": "Author avatar",
                    "link": "https://example.net/profile",
                },
            ],
        }
    ]


def test_transparent_center_and_div_are_flattened_but_meaningful_nav_is_retained():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "center",
                    "attributes": {"class": ["layout"]},
                    "content": [{"type": "text", "content": ["Centered label"]}],
                },
                {
                    "type": "unknown",
                    "tag": "nav",
                    "attributes": {"aria-label": "Table of Contents"},
                    "content": [{"type": "list", "ordered": True, "items": []}],
                },
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"][0] == {"type": "paragraph", "text": "Centered label"}
    assert len(result["blocks"]) == 1


def test_known_accessible_table_wrapper_is_flattened_and_empty_custom_element_dropped():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "markdown-accessiblity-table",
                    "content": [{"type": "table", "rows": []}],
                },
                {
                    "type": "unknown",
                    "tag": "uni-article-paragraph",
                    "content": [
                        {"type": "text", "content": ["First paragraph."]},
                        {"type": "text", "content": ["Second paragraph."]},
                    ],
                },
                {
                    "type": "unknown",
                    "tag": "uni-inline-image",
                    "content": [{"type": "image", "src": "/diagram.png", "alt": "Diagram"}],
                },
                {"type": "unknown", "tag": "uni-youtube-player-article", "content": []},
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"] == [
        {"type": "table", "variant": "simple", "headers": [], "rows": []},
        {"type": "paragraph", "text": "First paragraph."},
        {"type": "paragraph", "text": "Second paragraph."},
        {"type": "image", "src": "/diagram.png", "alt": "Diagram"},
    ]


def test_turbo_frame_and_react_app_wrappers_expose_document_blocks():
    result = _structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "turbo-frame",
                    "content": [
                        {
                            "type": "unknown",
                            "tag": "react-app",
                            "content": [
                                {"type": "heading", "level": 2, "content": ["Analysis"]},
                                {"type": "text", "content": ["The package was compromised."]},
                            ],
                        }
                    ],
                }
            ]
        },
        segment_sentences=False,
    )
    assert [block["type"] for block in result["blocks"]] == ["heading", "paragraph"]
    assert result["blocks"][1]["role"] == "narrative"
    assert result["blocks"][1]["text"] == "The package was compromised."


def test_standalone_link_and_linked_image_have_consistent_compact_types():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "a",
                    "attributes": {"href": "https://example.org/report.pdf"},
                    "content": [{"type": "text", "content": ["Research report"]}],
                },
                {
                    "type": "unknown",
                    "tag": "a",
                    "attributes": {"href": "https://example.org/page"},
                    "content": [{"type": "image", "src": "/thumb.png", "alt": "Report"}],
                },
                {
                    "type": "unknown",
                    "tag": "a",
                    "attributes": {"href": "#anchor"},
                    "content": [],
                },
                {"type": "unknown", "tag": "a", "content": []},
                {
                    "type": "unknown",
                    "tag": "a",
                    "attributes": {"id": "section-anchor"},
                    "content": [],
                },
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"] == [
        {
            "type": "link",
            "url": "https://example.org/report.pdf",
            "text": "Research report",
        },
        {
            "type": "image",
            "src": "/thumb.png",
            "alt": "Report",
            "link": "https://example.org/page",
        },
        {"type": "link", "url": "#anchor"},
        {"type": "unknown", "tag": "a", "attributes": {"id": "section-anchor"}},
    ]


def test_empty_audio_is_omitted_but_audio_with_source_is_preserved():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "audio",
                    "attributes": {"id": "audio-player"},
                },
                {
                    "type": "unknown",
                    "tag": "audio",
                    "attributes": {"src": "/clip.mp3", "controls": True},
                },
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"] == [{"type": "audio", "sources": [{"src": "/clip.mp3"}], "controls": True}]


def test_advertisement_screen_reader_label_is_filtered_structurally_only():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "text",
                    "content": [
                        {
                            "type": "unknown",
                            "tag": "span",
                            "attributes": {"class": ["screen-reader-text"]},
                            "content": ["Advertisement"],
                        }
                    ],
                },
                {
                    "type": "text",
                    "content": ["The word Advertisement appears in this article."],
                },
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"] == [{"type": "paragraph", "text": "The word Advertisement appears in this article."}]


@requires_sentencex
def test_zero_width_anchor_and_inline_image_keep_their_position():
    result = html_to_semantic_json(
        '<html lang="en"><p><a href="#start"></a>Before ' '<img src="/figure.png" alt="Figure"> after.</p></html>'
    )
    assert result["blocks"][0]["sentences"] == ["[](#start)Before"]
    assert result["blocks"][1] == {
        "type": "image",
        "src": "/figure.png",
        "alt": "Figure",
    }
    assert result["blocks"][2]["sentences"] == ["after."]


@requires_sentencex
def test_compact_simple_list_code_and_table_types():
    result = structured_to_semantic_json(
        {
            "metadata": {"language": "en"},
            "blocks": [
                {
                    "type": "list",
                    "ordered": False,
                    "items": [
                        {"blocks": [{"type": "text", "content": ["one"]}]},
                        {
                            "blocks": [
                                {
                                    "type": "text",
                                    "content": [{"type": "strong", "content": ["two"]}],
                                }
                            ]
                        },
                    ],
                },
                {
                    "type": "preformatted",
                    "language_hint": "python",
                    "text": "print(1)\n",
                },
                {
                    "type": "table",
                    "rows": [
                        {
                            "cells": [
                                {
                                    "header": True,
                                    "blocks": [{"type": "text", "content": ["OS"]}],
                                },
                                {
                                    "header": True,
                                    "blocks": [{"type": "text", "content": ["Version"]}],
                                },
                            ]
                        },
                        {
                            "cells": [
                                {
                                    "header": False,
                                    "blocks": [{"type": "text", "content": ["Linux"]}],
                                },
                                {
                                    "header": False,
                                    "blocks": [{"type": "text", "content": ["6.8"]}],
                                },
                            ]
                        },
                    ],
                },
            ],
        }
    )
    assert result["blocks"][0] == {
        "type": "list",
        "ordered": False,
        "items": ["one", "**two**"],
    }
    assert result["blocks"][1] == {
        "type": "code",
        "language": "python",
        "text": "print(1)\n",
    }
    assert result["blocks"][2] == {
        "type": "table",
        "variant": "simple",
        "rows": [["Linux", "6.8"]],
        "headers": ["OS", "Version"],
    }


@requires_sentencex
def test_complex_table_falls_back_to_high_fidelity_structure_and_schema_v1_remains_available():
    source = html_to_json('<html lang="en"><table><tr><th rowspan="2">A</th><td>x</td></tr></table></html>')
    compact = structured_to_semantic_json(source)
    detailed = structured_to_semantic_json(source, detailed=True)
    assert compact["schema_version"] == 6
    assert compact["blocks"][0]["type"] == "table"
    assert compact["blocks"][0]["rows"][0]["cells"][0]["rowspan"] == 2
    assert detailed["schema_version"] == 1


def test_existing_tex_annotation_projects_to_atomic_latex_math_without_duplication():
    formula = r"{\displaystyle y^{2}=x^{3}+ax+b,}"
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "math",
                    "attributes": {
                        "xmlns": "http://www.w3.org/1998/Math/MathML",
                        "alttext": formula,
                        "aria-label": "elliptic curve formula",
                    },
                    "content": [{"type": "unknown", "tag": "mi", "content": [{"type": "text", "content": ["y"]}]}],
                }
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"] == [
        {"type": "math", "format": "latex", "text": formula, "attributes": {"aria-label": "elliptic curve formula"}}
    ]
    assert result["blocks"][0]["text"] == formula


def test_mathml_fallback_preserves_semantics_and_math_attributes():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "unknown",
                    "tag": "math",
                    "attributes": {
                        "xmlns": "http://www.w3.org/1998/Math/MathML",
                        "display": "block",
                        "aria-label": "x squared",
                    },
                    "content": [
                        {
                            "type": "unknown",
                            "tag": "msup",
                            "content": [
                                {"type": "unknown", "tag": "mi", "content": [{"type": "text", "content": ["x"]}]},
                                {"type": "unknown", "tag": "mn", "content": [{"type": "text", "content": ["2"]}]},
                            ],
                        }
                    ],
                }
            ]
        },
        segment_sentences=False,
    )
    math = result["blocks"][0]
    assert math["type"] == "math" and math["format"] == "mathml"
    assert math["display"] == "block"
    assert 'aria-label="x squared"' in math["text"]
    assert "<msup>" in math["text"] and "<mi>x</mi>" in math["text"]


def test_inline_math_uses_latex_syntax_without_segmenter_exposing_math_punctuation():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "text",
                    "content": [
                        "The result is ",
                        {
                            "type": "unknown",
                            "tag": "math",
                            "attributes": {"alttext": r"x^{2}."},
                            "content": [
                                {"type": "unknown", "tag": "mi", "content": [{"type": "text", "content": ["x"]}]}
                            ],
                        },
                        " today.",
                    ],
                }
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"][0]["text"] == r"The result is $x^{2}.$ today."


@requires_sentencex
def test_math_inline_ranges_are_protected_from_sentence_boundary_detection():
    result = html_to_semantic_json(
        '<html lang="en"><p>Equation <math alttext="x. y."><mi>x</mi></math> holds. Next.</p></html>'
    )
    # HTML extraction keeps MathML atomic. This asserts only that any inline math
    # recognized by the semantic projector is not split internally.
    assert all(
        "<mi>" not in item
        for block in result["blocks"]
        if block.get("type") == "paragraph"
        for item in block.get("sentences", [])
    )


def test_shebang_and_filename_plus_source_syntax_classify_code_but_logs_stay_preformatted():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {"type": "preformatted", "text": "#!/bin/bash\nset -e\necho ok\n"},
                {
                    "type": "preformatted",
                    "text": "# decode_stages.py\nimport base64, re, os\ndef decode(data):\n    return base64.b64decode(data)\n",
                },
                {"type": "preformatted", "text": "#!/usr/bin/env custom-runner\n--report\n"},
                {"type": "preformatted", "text": "INFO 2026-03-24 worker started\nERROR connection refused\n"},
                {"type": "preformatted", "text": "  keep indentation\n\n"},
            ]
        },
        segment_sentences=False,
    )
    assert result["blocks"][:4] == [
        {"type": "code", "language": "bash", "text": "#!/bin/bash\nset -e\necho ok\n"},
        {
            "type": "code",
            "language": "python",
            "text": "# decode_stages.py\nimport base64, re, os\ndef decode(data):\n    return base64.b64decode(data)\n",
        },
        {"type": "code", "text": "#!/usr/bin/env custom-runner\n--report\n"},
        {"type": "preformatted", "text": "INFO 2026-03-24 worker started\nERROR connection refused\n"},
    ]
    assert result["blocks"][4] == {"type": "preformatted", "text": "  keep indentation\n\n"}


def test_structurally_marked_byline_is_removed_and_only_missing_metadata_is_filled():
    structured = {
        "metadata": {"author": ["Author from metadata"], "published": "2026-03-24T00:00:00Z"},
        "blocks": [
            {
                "type": "text",
                "content": [
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"class": ["byline"]},
                        "content": ["Source Author"],
                    },
                    {
                        "type": "unknown",
                        "tag": "time",
                        "attributes": {"datetime": "2025-01-02T03:04:05Z"},
                        "content": ["Jan 2, 2025"],
                    },
                    {"type": "unknown", "tag": "span", "attributes": {"aria-hidden": "true"}, "content": ["•"]},
                    "10 min read",
                ],
            },
            {"type": "text", "content": ["A legitimate paragraph mentions 10 min read as an example."]},
        ],
    }
    result = structured_to_semantic_json(structured, segment_sentences=False)
    assert result["metadata"]["author"] == ["Author from metadata"]
    assert result["metadata"]["published"] == "2026-03-24T00:00:00Z"
    assert result["metadata"]["reading_time_minutes"] == 10
    assert result["blocks"] == [
        {"type": "paragraph", "text": "A legitimate paragraph mentions 10 min read as an example."}
    ]

    missing_metadata = structured_to_semantic_json(
        {
            "metadata": {},
            "blocks": [
                {
                    "type": "text",
                    "content": [
                        {
                            "type": "unknown",
                            "tag": "span",
                            "attributes": {"class": ["flex", "items-center"]},
                            "content": ["Ada Lovelace"],
                        },
                        {"type": "unknown", "tag": "span", "attributes": {"aria-hidden": "true"}, "content": ["•"]},
                        {
                            "type": "unknown",
                            "tag": "time",
                            "attributes": {"datetime": "1843-01-01"},
                            "content": ["Jan 1, 1843"],
                        },
                        "8 min read",
                    ],
                }
            ],
        },
        segment_sentences=False,
    )
    assert missing_metadata["metadata"] == {
        "author": ["Ada Lovelace"],
        "published": "1843-01-01",
        "reading_time_minutes": 8,
    }


def test_toc_with_retained_anchors_is_typed_and_empty_placeholder_is_omitted():
    source = {
        "blocks": [
            {
                "type": "unknown",
                "tag": "nav",
                "attributes": {"aria-label": "Table of Contents"},
                "content": [
                    {"type": "text", "content": [{"type": "link", "href": "#intro", "content": ["Introduction"]}]},
                    {"type": "text", "content": [{"type": "link", "href": "#analysis", "content": ["Analysis"]}]},
                ],
            },
            {
                "type": "unknown",
                "tag": "nav",
                "attributes": {"aria-label": "Table of Contents"},
                "content": [{"type": "heading", "level": 2, "content": ["Table of Contents"]}],
            },
        ]
    }
    result = structured_to_semantic_json(source, segment_sentences=False)
    assert result["blocks"] == [
        {
            "type": "toc",
            "items": [
                {"text": "Introduction", "url": "#intro"},
                {"text": "Analysis", "url": "#analysis"},
            ],
        }
    ]


def test_socket_article_preserves_all_figure_captions_and_image_descriptions():
    root = Path(__file__).resolve().parents[2]
    html = (root / "tests/fixtures/semantic/socket_malicious_firefox_addons.html").read_text()
    document = _html_to_semantic_json(
        html, segment_sentences=False, omit_embedded_image_data=True, text_format="markdown"
    )
    images = [block for block in document["blocks"] if block.get("type") == "image"]
    captions = [block for block in images if block.get("caption")]
    units = list(__import__("domdown.structured", fromlist=["iter_text_units"]).iter_text_units(document))

    assert len(captions) == 7
    assert len([unit for unit in units if unit["type"] == "image_caption"]) == 7
    hero = next(block for block in images if block.get("alt"))
    assert hero["alt"].startswith("19 Malicious Firefox Add-ons")
    assert any(unit["id"] == f"{hero['id']}.alt" and unit["text"] == hero["alt"] for unit in units)
    assert all(not block.get("alt") for block in images if block.get("id") != hero.get("id"))
    markdown = html_to_markdown(html)
    for caption in (block["caption"] for block in captions):
        plain_caption = caption.replace("*", "").replace(r"\[", "[").replace(r"\]", "]").replace(r"\.", ".")
        normalized_markdown = markdown.replace(r"\[", "[").replace(r"\]", "]").replace(r"\.", ".")
        assert normalized_markdown.count(plain_caption) == 1


def test_structured_v1_projects_without_mutation_and_unknown_versions_are_rejected():
    historical = {
        "schema_version": 1,
        "metadata": {},
        "blocks": [
            {"type": "image", "src": "/old.png", "alt": "Historical image"},
            {"type": "caption", "content": ["Historical caption"]},
        ],
    }
    before = copy.deepcopy(historical)
    semantic = _structured_to_semantic_json(historical, segment_sentences=False)

    assert semantic["schema_version"] == 6
    assert [block["type"] for block in semantic["blocks"]] == ["image", "caption"]
    assert semantic["blocks"][0]["id"] == "b1"
    assert semantic["blocks"][1]["id"] == "b2"
    assert historical == before
    with pytest.raises(ValueError, match="Unsupported structured schema_version: 99"):
        _structured_to_semantic_json({**historical, "schema_version": 99}, segment_sentences=False)


def test_captions_remain_independent_when_structured_input_does_not_encode_figure_ownership():
    result = structured_to_semantic_json(
        {
            "blocks": [
                {"type": "image", "src": "/a.png", "alt": "A"},
                {"type": "caption", "content": ["Figure A"]},
                {"type": "image", "src": "/b.png", "alt": "B"},
            ]
        },
        segment_sentences=False,
    )
    assert [block["type"] for block in result["blocks"]] == ["image", "caption", "image"]


def test_wikipedia_mathjax_alttext_is_emitted_once_as_latex_math():
    root = Path(__file__).resolve().parents[2]
    html = (root / "tests/real/html/en.wikipedia.org_wiki_Elliptic-curve_cryptography.html").read_text()
    result = html_to_semantic_json(html, segment_sentences=False)
    math = [block for block in _walk_mappings_for_test(result["blocks"]) if block.get("type") == "math"]
    assert math
    assert all(block["format"] == "latex" for block in math)
    assert any("y^{2}=x^{3}+ax+b" in block["text"] for block in math)
    assert not any(
        block.get("type") == "unknown" and block.get("tag") == "math"
        for block in _walk_mappings_for_test(result["blocks"])
    )


@pytest.mark.parametrize(
    ("source_prefix", "language"),
    [
        ("# decode_stages.py", "python"),
        ("#!/bin/bash", "bash"),
    ],
)
def test_explicit_source_code_samples_use_code_type_without_text_changes(source_prefix, language):
    html = (
        "<article><pre class='language-python'># decode_stages.py\nimport base64, re, os\n"
        "def decode(data):\n    return base64.b64decode(data)\n</pre></article>"
        if language == "python"
        else "<article><pre>#!/bin/bash\nprintf 'safe\\n'\n</pre></article>"
    )
    result = html_to_semantic_json(html, segment_sentences=False)
    code = [block for block in result["blocks"] if block.get("type") == "code"]
    target = next(block for block in code if block["text"].startswith(source_prefix))
    assert target["language"] == language
    structured = html_to_json(html)
    original = [block["text"] for block in structured["blocks"] if block.get("type") == "preformatted"]
    projected = [block["text"] for block in result["blocks"] if block.get("type") in {"code", "preformatted"}]
    assert original == projected


def test_safedep_byline_metadata_is_migrated_without_becoming_a_paragraph():
    source = {
        "metadata": {},
        "blocks": [
            {
                "type": "text",
                "content": [
                    {
                        "type": "unknown",
                        "tag": "span",
                        "attributes": {"class": ["byline"]},
                        "content": ["SafeDep Team"],
                    },
                    {
                        "type": "unknown",
                        "tag": "time",
                        "attributes": {"datetime": "2026-03-24T00:00:00.000Z"},
                        "content": ["Mar 24, 2026"],
                    },
                    {"type": "unknown", "tag": "span", "attributes": {"aria-hidden": "true"}, "content": ["•"]},
                    "10 min read",
                ],
            },
            {"type": "text", "content": ["The malicious package targets developers."]},
        ],
    }
    result = structured_to_semantic_json(source, segment_sentences=False)
    assert result["metadata"]["author"] == ["SafeDep Team"]
    assert result["metadata"]["published"] == "2026-03-24T00:00:00.000Z"
    assert result["metadata"]["reading_time_minutes"] == 10
    assert not any("min read" in json.dumps(block).lower() for block in result["blocks"])


def test_missing_toc_entries_are_not_fabricated_from_a_navigation_heading():
    structured = {
        "metadata": {},
        "blocks": [
            {
                "type": "unknown",
                "tag": "nav",
                "attributes": {"aria-label": "Table of Contents"},
                "content": [{"type": "heading", "level": 2, "content": ["Table of Contents"]}],
            }
        ],
    }
    semantic = structured_to_semantic_json(structured, segment_sentences=False)
    assert not any(block.get("type") == "toc" for block in semantic["blocks"])


def test_text_format_plain_default_and_explicit_markdown_projection():
    import domdown

    html = (
        r"<article><h2>Heading [x] \ path</h2>"
        r"<p>The <strong>malware</strong> and <em>attack</em> at "
        r"<a href='https://example.test/a[.]b'>example[.]com</a> use <code>foo[.]bar</code>.</p>"
        r"<p>IOC hxxps://api[.]&lt;domain&gt;/api/ C:\temp\file</p>"
        r"<ul><li>List <strong>item</strong>.</li></ul>"
        r"<table><tr><th>Header</th></tr><tr><td>Cell [.] \\</td></tr></table>"
        r"<blockquote><p>Quoted <em>text</em>.</p></blockquote>"
        r"<pre>raw [.] \\ **literal**</pre></article>"
    )
    default = domdown.document(html, segment_sentences=False)
    plain = domdown.document(html, text_format="plain", segment_sentences=False)
    markdown = domdown.document(html, text_format="markdown", segment_sentences=False)

    assert default == plain
    assert default["text_format"] == "plain"
    assert markdown["text_format"] == "markdown"
    blocks = default["blocks"]
    assert blocks[0]["text"] == r"Heading [x] \ path"
    assert blocks[1]["text"] == "The malware and attack at example[.]com use foo[.]bar."
    assert blocks[2]["text"] == r"IOC hxxps://api[.]<domain>/api/ C:\temp\file"
    assert blocks[3]["items"][0]["text"] == "List item."
    assert blocks[4]["headers"] == ["Header"]
    assert blocks[5]["text"] == "Quoted text."
    assert markdown["blocks"][1]["text"] == (
        r"The **malware** and *attack* at [example\[.\]com](https://example.test/a[.]b) " r"use `foo[.]bar`."
    )
    assert markdown["blocks"][0]["text"] == r"Heading \[x\] \\ path"
    assert blocks[-1]["text"] == r"raw [.] \\ **literal**"
    assert markdown["blocks"][-1]["text"] == r"raw [.] \\ **literal**"


def test_text_format_rejects_unsupported_values_and_direct_markdown_is_unchanged():
    import domdown

    with pytest.raises(ValueError, match="text_format must be 'plain' or 'markdown'"):
        domdown.document("<p>text</p>", text_format="html")
    with pytest.raises(ValueError, match="text_format must be 'plain' or 'markdown'"):
        _html_to_semantic_json("<p>text</p>", text_format=None, segment_sentences=False)
    with pytest.raises(ValueError, match="only for compact semantic documents"):
        _html_to_semantic_json("<p>text</p>", detailed=True, text_format="markdown")

    html = "<article><p>The <strong>malware</strong> is safe.</p></article>"
    assert domdown.html_to_markdown(html) == html_to_markdown(html)
