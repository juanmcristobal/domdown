"""Generic, role-independent semantic text access tests."""

from __future__ import annotations

import copy
import importlib.util

import pytest

from domdown.structured import (
    get_text_unit,
    html_to_semantic_json,
    iter_blocks,
    iter_links,
    iter_text_units,
    structured_to_semantic_json,
)
from domdown.structured.tokenization import add_token_counts


def _document():
    return {
        "schema_version": 5,
        "format": "semantic",
        "metadata": {"title": "T"},
        "blocks": [
            {
                "type": "heading",
                "id": "b1",
                "position": 1,
                "text": "Section",
                "section_id": None,
                "role": "context",
                "hash": "h1",
            },
            {
                "type": "paragraph",
                "id": "b2",
                "position": 2,
                "text": "Intro text.",
                "section_id": "b1",
                "role": "narrative",
                "hash": "h2",
            },
            {
                "type": "list",
                "id": "b3",
                "position": 3,
                "section_id": "b1",
                "role": "complement",
                "hash": "h3",
                "items": [
                    {
                        "type": "list_item",
                        "id": "b3.i1",
                        "position": 1,
                        "parent_block_id": "b3",
                        "section_id": "b1",
                        "role": "complement",
                        "text": "Impact finding.",
                        "hash": "h31",
                    },
                    {
                        "type": "list_item",
                        "id": "b3.i2",
                        "position": 2,
                        "parent_block_id": "b3",
                        "section_id": "b1",
                        "blocks": [
                            {
                                "type": "paragraph",
                                "id": "b3.i2.b1",
                                "position": 1,
                                "parent_block_id": "b3.i2",
                                "section_id": "b1",
                                "text": "Nested text.",
                                "hash": "h32",
                            },
                            {
                                "type": "list",
                                "id": "b3.i2.b2",
                                "position": 2,
                                "parent_block_id": "b3.i2",
                                "section_id": "b1",
                                "items": [
                                    {
                                        "type": "list_item",
                                        "id": "b3.i2.b2.i1",
                                        "position": 1,
                                        "parent_block_id": "b3.i2.b2",
                                        "text": "Nested child.",
                                        "hash": "h321",
                                    }
                                ],
                            },
                        ],
                    },
                ],
            },
            {
                "type": "table",
                "variant": "simple",
                "id": "b4",
                "position": 4,
                "section_id": "b1",
                "role": "complement",
                "hash": "h4",
                "headers": ["Name", "Value"],
                "rows": [["alpha", "1"]],
            },
            {
                "type": "image",
                "id": "b5",
                "position": 5,
                "section_id": "b1",
                "role": "complement",
                "hash": "h5",
                "src": "https://example.test/a.png",
                "alt": "Diagram description",
                "title": "Long description",
            },
            {
                "type": "image",
                "id": "b6",
                "position": 6,
                "section_id": "b1",
                "role": "complement",
                "hash": "h6",
                "alt": "Same",
                "title": "Same",
            },
            {
                "type": "quote",
                "id": "b7",
                "position": 7,
                "section_id": "b1",
                "role": "complement",
                "hash": "h7",
                "text": "Quoted evidence.",
            },
            {
                "type": "code",
                "id": "b8",
                "position": 8,
                "section_id": "b1",
                "role": "complement",
                "hash": "h8",
                "text": "print(1)",
            },
            {
                "type": "unknown",
                "id": "b9",
                "position": 9,
                "section_id": "b1",
                "role": "unknown",
                "hash": "h9",
                "tag": "div",
                "content": [{"type": "paragraph", "text": "Recovered unknown text."}],
            },
        ],
    }


def test_block_granularity_exposes_text_without_role_gate_or_parent_duplication():
    document = _document()
    before = copy.deepcopy(document)
    units = list(iter_text_units(document))
    ids = [unit["id"] for unit in units]
    assert len(ids) == len(set(ids))
    assert "b3" not in ids and "b4" not in ids
    assert {"b3.i1", "b3.i2.b1", "b3.i2.b2.i1"}.issubset(ids)
    assert {"b4.r1.c1", "b4.r1.c2", "b4.r2.c1", "b4.r2.c2"}.issubset(ids)
    assert {"b5.alt", "b5.title"}.issubset(ids)
    assert "b6.title" not in ids
    assert "b8" in ids and "b9" in ids
    assert [unit["document_position"] for unit in units] == list(range(1, len(units) + 1))
    assert next(unit for unit in units if unit["id"] == "b3.i1")["role"] == "complement"
    assert next(unit for unit in units if unit["id"] == "b3.i1")["block_type"] == "list"
    assert document == before


def test_sentence_granularity_keeps_unsegmented_units_as_fallbacks():
    document = _document()
    paragraph = document["blocks"][1]
    paragraph.pop("text")
    paragraph["sentences"] = [
        {"id": "b2.s1", "position": 1, "hash": "s1", "text": "First."},
        {"id": "b2.s2", "position": 2, "hash": "s2", "text": "Second."},
    ]
    units = list(iter_text_units(document, granularity="sentence"))
    sentences = [unit for unit in units if unit["type"] == "sentence"]
    assert [unit["id"] for unit in sentences] == ["b2.s1", "b2.s2"]
    assert all(unit["segmented"] for unit in sentences)
    fallback = next(unit for unit in units if unit["id"] == "b3.i1")
    assert fallback["segmented"] is False
    assert fallback["text"] == "Impact finding."


def test_filters_distinguish_unit_type_from_containing_block_type():
    document = _document()
    units = list(iter_text_units(document, include={"table_cell"}))
    headers = list(iter_text_units(document, include={"table_header"}))
    assert len(units) == 2
    assert len(headers) == 2
    assert list(iter_text_units(document, block_exclude={"table"}))
    assert list(iter_text_units(document, block_include={"table"}, include={"table_cell"})) == units
    assert list(iter_text_units(document, block_include={"table"}, include={"table_header"})) == headers
    assert list(iter_text_units(document, exclude={"code"}))
    assert all(unit["type"] != "code" for unit in iter_text_units(document, exclude={"code"}))
    assert get_text_unit(document, "b3.i1")["text"] == "Impact finding."
    assert get_text_unit(document, "missing") is None


def test_link_record_without_persisted_id_gets_a_deterministic_derived_id():
    document = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "code",
                    "text": "Download report",
                    "links": [
                        {"text": "report", "href": "https://example.test/report"},
                    ],
                }
            ]
        },
        segment_sentences=False,
        tokenizer=lambda value: value.split(),
        tokenizer_name="words-v1",
    )

    link = next(iter_links(document))

    assert link["id"] == "b1.l1"
    assert link["parent_block_id"] == "b1"
    assert link["text"] == "report"
    assert link["href"] == "https://example.test/report"
    assert link["tokens"] == 1


def test_link_inside_atomic_unknown_drops_unresolvable_nested_sentence_reference():
    document = {
        "blocks": [
            {
                "type": "unknown",
                "id": "b1",
                "tag": "turbo-frame",
                "content": [
                    {
                        "type": "paragraph",
                        "id": "b1.b1",
                        "text": "Read report.",
                        "sentences": [{"id": "b1.b1.s1", "text": "Read report.", "hash": "h"}],
                        "links": [
                            {
                                "id": "b1.b1.l1",
                                "text": "report",
                                "href": "https://example.test/report",
                                "sentence_id": "b1.b1.s1",
                            }
                        ],
                    }
                ],
            }
        ],
    }

    link = next(iter_links(document))
    units = list(iter_text_units(document, granularity="sentence"))

    assert link["parent_block_id"] == "b1.b1"
    assert link["href"] == "https://example.test/report"
    assert "sentence_id" not in link
    assert [unit["id"] for unit in units] == ["b1"]


def test_tokenizer_is_optional_and_token_counts_do_not_change_content_identity():
    source = {"metadata": {"language": "en"}, "blocks": [{"type": "text", "content": ["A Unicode café."]}]}
    no_counts = structured_to_semantic_json(source, segment_sentences=False, document_id="stable")
    assert "tokenization" not in no_counts

    def word_tokens(text: str):
        return text.split()

    counted = structured_to_semantic_json(
        source,
        segment_sentences=False,
        document_id="stable",
        tokenizer=word_tokens,
        tokenizer_name="test-whitespace-v1",
    )
    assert counted["document_hash"] == no_counts["document_hash"]
    assert counted["blocks"][0]["hash"] == no_counts["blocks"][0]["hash"]
    assert counted["tokenization"]["tokenizer"] == "test-whitespace-v1"
    assert counted["total_tokens"] == 3
    unit = next(iter_text_units(counted))
    assert unit["tokens"] == 3
    assert get_text_unit(counted, unit["id"])["tokens"] == 3
    assert list(iter_text_units(counted, min_tokens=0))


def test_tokenizer_validation_and_filter_bounds():
    document = _document()
    with pytest.raises(ValueError, match="requires document token counts"):
        list(iter_text_units(document, min_tokens=0))
    with pytest.raises(ValueError, match="non-negative"):
        list(iter_text_units(document, min_tokens=-1))
    with pytest.raises(ValueError, match="cannot be greater"):
        list(iter_text_units(document, min_tokens=3, max_tokens=2))
    with pytest.raises(ValueError, match="tokenizer_name"):
        structured_to_semantic_json({"blocks": []}, segment_sentences=False, tokenizer=lambda text: [])
    with pytest.raises(ValueError, match="requires a tokenizer"):
        structured_to_semantic_json({"blocks": []}, segment_sentences=False, tokenizer_name="x")


def test_inclusive_bounds_and_budget_skip_oversized_units():
    document = structured_to_semantic_json(
        {
            "blocks": [
                {"type": "heading", "content": ["a"]},
                {"type": "text", "content": ["one two"]},
                {"type": "text", "content": ["z"]},
            ]
        },
        segment_sentences=False,
        document_id="budget",
        tokenizer=lambda text: text.split(),
        tokenizer_name="words-v1",
    )
    exact = list(iter_text_units(document, min_tokens=2, max_tokens=2))
    assert [unit["text"] for unit in exact] == ["one two"]
    # The 2-token middle unit does not fit after the 1-token heading, so it is
    # skipped; the final 1-token unit still fits and is returned.
    budgeted = list(iter_text_units(document, token_budget=2))
    assert [unit["text"] for unit in budgeted] == ["a", "z"]
    assert sum(unit["tokens"] for unit in budgeted) <= 2
    with pytest.raises(ValueError, match="token counts"):
        list(iter_text_units(_document(), token_budget=1))


def test_iter_blocks_includes_nested_cells_and_optional_token_counts():
    document = _document()
    assert any(block.get("id") == "b3.i1" for block in iter_blocks(document))
    assert any(block.get("id") == "b4.r1.c1" for block in iter_blocks(document))
    without_tables = list(iter_blocks(document, block_exclude={"table"}))
    assert all(block.get("type") not in {"table", "table_cell", "table_header"} for block in without_tables)
    own_type_only = list(iter_blocks(document, block_include={"table"}, exclude={"table"}))
    assert len(own_type_only) == 4
    assert not list(iter_blocks(document, block_include={"table"}, block_exclude={"table"}))
    counted = structured_to_semantic_json(
        {"blocks": [{"type": "text", "content": ["one two"]}]},
        segment_sentences=False,
        tokenizer=lambda text: text.split(),
        tokenizer_name="words-v1",
    )
    assert next(iter_blocks(counted))["tokens"] == 2
    assert list(iter_blocks(counted, min_tokens=2))


def test_html_api_accepts_optional_tiktoken_encoding_when_installed():
    if importlib.util.find_spec("tiktoken") is None:
        pytest.skip("tiktoken optional extra is not installed")
    document = html_to_semantic_json(
        "<html lang='en'><p>SafeDep impact list.</p><ul><li>Finding one.</li></ul></html>",
        segment_sentences=False,
        tokenizer="o200k_base",
    )
    assert document["tokenization"]["implementation"] == "tiktoken"
    assert document["tokenization"]["tokenizer"] == "o200k_base"
    assert document["total_tokens"] == 8


def test_image_caption_is_one_native_text_unit_and_empty_alt_is_not_emitted():
    document = html_to_semantic_json(
        '<article><figure><custom-frame><div><img src="/image.png" alt=""></div>'
        "<div><figcaption>Useful caption.</figcaption></div></custom-frame></figure></article>",
        segment_sentences=False,
    )
    image = next(block for block in document["blocks"] if block["type"] == "image")
    units = list(iter_text_units(document))

    assert get_text_unit(document, f"{image['id']}.caption")["text"] == "Useful caption."
    assert [unit["id"] for unit in units if unit["type"] == "image_caption"] == [f"{image['id']}.caption"]
    assert not any(unit["type"] == "image_alt" for unit in units)


def test_historical_semantic_v5_image_units_keep_their_ids_and_document_unchanged():
    document = {
        "schema_version": 5,
        "format": "semantic",
        "metadata": {},
        "blocks": [
            {
                "type": "image",
                "id": "b7",
                "position": 7,
                "role": "complement",
                "alt": "Diagram description",
                "caption": "Stored v5 image caption",
                "alt_sentences": [{"id": "b7.alt.s1", "position": 1, "text": "Diagram description"}],
            },
            {"type": "caption", "id": "b8", "position": 8, "role": "complement", "text": "Old caption"},
        ],
    }
    before = copy.deepcopy(document)

    assert get_text_unit(document, "b7.alt")["text"] == "Diagram description"
    assert get_text_unit(document, "b7.caption")["text"] == "Stored v5 image caption"
    assert get_text_unit(document, "b8")["text"] == "Old caption"
    assert get_text_unit(document, "b7.alt.s1", granularity="sentence")["text"] == "Diagram description"
    assert document == before


def test_image_caption_sentence_granularity_falls_back_when_no_caption_sentences_exist():
    document = {
        "schema_version": 6,
        "format": "semantic",
        "blocks": [
            {
                "type": "image",
                "id": "b1",
                "position": 1,
                "role": "complement",
                "caption": "Image caption without aligned sentence spans",
                "caption_sentences": [],
            }
        ],
    }
    units = list(iter_text_units(document, granularity="sentence"))
    assert len(units) == 1
    assert units[0]["id"] == "b1.caption"
    assert units[0]["text"] == "Image caption without aligned sentence spans"
    assert units[0]["segmented"] is False


def test_native_image_caption_sentence_ids_resolve_without_rewriting_semantic_documents():
    document = {
        "schema_version": 6,
        "format": "semantic",
        "blocks": [
            {
                "type": "image",
                "id": "b3",
                "position": 3,
                "role": "complement",
                "caption": "First. Second.",
                "caption_sentences": [
                    {"id": "b3.caption.s1", "position": 1, "hash": "h1", "text": "First."},
                    {"id": "b3.caption.s2", "position": 2, "hash": "h2", "text": "Second."},
                ],
            }
        ],
    }
    before = copy.deepcopy(document)

    units = list(iter_text_units(document, granularity="sentence"))
    assert [unit["id"] for unit in units] == ["b3.caption.s1", "b3.caption.s2"]
    assert get_text_unit(document, "b3.caption.s2", granularity="sentence")["text"] == "Second."
    assert document == before


@pytest.mark.skipif(importlib.util.find_spec("sentencex") is None, reason="SentenceX optional extra is not installed")
def test_generated_image_caption_sentence_ids_resolve_with_block_caption_intact():
    document = html_to_semantic_json(
        "<figure><img src='diagram.png' alt='Diagram'><figcaption>First sentence. Second sentence.</figcaption></figure>",
        segment_sentences=True,
        language="en",
    )
    image = next(block for block in document["blocks"] if block["type"] == "image")

    assert image["caption"] == "First sentence. Second sentence."
    assert get_text_unit(document, f"{image['id']}.caption")["text"] == image["caption"]
    sentence_units = list(iter_text_units(document, granularity="sentence"))
    caption_sentences = [unit for unit in sentence_units if unit.get("source_type") == "image_caption"]
    assert [unit["id"] for unit in caption_sentences] == [f"{image['id']}.caption.s1", f"{image['id']}.caption.s2"]
    assert [unit["text"] for unit in caption_sentences] == ["First sentence.", "Second sentence."]
    assert get_text_unit(document, f"{image['id']}.caption.s2", granularity="sentence")["text"] == "Second sentence."


def test_table_block_token_count_includes_caption_once():
    document = {
        "blocks": [
            {
                "type": "table",
                "id": "b1",
                "caption": "Table caption",
                "headers": ["Name"],
                "rows": [["Example"]],
            }
        ]
    }
    add_token_counts(document, lambda text: text.split(), tokenizer_name="words-v1")
    assert document["token_counts"]["b1"] == 4
    assert document["total_tokens"] == 4


@pytest.mark.skipif(importlib.util.find_spec("sentencex") is None, reason="SentenceX optional extra is not installed")
def test_non_paragraph_prose_units_receive_addressable_sentence_views():
    source = {
        "metadata": {"language": "en"},
        "blocks": [
            {
                "type": "list",
                "ordered": False,
                "items": [
                    {"blocks": [{"type": "text", "content": ["First finding. Second finding."]}]},
                    {
                        "blocks": [
                            {
                                "type": "list",
                                "ordered": True,
                                "items": [{"blocks": [{"type": "text", "content": ["Nested one. Nested two."]}]}],
                            }
                        ]
                    },
                ],
            },
            {"type": "quote", "blocks": [{"type": "text", "content": ["Quoted first. Quoted second."]}]},
            {"type": "caption", "content": ["Caption first. Caption second."]},
            {
                "type": "image",
                "src": "/diagram.png",
                "alt": "Diagram first. Diagram second.",
                "title": "Title first. Title second.",
            },
            {"type": "preformatted", "text": "First. Second.\n"},
        ],
    }
    segmented = structured_to_semantic_json(source)
    units = list(iter_text_units(segmented, granularity="sentence"))
    sentences = [unit for unit in units if unit["type"] == "sentence"]
    assert [unit["id"] for unit in sentences] == [
        "b1.i1.s1",
        "b1.i1.s2",
        "b1.i2.b1.i1.s1",
        "b1.i2.b1.i1.s2",
        "b2.s1",
        "b2.s2",
        "b3.s1",
        "b3.s2",
        "b4.alt.s1",
        "b4.alt.s2",
        "b4.title.s1",
        "b4.title.s2",
    ]
    assert all(unit["segmented"] for unit in sentences)
    assert all(
        unit["source_type"] in {"list_item", "quote", "caption", "image_alt", "image_title"} for unit in sentences
    )
    assert not any(unit["type"] == "sentence" and unit["text"].startswith("First. Second.") for unit in units)
    assert segmented["blocks"][-1]["type"] == "preformatted"
    assert segmented["blocks"][-1]["text"] == "First. Second.\n"
    assert "sentences" not in segmented["blocks"][-1]
    block_units = list(iter_text_units(segmented, granularity="block"))
    assert any(unit["id"] == "b1.i1" and unit["text"] == "First finding. Second finding." for unit in block_units)


@pytest.mark.skipif(importlib.util.find_spec("sentencex") is None, reason="SentenceX optional extra is not installed")
def test_sentence_granularity_keeps_technical_fragments_unsegmented():
    document = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "list",
                    "items": [
                        {"blocks": [{"type": "text", "content": ["CVE-2024-1234"]}]},
                        {"blocks": [{"type": "text", "content": ["Version 1.2.3"]}]},
                    ],
                }
            ]
        }
    )
    units = list(iter_text_units(document, granularity="sentence"))
    assert [(unit["type"], unit["segmented"], unit["text"]) for unit in units] == [
        ("list_item", False, "CVE-2024-1234"),
        ("list_item", False, "Version 1.2.3"),
    ]


@pytest.mark.skipif(importlib.util.find_spec("sentencex") is None, reason="SentenceX optional extra is not installed")
def test_inline_links_are_addressable_in_paragraph_list_quote_and_table():
    source = {
        "metadata": {"language": "en"},
        "blocks": [
            {
                "type": "text",
                "content": [
                    "See ",
                    {"type": "link", "href": "https://example.test/a", "content": ["report"]},
                    ". Next sentence.",
                ],
            },
            {
                "type": "list",
                "items": [
                    {
                        "blocks": [
                            {
                                "type": "text",
                                "content": [
                                    "Read ",
                                    {"type": "link", "href": "https://example.test/b", "content": ["guide"]},
                                    ". Then act.",
                                ],
                            }
                        ]
                    }
                ],
            },
            {
                "type": "quote",
                "blocks": [
                    {
                        "type": "text",
                        "content": [
                            "Quoted ",
                            {"type": "link", "href": "https://example.test/c", "content": ["source"]},
                            ".",
                        ],
                    }
                ],
            },
            {
                "type": "table",
                "rows": [
                    {
                        "cells": [
                            {
                                "header": False,
                                "blocks": [
                                    {
                                        "type": "text",
                                        "content": [
                                            {"type": "link", "href": "https://example.test/d", "content": ["cell link"]}
                                        ],
                                    }
                                ],
                            }
                        ]
                    }
                ],
            },
            {"type": "image", "src": "/thumb.png", "alt": "Report", "link_href": "https://example.test/e"},
            {
                "type": "text",
                "content": [
                    {
                        "type": "link",
                        "href": "https://example.test/f",
                        "content": ["First linked sentence. Second linked sentence."],
                    }
                ],
            },
        ],
    }
    document = structured_to_semantic_json(source, tokenizer=lambda value: value.split(), tokenizer_name="words-v1")
    links = list(iter_links(document))
    assert [link["href"] for link in links] == [
        "https://example.test/a",
        "https://example.test/b",
        "https://example.test/c",
        "https://example.test/d",
        "https://example.test/e",
        "https://example.test/f",
    ]
    assert links[0]["sentence_id"] == "b1.s1"
    assert links[1]["sentence_id"] == "b2.i1.s1"
    assert links[2]["parent_block_id"] == "b3"
    assert (links[3]["row"], links[3]["column"]) == (1, 1)
    assert links[4]["text"] == "Report"
    assert links[5]["sentence_ids"] == ["b6.s1", "b6.s2"]
    assert all(link["tokens"] > 0 for link in links)
    # Link labels remain in the parent text unit; iter_text_units does not
    # emit a second copy of each inline link label.
    text = [unit["text"] for unit in iter_text_units(document)]
    assert sum("report" in unit for unit in text) == 1


@pytest.mark.skipif(importlib.util.find_spec("sentencex") is None, reason="SentenceX optional extra is not installed")
def test_segmenting_complements_does_not_change_parent_hashes_and_filters_match_source_type():
    source = {
        "metadata": {"language": "en"},
        "blocks": [
            {"type": "list", "items": [{"blocks": [{"type": "text", "content": ["First item. Second item."]}]}]}
        ],
    }
    segmented = structured_to_semantic_json(source)
    unsegmented = structured_to_semantic_json(source, segment_sentences=False)
    assert segmented["document_hash"] == unsegmented["document_hash"]
    assert segmented["blocks"][0]["items"][0]["hash"] == unsegmented["blocks"][0]["items"][0]["hash"]
    with_tokens = structured_to_semantic_json(source, tokenizer=lambda value: value.split(), tokenizer_name="words-v1")
    sentence_units = list(iter_text_units(with_tokens, granularity="sentence", include={"list_item"}))
    assert [unit["id"] for unit in sentence_units] == ["b1.i1.s1", "b1.i1.s2"]
    assert all(unit["tokens"] > 0 for unit in sentence_units)
