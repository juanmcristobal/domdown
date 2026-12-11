from __future__ import annotations

import json
from dataclasses import fields

import domdown.tools as tools
from domdown import DomdownOptions, ExtractionCriteria, HtmlToMarkdownPipeline

HTML = """<html><head><title>Example</title></head><body><nav>Menu</nav><article id="story" class="post"><h1>Title</h1><p>First paragraph.</p><p>Second paragraph with enough detail.</p><aside>Promotion</aside></article></body></html>"""


def test_run_matches_public_pipeline_and_returns_serializable_trace() -> None:
    options = DomdownOptions(emit_frontmatter=False)
    expected = HtmlToMarkdownPipeline(options).run(HTML)
    result = tools.run(HTML, options=options)
    assert result["ok"] is True
    assert result["markdown"] == expected.markdown
    assert result["criteria"]["include"] == list(expected.criteria.include)
    assert result["replay"]["retained_node_count"] == len(expected.criteria.retained_node_ids)
    assert result["trace"] == expected.trace.to_dict()
    json.dumps(result)


def test_run_response_controls_do_not_change_extraction_and_identify_truncation() -> None:
    full = tools.run(HTML, options={"emit_frontmatter": False})
    bounded = tools.run(HTML, options={"emit_frontmatter": False}, max_markdown_length=8, include_trace=False)
    assert bounded["markdown"] == full["markdown"][:8]
    assert bounded["markdown_sha256"] == full["markdown_sha256"]
    assert bounded["markdown_length"] == full["markdown_length"]
    assert bounded["markdown_truncated"] is True
    assert bounded["trace_omitted"] is True
    assert "trace" not in bounded


def test_tool_run_disables_external_fetches_by_default_but_allows_explicit_opt_in(monkeypatch) -> None:
    import domdown.stages.prepare as prepare

    calls = []
    monkeypatch.setattr(prepare, "_fetch_release_assets", lambda url: calls.append(url) or "<ul></ul>")
    release_html = """<html><head><meta property="og:site_name" content="GitHub"><link rel="canonical" href="https://github.com/acme/project/releases/tag/v1"></head><body><main><div data-pjax="true" data-test-selector="body-content"><div class="markdown-body"><include-fragment src="/acme/project/releases/expanded_assets/v1"></include-fragment></div></div></main></body></html>"""
    tools.run(release_html, options={"emit_frontmatter": False})
    assert calls == []
    tools.run(release_html, options={"emit_frontmatter": False, "allow_external_fetches": True})
    assert calls == ["https://github.com/acme/project/releases/expanded_assets/v1"]


def test_discovery_criteria_can_be_replayed() -> None:
    options = DomdownOptions(emit_frontmatter=False)
    discovered = tools.run(HTML, options=options)
    replayed = tools.run(HTML, options=options, criteria=discovered["criteria"])
    assert replayed["ok"] is True
    assert replayed["markdown"] == discovered["markdown"]


def test_invalid_criteria_and_invalid_options_are_explicit() -> None:
    invalid = tools.run(HTML, criteria={"schema_version": 1, "unknown": True})
    invalid_options = tools.run(HTML, options={"unknown": True})
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "invalid_argument"
    assert "criteria.unknown" in invalid["error"]["message"]
    assert "Allowed fields" in invalid["error"]["message"]
    assert invalid_options["ok"] is False
    assert "options.unknown" in invalid_options["error"]["message"]
    assert "emit_markdown" in tools.run(HTML, options={"emit_markdown": True})["error"]["message"]


def test_options_type_errors_include_field_path() -> None:
    result = tools.run(HTML, options={"emit_frontmatter": "false"})
    assert result["ok"] is False
    assert "options.emit_frontmatter" in result["error"]["message"]


def test_serialized_criteria_missing_version_is_actionable() -> None:
    result = tools.run(HTML, criteria={"include": ["article"]})
    assert result["ok"] is False
    assert "criteria.schema_version" in result["error"]["message"]


def test_empty_explicit_criteria_is_distinct_from_discovery() -> None:
    example = tools.criteria_schema()["serialization"]["example"]
    discovered = tools.run(HTML, options={"emit_frontmatter": False})
    explicit_empty = tools.run(HTML, options={"emit_frontmatter": False}, criteria=example)
    assert discovered["ok"] and explicit_empty["ok"]
    assert explicit_empty["trace"]["mode"] == "selector_apply"
    assert any("Explicit include selectors matched no elements" in warning for warning in explicit_empty["warnings"])


def test_criteria_schema_matches_public_dataclass_fields() -> None:
    schema = tools.criteria_schema()
    assert set(schema["criteria"]["properties"]) == {field.name for field in fields(ExtractionCriteria)}
    assert set(schema["options"]["properties"]) == {field.name for field in fields(DomdownOptions)}
    assert schema["criteria"]["properties"]["shared_cleanup"]["enum"] == ["auto", "force", "off"]
    assert schema["criteria"]["properties"]["schema_version"]["const"] == 1
    serialized = schema["serialization"]["example"]
    assert ExtractionCriteria.from_json(serialized).include == ("#article-content",)
    assert serialized["schema_version"] == 1
    json.dumps(schema)


def test_dom_tree_enforces_depth_and_node_limits() -> None:
    result = tools.dom_tree(HTML, selector="#story", max_depth=1, max_nodes=2)
    assert result["ok"] is True
    assert result["node_count"] == 2
    assert result["truncated"] is True
    assert result["tree"]["children_truncated"] is True
    assert tools.dom_tree(HTML)["tree"]["tag"] == "html"
    branch = result["tree"]["omitted_children"][0]
    assert branch["selector"]
    assert tools.dom_query(HTML, branch["selector"])["ok"] is True
    assert tools.dom_tree(HTML, selector=branch["selector"])["ok"] is True
    assert tools.dom_tree(HTML, selector="[")["ok"] is False


def test_dom_tree_reports_paths_and_omitted_branches_for_progressive_exploration() -> None:
    result = tools.dom_tree(
        "<main><article id='one'><p>A</p></article><article id='two'><p>B</p></article></main>",
        selector="main",
        max_depth=0,
    )
    root = result["tree"]
    assert result["truncated"] is True
    assert root["omitted_children"][0]["selector"] == "#one"
    assert root["omitted_descendant_count"] == 4
    assert root["path"] and root["descendant_count"] >= 2
    continuation = root["continue_with"]
    assert continuation["tool"] == "dom_query"
    assert (
        tools.dom_query(
            "<main><article id='one'></article><article id='two'></article></main>",
            continuation["selector"],
            offset=continuation["offset"],
        )["ok"]
        is True
    )
    assert "max_depth" in result["truncation_reasons"]
    large = "<main>" + "".join(f"<article id='a{index}'><p>Text</p></article>" for index in range(80)) + "</main>"
    bounded = tools.dom_tree(large, selector="main", max_depth=3, max_nodes=500, max_response_chars=1000)
    assert len(json.dumps(bounded, ensure_ascii=False)) <= 1000
    assert bounded["truncated"] is True
    assert "max_response_chars" in bounded["truncation_reasons"]


def test_dom_query_selects_paginates_and_truncates() -> None:
    result = tools.dom_query(HTML, "p", limit=1, max_html_length=5, max_text_length=4)
    assert result["ok"] is True
    assert result["total_matches"] == 2
    assert result["truncated"] is True
    assert result["elements"][0]["html_truncated"] is True
    assert result["elements"][0]["text_truncated"] is True
    assert "nth-of-type" in result["elements"][0]["path"]
    assert tools.dom_query(HTML, "[")["ok"] is False
    bounded = tools.dom_query(
        "<main>" + "".join(f"<p>{i} {HTML}</p>" for i in range(10)) + "</main>", "p", limit=10, max_response_chars=1000
    )
    assert len(json.dumps(bounded, ensure_ascii=False)) <= 1000
    assert bounded["truncated"] is True


def test_malformed_html_uses_same_parser_and_json_results() -> None:
    malformed = "<article><p>unfinished"
    tree = tools.dom_tree(malformed)
    query = tools.dom_query(malformed, "p")
    assert tree["ok"] is True
    assert query["ok"] is True
    json.dumps(tree)
    json.dumps(query)


def test_tool_call_schemas_cover_exactly_nine_tools() -> None:
    assert [item["name"] for item in tools.TOOLS] == [
        "run",
        "criteria_schema",
        "dom_tree",
        "dom_query",
        "criteria_match",
        "batch_run",
        "compare",
        "dom_text_map",
        "discover",
    ]
    json.dumps(tools.TOOLS)


def test_public_package_api_remains_compatible() -> None:
    import domdown

    assert (
        domdown.html_to_markdown(HTML, DomdownOptions(emit_frontmatter=False))
        == HtmlToMarkdownPipeline(DomdownOptions(emit_frontmatter=False)).run(HTML).document
    )


def test_modified_discovered_selector_is_applied_as_explicit_criteria() -> None:
    discovered = tools.run(HTML, options={"emit_frontmatter": False})
    criteria = ExtractionCriteria.from_json(discovered["criteria"])
    edited = ExtractionCriteria(include=("#story",), exclude=("aside",))
    result = tools.run(HTML, options={"emit_frontmatter": False}, criteria=edited)
    assert result["ok"] is True
    assert "Promotion" not in result["markdown"]
    assert criteria.generated is False


def test_criteria_match_reports_original_dom_matches_overlap_and_pipeline_separately() -> None:
    criteria = {
        "schema_version": 1,
        "include": ["article", "#story"],
        "exclude": ["aside"],
        "unwrap": [".wrapper"],
        "include_fallback": [],
    }
    result = tools.criteria_match([{"id": "one", "html": HTML}], criteria)
    assert result["ok"] is True
    original = result["documents"][0]["original_dom"]
    assert [entry["match_count"] for entry in original["selectors"]] == [1, 1, 1, 0]
    assert original["overlaps"][0]["same_node_pairs"] == 1
    assert original["overlaps"][0]["relation"] == "same_nodes"
    assert result["documents"][0]["pipeline"]["ok"] is True
    assert result["documents"][0]["pipeline"]["trace_omitted"] is True
    assert result["documents"][0]["pipeline"]["effects"]
    detailed = tools.criteria_match([{"id": "one", "html": HTML}], criteria, include_pipeline_trace=True)
    assert detailed["documents"][0]["pipeline"]["trace"]["decisions"]
    assert "static selector evidence" in result["match_semantics"]
    json.dumps(result)


def test_criteria_match_handles_multiple_documents_missing_and_invalid_selectors() -> None:
    criteria = {"schema_version": 1, "include": ["article"], "exclude": [".ad"], "unwrap": []}
    docs = [{"id": "a", "html": "<article>A</article>"}, {"id": "b", "html": "<main>B</main>"}]
    result = tools.criteria_match(docs, criteria, include_pipeline_effects=False)
    assert result["documents"][1]["original_dom"]["selectors"][0]["no_matches"] is True
    assert result["selector_summary"][0]["documents_with_matches"] == 1
    bad = tools.criteria_match(docs, {"schema_version": 1, "include": ["["], "exclude": [], "unwrap": []})
    assert bad["ok"] is False


def test_criteria_match_response_cap_marks_omitted_evidence() -> None:
    html = "<main>" + "".join(f"<article><p>Paragraph {index}</p></article>" for index in range(30)) + "</main>"
    result = tools.criteria_match(
        [{"id": "one", "html": html}],
        {"schema_version": 1, "include": ["article", "p"], "exclude": [], "unwrap": []},
        sample_limit=20,
        max_response_chars=1000,
    )
    assert len(json.dumps(result, ensure_ascii=False)) <= 1000
    assert result["truncated"] is True


def test_batch_run_matches_individual_calls_and_isolates_errors() -> None:
    docs = [{"id": "a", "html": HTML}, {"id": "bad", "html": 12}, {"id": "b", "html": "<article><h1>B</h1></article>"}]
    batch = tools.batch_run(docs, options={"emit_frontmatter": False})
    assert batch["summary"] == {"documents": 3, "processed": 2, "errors": 1, "warnings": 0, "compact": False}
    assert batch["results"][0]["markdown"] == tools.run(HTML, options={"emit_frontmatter": False})["markdown"]
    assert batch["results"][1]["ok"] is False
    assert batch["results"][2]["ok"] is True
    json.dumps(batch)


def test_batch_run_requires_unique_document_ids_and_keeps_error_id_json_safe() -> None:
    result = tools.batch_run(
        [{"id": "same", "html": HTML}, {"id": "same", "html": HTML}, {"id": 5, "html": HTML}], compact=True
    )
    assert result["results"][0]["ok"] is True
    assert result["results"][1]["error"]["code"] == "invalid_document"
    assert result["results"][2]["id"] == "2"
    json.dumps(result)


def test_batch_run_shared_criteria_individual_base_urls_compact_and_deterministic() -> None:
    docs = [
        {"id": "a", "html": "<article><a href='/x'>X</a></article>", "base_url": "https://a.example/"},
        {"id": "b", "html": "<article><a href='/x'>X</a></article>", "base_url": "https://b.example/"},
    ]
    criteria = {"schema_version": 1, "include": ["article"], "exclude": [], "unwrap": []}
    full = tools.batch_run(docs, options={"emit_frontmatter": False}, criteria=criteria)
    compact = tools.batch_run(docs, options={"emit_frontmatter": False}, criteria=criteria, compact=True)
    again = tools.batch_run(docs, options={"emit_frontmatter": False}, criteria=criteria)
    assert "https://a.example/x" in full["results"][0]["markdown"]
    assert full["results"][0]["markdown_sha256"] == again["results"][0]["markdown_sha256"]
    assert "markdown" not in compact["results"][0] and "trace" not in compact["results"][0]
    for key in (
        "id",
        "ok",
        "criteria",
        "html_sha256",
        "markdown_sha256",
        "markdown_length",
        "structure",
        "warnings",
        "decision_summary",
        "decision_summary_truncated",
        "omitted_decisions",
    ):
        assert compact["results"][0][key] == full["results"][0][key]
    assert compact["results"][0]["structure"]["unique_link_destinations"] == 1


def test_compare_identical_markdown_hashes_and_empty_differences() -> None:
    result = tools.compare({"markdown": "# A\n\nBody"}, {"markdown": "# A\n\nBody"})
    assert result["markdown_identical"] is True
    assert result["details"]["headings"]["common_count"] == 1
    assert result["details"]["headings"]["only_in_baseline"] == []


def test_compare_finds_content_changes_with_equal_structural_counts() -> None:
    result = tools.compare({"markdown": "# A\n\nAlpha paragraph."}, {"markdown": "# A\n\nBravo paragraph."})
    assert result["markdown_identical"] is False
    assert result["counts"]["baseline"] == result["counts"]["candidate"]
    assert result["details"]["text"]["modified"][0]["baseline_value"] == "Alpha paragraph."
    assert result["details"]["text"]["modified"][0]["candidate_value"] == "Bravo paragraph."


def test_compare_reports_link_occurrences_destinations_and_other_structures() -> None:
    left = {
        "markdown": "# Old\n\n[Old](https://a) [Same](https://a)\n\n![Old alt](old.png)\n\n| A |\n|---|\n| x |\n\n```py\nx=1\n```",
        "criteria": {"include": ["main"]},
        "warnings": ["old"],
    }
    right = {
        "markdown": "# New\n\n[Text](https://a) [New](https://b)\n\n![New alt](new.png)\n\n| A |\n|---|\n| y |\n\n```py\nx=2\n```",
        "criteria": {"include": ["article"]},
        "warnings": [],
    }
    result = tools.compare(left, right)
    assert result["links"]["baseline_occurrences"] == 2
    assert result["links"]["baseline_unique_destinations"] == 1
    assert result["details"]["headings"]["only_in_baseline"] == [{"level": 1, "text": "Old"}]
    assert result["details"]["headings"]["only_in_candidate"] == [{"level": 1, "text": "New"}]
    assert result["details"]["links"]["modified_text"][0]["baseline_value"] == "Old"
    assert result["details"]["links"]["modified_text"][0]["candidate_value"] == "Text"
    assert result["details"]["links"]["only_in_candidate"][0]["destination"] == "https://b"
    assert result["details"]["link_destinations"]["only_in_candidate"] == ["https://b"]
    assert result["details"]["images"]["only_in_baseline"]
    assert result["details"]["tables"]["only_in_baseline"]
    assert result["details"]["code_blocks"]["only_in_baseline"]
    assert result["details"]["criteria"]["different"] is True
    assert result["details"]["warnings"]["only_in_baseline"] == ["old"]
    reversed_result = tools.compare(right, left)
    assert reversed_result["details"]["headings"]["only_in_baseline"] == [{"level": 1, "text": "New"}]
    assert reversed_result["details"]["headings"]["only_in_candidate"] == [{"level": 1, "text": "Old"}]


def test_compare_truncates_difference_list_explicitly() -> None:
    result = tools.compare({"markdown": "A\n\nB\n\nC"}, {"markdown": "X\n\nY\n\nZ"}, max_differences=1)
    assert result["truncated"] is True
    assert result["details_omitted"] > 0
    assert result["details_returned_limit"] == 1


def test_compare_hard_response_limit_keeps_counts_and_marks_omitted_details() -> None:
    before = {"markdown": "\n\n".join(f"# Heading {index}\n\nText {index}" for index in range(40))}
    after = {"markdown": "\n\n".join(f"# Candidate {index}\n\nOther {index}" for index in range(40))}
    result = tools.compare(before, after, max_response_chars=3000)
    assert len(json.dumps(result, ensure_ascii=False)) <= 3000
    assert result["truncated"] is True
    assert result["response_truncated"] is True
    assert result["details_omitted"] > 0
    assert result["counts"]["baseline"]["headings"] == 40


def test_compare_identifiers_and_direction_for_lost_heading_and_criteria() -> None:
    baseline = {
        "id": "baseline_1",
        "markdown": "# Article title\n\nBody",
        "criteria": {"include": ["main"]},
        "warnings": ["warn"],
    }
    candidate = {"id": "candidate_1", "markdown": "Body changed", "criteria": {"include": ["article"]}, "warnings": []}
    result = tools.compare(baseline, candidate)
    assert result["extractions"]["baseline_id"] == "baseline_1"
    assert result["extractions"]["candidate_id"] == "candidate_1"
    assert result["details"]["headings"]["only_in_baseline"] == [{"level": 1, "text": "Article title"}]
    assert result["details"]["headings"]["only_in_candidate"] == []
    assert result["details"]["criteria"]["baseline"] == baseline["criteria"]
    assert result["details"]["criteria"]["candidate"] == candidate["criteria"]
    rejected = tools.compare({"markdown": "cut", "markdown_truncated": True}, {"markdown": "full"})
    assert rejected["ok"] is False and "increase batch_run.max_markdown_length" in rejected["error"]["message"]


def test_tool_schemas_match_signatures_and_have_json_response_controls() -> None:
    import inspect

    functions = {
        name: getattr(tools, name)
        for name in (
            "run",
            "criteria_schema",
            "dom_tree",
            "dom_query",
            "criteria_match",
            "batch_run",
            "compare",
            "dom_text_map",
            "discover",
        )
    }
    assert [item["name"] for item in tools.TOOLS] == list(functions)
    for tool in tools.TOOLS:
        expected = set(inspect.signature(functions[tool["name"]]).parameters)
        actual = set(tool["parameters"]["properties"])
        assert actual == expected
        required = {
            name
            for name, parameter in inspect.signature(functions[tool["name"]]).parameters.items()
            if parameter.default is inspect.Parameter.empty
        }
        assert set(tool["parameters"].get("required", [])) == required
    assert "emit_markdown" not in tools.TOOLS[0]["parameters"]["properties"]["options"]["properties"]
    assert "max_response_chars" in tools.TOOLS[2]["parameters"]["properties"]
    assert "compact" in next(tool for tool in tools.TOOLS if tool["name"] == "compare")["parameters"]["properties"]
    json.dumps(tools.TOOLS)


def test_dom_text_map_reports_nested_direct_and_descendant_text_with_samples() -> None:
    html = "<main id='story'>  Start <article><h1>Title</h1><p>First <em>important</em> paragraph.</p><p>Last paragraph.</p></article> End </main>"
    result = tools.dom_text_map(html, selector="#story", min_text_chars=0, sample_chars=12, include_metrics=True)
    assert result["ok"] is True
    main = next(region for region in result["regions"] if region["id"] == "story")
    article = next(region for region in result["regions"] if region["tag"] == "article")
    assert main["direct_text_chars"] == len("Start End")
    assert main["descendant_text_chars"] > 0
    assert main["text_start"] == "Start Title "
    assert main["text_truncated"] is True
    assert article["text_end"].endswith("paragraph.")
    assert article["selector"].startswith("#story > article")
    assert tools.dom_query(html, article["selector"])["total_matches"] == 1
    assert tools.dom_tree(html, selector=article["selector"])["ok"] is True


def test_dom_text_map_short_samples_normalize_space_without_duplication() -> None:
    result = tools.dom_text_map("<p>  Hello\n <b>world</b>! </p>", min_text_chars=0, sample_chars=50)
    paragraph = next(region for region in result["regions"] if region["tag"] == "p")
    assert paragraph["text_start"] == "Hello world!"
    assert paragraph["text_end"] == ""
    assert paragraph["text_truncated"] is False


def test_dom_text_map_search_spanning_inline_text_returns_smallest_node_and_ancestors() -> None:
    html = "<article><p>Ready <strong>to</strong> deploy? Browse <a href='/docs'>docs</a>.</p></article>"
    result = tools.dom_text_map(html, text="Ready to deploy?", min_text_chars=0)
    assert len(result["text_matches"]) == 1
    match = result["text_matches"][0]
    assert match["selector"].endswith("p")
    assert match["context_before"] == ""
    assert match["context_after"].startswith(" Browse docs.")
    assert match["ancestors"][0]["tag"] == "article"


def test_dom_text_map_handles_multiple_documents_and_global_truncation() -> None:
    docs = [
        {"id": "one", "html": "<nav><a>Navigate here</a></nav><p>Editorial text.</p>"},
        {"id": "two", "html": "<footer>Footer words.</footer>"},
    ]
    result = tools.dom_text_map(docs, min_text_chars=0, text="words", max_response_chars=1000)
    assert result["ok"] is True
    assert [item["id"] for item in result["documents"]] == ["one", "two"]
    assert result["truncated"] is True
    assert result["omitted_regions"] > 0
    assert tools.dom_text_map("", min_text_chars=0)["ok"] is True
    assert tools.dom_text_map("<article><p>broken", min_text_chars=0)["ok"] is True
    assert tools.dom_text_map("<p>x</p>", selector="[")["ok"] is False


def test_discover_exposes_native_pipeline_criteria_decisions_and_metrics() -> None:
    result = tools.discover(HTML, options={"emit_frontmatter": False})
    baseline = tools.run(HTML, options={"emit_frontmatter": False})
    assert result["ok"] is True
    assert result["criteria"] == baseline["criteria"]
    assert result["selected_root"] == baseline["trace"]["selected_root"]
    assert result["decisions"] == baseline["trace"]["decisions"]
    assert result["candidate_count"] > 0
    assert result["candidate_information"].startswith("Candidates and rank components")
    assert result["selected_root_selector"]
    assert result["selected_root_selector"]
    assert "markdown" not in result
    assert json.dumps(result)


def test_discover_schema_matches_api_and_caps_decision_rows() -> None:
    schema = next(tool for tool in tools.TOOLS if tool["name"] == "discover")
    assert set(schema["parameters"]["properties"]) == {
        "html",
        "options",
        "max_response_chars",
        "max_candidates",
        "include_full_criteria",
    }
    bounded = tools.discover(HTML, max_response_chars=1050)
    assert bounded["ok"] is True
    assert bounded["truncated"] is True
    assert bounded["truncated"] is True
    assert bounded["candidates_omitted"] + bounded["omitted_decisions"] > 0


def test_text_map_uses_block_boundaries_excludes_non_text_and_contexts_match_in_container() -> None:
    html = "<body><main id='x'>Before <b>inline</b><p>Ready to <em>deploy?</em></p><script>noise</script> After</main></body>"
    result = tools.dom_text_map(html, selector="#x", text="deploy?", min_text_chars=0, sample_chars=20)
    region = next(item for item in result["regions"] if item["id"] == "x")
    assert region["text_start"].startswith("Before ")
    assert "noise" not in region["text_start"] + region["text_end"]
    match = result["text_matches"][0]
    assert match["context_selector"] == "#x"
    assert "Ready to" in match["context_before"]
    assert match["context_after"].endswith("After")
    measured = tools.dom_text_map(html, selector="#x", min_text_chars=0, include_metrics=True)
    main = next(item for item in measured["regions"] if item["id"] == "x")
    assert main["direct_text_chars"] + main["descendant_text_chars"] == main["text_chars"]


def test_discover_uses_native_candidate_evidence_and_selectors_reusable() -> None:
    result = tools.discover(HTML)
    assert result["ok"]
    assert result["selected_root_selector"]
    candidate = result["candidates"][0]
    assert tools.dom_query(HTML, candidate["selector"], limit=1)["total_matches"] >= 1
    assert result["replay"]["retained_node_count"] > 0
    assert all("retained_node_ids" not in str(item) for item in (result["criteria"], result["replay"]))


def test_compact_batch_global_limit_preserves_hashes_when_full_results_are_trimmed() -> None:
    documents = [{"id": str(i), "html": HTML * 5} for i in range(3)]
    full = tools.batch_run(documents, max_response_chars=4000)
    compact = tools.batch_run(documents, compact=True, max_response_chars=4000)
    assert full["ok"] and compact["ok"]
    assert len(json.dumps(full)) <= 4000
    assert len(json.dumps(compact)) <= 4000
    for full_row, compact_row in zip(full["results"], compact["results"]):
        assert full_row["markdown_sha256"] == compact_row["markdown_sha256"]
    assert full["response_truncated"]


def test_heading_level_change_is_explicitly_a_modified_heading() -> None:
    result = tools.compare({"id": "b", "markdown": "# Same"}, {"id": "c", "markdown": "## Same"})
    assert result["details"]["headings"]["modified"] == [
        {"baseline": {"level": 1, "text": "Same"}, "candidate": {"level": 2, "text": "Same"}}
    ]
