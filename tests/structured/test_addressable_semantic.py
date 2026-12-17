from __future__ import annotations

import copy
import hashlib
import importlib.util
import json

import pytest

import domdown.structured.semantic as semantic_module
from domdown.structured import (
    get_block,
    get_sentence,
    html_to_semantic_json,
    iter_complements,
    iter_paragraphs,
    iter_sentences,
    structured_to_semantic_json,
)

requires_sentencex = pytest.mark.skipif(
    importlib.util.find_spec("sentencex") is None,
    reason="sentencex is an optional dependency",
)


def _narrative_doc(html: str, *, document_id: str | None = None):
    return html_to_semantic_json(
        f'<html lang="en">{html}</html>',
        segment_sentences=False,
        document_id=document_id,
    )


@requires_sentencex
def test_v5_ids_hashes_roles_and_document_identity_are_deterministic():
    html = "<h1>Title</h1><p>First sentence. Second sentence.</p>"
    first = html_to_semantic_json(f'<html lang="en">{html}</html>', document_id="article-1")
    second = html_to_semantic_json(f'<html lang="en">{html}</html>', document_id="article-1")
    assert first == second
    assert first["schema_version"] == 6
    assert first["document_id"] == "article-1"
    assert len(first["document_hash"]) == 64
    heading, paragraph = first["blocks"]
    assert (heading["id"], heading["position"], heading["role"]) == ("b1", 1, "context")
    assert (paragraph["id"], paragraph["position"], paragraph["role"]) == ("b2", 2, "narrative")
    assert [sentence["id"] for sentence in paragraph["sentences"]] == ["b2.s1", "b2.s2"]
    assert all(len(sentence["hash"]) == 64 for sentence in paragraph["sentences"])


def test_ids_are_assigned_after_filtering_and_headings_provide_section_context():
    document = _narrative_doc("<h1>Root</h1><h3>Skipped level</h3><p>Claim text.</p>")
    root, subsection, paragraph = document["blocks"]
    assert [block["id"] for block in document["blocks"]] == ["b1", "b2", "b3"]
    assert subsection["parent_section_id"] == root["id"]
    assert paragraph["section_id"] == subsection["id"]
    assert subsection["level"] == 3


def test_paragraph_and_sentence_hashes_use_plain_text_not_inline_markdown():
    source = {
        "metadata": {"language": "en"},
        "blocks": [
            {
                "type": "text",
                "content": ["Use ", {"type": "strong", "content": ["Unicode café"]}, "."],
            }
        ],
    }
    document = structured_to_semantic_json(source, segment_sentences=False, text_format="markdown")
    paragraph = document["blocks"][0]
    expected = hashlib.sha256("Use Unicode café.".encode("utf-8")).hexdigest()
    assert paragraph["hash"] == expected
    assert paragraph["text"] == "Use **Unicode café**."
    assert paragraph["content_hash"] != paragraph["hash"]


@requires_sentencex
def test_paragraph_hash_is_segmentation_independent_and_sentence_hashes_are_exact():
    source = {"metadata": {"language": "en"}, "blocks": [{"type": "text", "content": ["One. Two."]}]}
    unsegmented = structured_to_semantic_json(source, segment_sentences=False, document_id="d")
    segmented = structured_to_semantic_json(source, segment_sentences=True, document_id="d")
    assert unsegmented["blocks"][0]["hash"] == segmented["blocks"][0]["hash"]
    assert unsegmented["document_hash"] == segmented["document_hash"]
    assert [item["text"] for item in segmented["blocks"][0]["sentences"]] == ["One.", "Two."]
    assert segmented["blocks"][0]["sentences"][0]["hash"] == hashlib.sha256(b"One.").hexdigest()


def test_semantic_content_hash_distinguishes_links_with_identical_visible_text():
    def convert(url: str):
        return structured_to_semantic_json(
            {
                "blocks": [
                    {"type": "text", "content": ["See ", {"type": "link", "href": url, "content": ["report"]}, "."]}
                ]
            },
            segment_sentences=False,
            document_id="same-article",
        )

    a = convert("https://example.test/a")
    b = convert("https://example.test/b")
    assert a["blocks"][0]["hash"] == b["blocks"][0]["hash"]
    assert a["blocks"][0]["content_hash"] != b["blocks"][0]["content_hash"]
    assert a["document_hash"] != b["document_hash"]


@requires_sentencex
def test_identical_sentences_have_different_ids_and_same_text_hash():
    document = structured_to_semantic_json(
        {"metadata": {"language": "en"}, "blocks": [{"type": "text", "content": ["Again. Again."]}]},
        document_id="repeat",
    )
    sentences = document["blocks"][0]["sentences"]
    assert sentences[0]["id"] != sentences[1]["id"]
    assert sentences[0]["hash"] == sentences[1]["hash"]


def test_nested_complementary_content_is_addressable_but_not_narrative():
    document = _narrative_doc(
        "<h2>Section</h2><ul><li>Simple item</li><li><p>Nested paragraph.</p><ul><li>Child</li></ul></li></ul>"
    )
    list_block = document["blocks"][0]
    assert list_block["role"] == "complement"
    assert list_block["items"][0]["id"] == "b1.i1"
    assert list_block["items"][1]["id"] == "b1.i2"
    nested = list_block["items"][1]["blocks"][0]
    assert nested["id"] == "b1.i2.b1"
    assert nested["role"] == "complement"
    assert list(iter_paragraphs(document)) == []
    assert len(list(iter_paragraphs(document, role=None))) == 1
    assert get_block(document, "b1.i2.b1")["text"] == "Nested paragraph."


def test_complex_table_children_use_row_cell_block_paths():
    document = structured_to_semantic_json(
        {
            "blocks": [
                {
                    "type": "table",
                    "rows": [{"cells": [{"blocks": [{"type": "text", "content": ["cell prose"]}], "colspan": 2}]}],
                }
            ]
        },
        segment_sentences=False,
    )
    table = document["blocks"][0]
    assert table["variant"] == "complex"
    cell_paragraph = table["rows"][0]["cells"][0]["blocks"][0]
    assert cell_paragraph["id"] == "b1.r1.c1.b1"
    assert cell_paragraph["role"] == "complement"


def test_document_id_url_identity_preserves_query_parameters_and_fallback_is_content_based():
    by_url = structured_to_semantic_json(
        {"metadata": {"source": "https://example.test/a?id=1"}, "blocks": []},
        segment_sentences=False,
    )
    by_url_other = structured_to_semantic_json(
        {"metadata": {"source": "https://example.test/a?id=2"}, "blocks": []},
        segment_sentences=False,
    )
    no_url = structured_to_semantic_json({"blocks": []}, segment_sentences=False)
    assert by_url["identity_strategy"] == "source_url"
    assert by_url["document_id"] != by_url_other["document_id"]
    assert no_url["identity_strategy"] == "content_hash_fallback"
    assert len(no_url["document_id"]) == 68


def test_consumption_helpers_are_read_only_and_missing_lookups_return_none():
    document = {
        "blocks": [
            {"type": "heading", "id": "b1", "role": "context", "text": "Title"},
            {
                "type": "paragraph",
                "id": "b2",
                "role": "narrative",
                "sentences": [
                    {"id": "b2.s1", "text": "First."},
                    {"id": "b2.s2", "text": "Second."},
                ],
            },
            {"type": "preformatted", "id": "b3", "role": "complement", "text": "log"},
        ]
    }
    before = copy.deepcopy(document)
    paragraphs = list(iter_paragraphs(document))
    sentences = list(iter_sentences(document))
    complements = list(iter_complements(document))
    assert len(paragraphs) == 1 and len(sentences) == 2
    assert all(item["role"] == "complement" for item in complements)
    assert get_block(document, paragraphs[0]["id"]) is paragraphs[0]
    assert get_sentence(document, sentences[0]["id"]) is sentences[0]
    assert get_block(document, "missing") is None
    assert get_sentence(document, "missing.s1") is None
    assert document == before


def test_section_and_document_hash_change_when_document_order_changes():
    a = _narrative_doc("<h1>A</h1><p>One.</p><p>Two.</p>", document_id="fixed")
    b = _narrative_doc("<h1>A</h1><p>Two.</p><p>One.</p>", document_id="fixed")
    assert a["document_id"] == b["document_id"]
    assert a["document_hash"] != b["document_hash"]
    assert a["blocks"][1]["hash"] == b["blocks"][2]["hash"]
    assert a["blocks"][2]["hash"] == b["blocks"][1]["hash"]


def test_insertion_renumbers_later_ids_but_preserves_unchanged_content_hashes():
    before = _narrative_doc("<p>First.</p><p>Second.</p>", document_id="stable")
    after = _narrative_doc("<p>Inserted.</p><p>First.</p><p>Second.</p>", document_id="stable")
    assert before["blocks"][1]["id"] == "b2"
    assert after["blocks"][2]["id"] == "b3"
    assert before["blocks"][1]["hash"] == after["blocks"][2]["hash"]
    assert before["blocks"][1]["content_hash"] == after["blocks"][2]["content_hash"]
    assert before["document_hash"] != after["document_hash"]


def test_url_identity_stays_stable_across_revisions_while_document_hash_changes():
    def convert(text):
        return structured_to_semantic_json(
            {
                "metadata": {"canonical_url": "https://example.test/article"},
                "blocks": [{"type": "text", "content": [text]}],
            },
            segment_sentences=False,
        )

    first = convert("Original content.")
    revised = convert("Revised content.")
    assert first["document_id"] == revised["document_id"]
    assert first["document_hash"] != revised["document_hash"]


def test_author_metadata_participates_in_document_revision_hash():
    def convert(author):
        return structured_to_semantic_json(
            {
                "metadata": {"title": "Title", "author": [author]},
                "blocks": [{"type": "text", "content": ["Same text."]}],
            },
            document_id="stable-article",
            segment_sentences=False,
        )

    assert convert("Author A")["document_hash"] != convert("Author B")["document_hash"]


def test_projection_does_not_mutate_the_high_fidelity_structured_input():
    source = {
        "metadata": {"title": "Title", "language": "en"},
        "blocks": [
            {
                "type": "text",
                "content": [
                    "A paragraph with ",
                    {"type": "link", "href": "https://example.test", "content": ["a link"]},
                    ".",
                ],
            }
        ],
    }
    before = copy.deepcopy(source)
    structured_to_semantic_json(source, segment_sentences=False)
    assert source == before


def test_code_indentation_is_part_of_block_hash_and_original_text_is_retained():
    a = _narrative_doc("<pre>if True:\n    pass\n</pre>", document_id="fixed")
    b = _narrative_doc("<pre>if True:\n  pass\n</pre>", document_id="fixed")
    assert a["blocks"][0]["text"] == "if True:\n    pass\n"
    assert a["blocks"][0]["hash"] != b["blocks"][0]["hash"]


def test_empty_document_serializes_and_ids_are_unique_with_json_roundtrip():
    document = _narrative_doc("", document_id="empty")
    encoded = json.dumps(document, sort_keys=True)
    assert json.loads(encoded) == document
    assert document["blocks"] == []
    assert (
        document["document_hash"]
        == hashlib.sha256(
            json.dumps(
                {"hashing_version": 1, "metadata": {"language": "en"}, "blocks": []},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
    )


def test_reading_time_capsule_is_complementary_and_not_sent_to_sentencex(monkeypatch):
    calls = []

    def fake_ranges(*args, **kwargs):
        calls.append(args[0])
        return []

    monkeypatch.setattr(semantic_module, "ensure_sentencex_available", lambda: None)
    monkeypatch.setattr(semantic_module, "sentence_ranges", fake_ranges)
    html = (
        '<html lang="en"><body><main><article>'
        "<p><span>14 min read</span><span>"
        '<a href="/topic">Topic</a></span></p>'
        "<p>Article body.</p>"
        "</article></main></body></html>"
    )
    document = html_to_semantic_json(html, segment_sentences=True, text_format="markdown")
    metadata, narrative = document["blocks"]
    assert metadata["role"] == "complement"
    assert metadata["text"] == "14 min read[Topic](/topic)"
    assert "sentences" not in metadata
    assert narrative["role"] == "narrative"
    assert calls == ["Article body."]
    assert list(iter_paragraphs(document)) == [narrative]
    assert list(iter_complements(document)) == [metadata]
