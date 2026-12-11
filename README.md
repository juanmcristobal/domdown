# domdown

![domdown banner](assets/domdown-banner.jpg)

`domdown` turns article-like web pages into clean, structured Markdown.

It is built for pages where the shape matters: long-form posts, research writeups, technical blogs, security reports, and other content-heavy pages that need to become readable Markdown without losing useful structure.

## What it does

`domdown` takes care of the full HTML-to-Markdown pipeline:

- Parses messy web HTML
- Selects the main article content
- Removes navigation, promo blocks, and other chrome
- Extracts metadata
- Preserves images, tables, code blocks, links, and lists
- Optionally emits YAML frontmatter
- Renders the final Markdown document

The result is Markdown that is ready to read, reuse, archive, or feed into another model.

## Why it exists

Most pages are not written like clean documents. They mix article content with menus, banners, share widgets, related links, and other page furniture.

`domdown` is designed for cases where you want the content to stay faithful to the original page while still producing a clean Markdown output that is easy to consume downstream.

## Example

```python
from domdown import DomdownOptions, html_to_markdown

html = """
<html>
  <head>
    <title>Credential theft campaign expands</title>
    <meta name="description" content="A concise security article." />
    <link rel="canonical" href="https://example.com/research/campaign" />
  </head>
  <body>
    <nav>Home Pricing Docs</nav>
    <article>
      <h1>Credential theft campaign expands</h1>
      <p>Researchers observed a new wave of phishing infrastructure.</p>
      <figure>
        <img src="/images/chart.png" alt="Campaign infrastructure chart" />
        <figcaption>Campaign infrastructure by week.</figcaption>
      </figure>
      <ul>
        <li>Windows targets increased.</li>
        <li>Linux staging remained stable.</li>
      </ul>
    </article>
  </body>
</html>
"""

markdown = html_to_markdown(
    html,
    DomdownOptions(
        base_url="https://example.com/research/campaign",
    ),
)

print(markdown)
```

Output:

```markdown
---
title: Credential theft campaign expands
source: "https://example.com/research/campaign"
domdown_version: 0.3.10
description: A concise security article.
---
# Credential theft campaign expands

Researchers observed a new wave of phishing infrastructure.

![Campaign infrastructure chart](https://example.com/images/chart.png)

Campaign infrastructure by week.

- Windows targets increased.
- Linux staging remained stable.
```

## What it preserves

`domdown` is optimized for article-style pages where useful structure should survive the conversion:

- Titles and headings
- Visible author and publication metadata
- Canonical URLs and source references
- Images and captions
- Tables and code blocks
- Inline links and emphasized text
- Lists, quotes, and other document structure

## Using domdown

### Client usage

Use `html_to_markdown()` when you only need the final Markdown document as a string.

```python
from domdown import DomdownOptions, html_to_markdown

markdown = html_to_markdown(
    html,
    DomdownOptions(
        base_url="https://example.com/post",
        emit_frontmatter=False,
    ),
)
```

When `emit_frontmatter=True` or left at the default, the returned string includes YAML frontmatter followed by the Markdown body.

### API usage

Use `HtmlToMarkdownPipeline` when you want structured output.

```python
from domdown import DomdownOptions, HtmlToMarkdownPipeline

pipeline = HtmlToMarkdownPipeline(
    DomdownOptions(base_url="https://example.com/post")
)
result = pipeline.run(html)

print(result.document)
print(result.markdown)
print(result.cleaned_html)
print(result.frontmatter)
print(result.warnings)
```

`HtmlToMarkdownResult` exposes:

| Field | Type | Description |
| --- | --- | --- |
| `markdown` | `str` | Markdown rendered from the selected content. |
| `cleaned_html` | `str \| None` | HTML after parsing, selection, cleaning, and preservation. |
| `metadata` | `HtmlMetadata \| None` | Normalized metadata extracted from the source HTML. |
| `frontmatter` | `str \| None` | YAML frontmatter when enabled. |
| `document` | `str \| None` | Final document string, including frontmatter when enabled. |
| `warnings` | `tuple[str, ...]` | Non-fatal pipeline warnings. |

`HtmlMetadata` exposes:

| Field | Type |
| --- | --- |
| `title` | `str \| None` |
| `site_name` | `str \| None` |
| `source` | `str \| None` |
| `author` | `tuple[str, ...]` |
| `published` | `str \| None` |
| `created` | `str \| None` |
| `description` | `str \| None` |
| `tags` | `tuple[str, ...]` |
| `language` | `str \| None` |
| `canonical_url` | `str \| None` |
| `image` | `str \| None` |

## Discover and apply extraction criteria

`HtmlToMarkdownPipeline.run()` returns Markdown together with an extraction
criterion and a trace of selection and cleanup decisions:

```python
from domdown import DomdownOptions, ExtractionCriteria, HtmlToMarkdownPipeline

pipeline = HtmlToMarkdownPipeline(DomdownOptions(emit_frontmatter=False))
discovered = pipeline.run(html)

print(discovered.markdown)
print(discovered.criteria.to_json())
print(discovered.trace.to_dict())

criteria = ExtractionCriteria.from_json(discovered.criteria.to_json())
replayed = pipeline.run(html, criteria=criteria)
assert replayed.markdown == discovered.markdown
```

Criteria JSON uses schema version 1 and supports `include`, `exclude`, and
`unwrap` CSS selector arrays plus optional `drop_text` regular expressions.
When no explicit criteria are passed, the
pipeline first checks the built-in `SITE_CRITERIA` registry. A matching rule
uses the same selector Apply engine and appears as `criteria_source="site"` in
the trace; unmatched documents use automatic Discover and report
`criteria_source="discover"`. Explicit criteria take precedence and report
`criteria_source="explicit"`.

The pipeline has three operation modes:

- **Discover** (`run(html)`): automatic root selection, cleanup heuristics, and
  generic document processing. Known sites first resolve a declarative rule
  from `SITE_CRITERIA` and execute it through Apply.
- **Exact replay** (`run(html, criteria=discovered.criteria)`): reuses recorded
  node references from the same HTML and DomDown version. It reproduces the
  discovered extraction, including generic preparation steps.
- **Selector apply** (`run(html, criteria=manual_criteria)`): applies portable
  selectors to the supplied document through the same Apply engine. Shared
  cleanup applies to article-shaped roots. Preparation can normalize embedded
  source content before selection, independently of the criteria source.

`SITE_CRITERIA` contains declarative rules for all 17 supported sites:
Wikipedia, The Register, BleepingComputer, SecurityWeek, Security Affairs,
CyberScoop, Censys, Dark Reading, Wiz, Railway, Cybersecurity News, DailySecu,
GBHackers, The Hacker News, arXiv, Medium, and GitHub. Rules can have multiple
ordered `match` variants (for example, GitHub blob, issue, release, and
security pages). A rule's extraction operations remain limited to `include`,
`exclude`, `unwrap`, and `drop_text`; `match` identifies which portable rule
applies to a document.

GitHub document preparation reconstructs embedded `rawLines` and expands the
release-assets fragment before Apply selects content. This is document
normalization, not site-specific extraction. Release assets remain an external
dependency: replay refetches the fragment and is only reproducible while the
remote response remains available and unchanged. Medium rules can also match
custom publication domains when the document advertises `og:site_name=Medium`.
All site selection and cleanup is performed by Apply; unknown sites use
automatic Discover. The generic adapter plugin API remains available for
applications that supply their own adapters, but Domdown has no built-in
site-specific extraction adapters.

Selector Apply uses `include`, `exclude`, `unwrap`, and optional `drop_text` to
choose and shape the content. Site rules use the same Apply engine as explicit
criteria. A selected `article` or `main`, or a root with at least 50 words, one
heading, and two paragraphs, receives `DomdownOptions.remove_selectors` (or the
default removal selectors) and shared cleanup heuristics. Explicit selectors
can select different roots on other documents. Set `shared_cleanup="force"` to
run shared cleanup on an alternate selected root, or `"off"` to suppress it.
The default `"auto"` enables cleanup for article-shaped selections.

Generated criteria also carry document-specific
node references so they can replay the exact nodes retained by the automatic
pipeline, including adapter and heuristic removals. Those references apply to
the same parsed HTML and DomDown version; they are not portable page selectors.
Editing a selector invalidates the recorded replay and switches to explicit
replace semantics.

Manually authored criteria replace automatic root selection. Article-shaped
selected content goes through the standard cleanup and adapter processing:

```python
criteria = ExtractionCriteria(
    include=("article.main-content",),
    exclude=(".ads", ".newsletter"),
    unwrap=(".content-wrapper",),
)
result = pipeline.run(html, criteria=criteria)
```

`include` must match at least one element. Invalid selectors and unmatched
includes raise `CriteriaError`; unmatched exclusions are allowed. An exclusion
matching an included root produces empty content. `unwrap` cannot target the
included root. Parsing, URL preparation, semantic conversion, rendering, and
frontmatter remain on the existing pipeline.

For pages with more than one layout, `include_fallback` tries selectors in
order and uses the first whose matched content reaches `min_words` (50 by
default). Candidates are exclusive; they are not combined. If none reaches the
threshold, Domdown uses the matched candidate with the most words. The original
`include` array keeps its union behavior.

`drop_text` accepts regular expressions matched against complete, stripped
`NavigableString` nodes. This lets criteria remove standalone labels or
placeholders that CSS cannot target while preserving those phrases inside
ordinary prose. The built-in cleanup also removes standalone numbered markers
such as `placeholder(#1)`. Cleanup detects a compact table of contents only
when it is immediately after the first heading and consists of at least three
in-page anchor links.

Discover and exact replay report a `Possible empty shell` warning when an HTML
source is at least 512 characters and the extraction contains fewer than 10
words. Selector Apply reports the warning whenever an include matches but the
rendered result contains fewer than 10 words, and reports the matched element
count. If no include matches in a larger document, `CriteriaError` identifies
an empty shell or stale selector as likely causes.

GitHub release pages may fetch expanded assets from GitHub during conversion.
Their trace marks replay as conditional on the same external fragment being
available and unchanged.

`result.trace.to_dict()` records the execution mode, selector match and mutation
counts, warnings, and compact content metrics (words, headings, paragraphs,
links, lists, tables, and code blocks before and after extraction). It does not
store the source HTML; `before.words` counts selected source text and `after.words`
counts rendered Markdown words. Zero-valued metric entries are omitted. CSS selectors operate on elements, so direct text nodes
inside an included element cannot be targeted by `exclude` or `unwrap`; preserve
them or wrap the unwanted text in an element and exclude that element.

The convenience `html_to_markdown(html, options, *, criteria=...)` accepts the
same override and continues to return a string. Use `HtmlToMarkdownPipeline`
when Discover metadata and the trace are needed.

## Options

`DomdownOptions` controls parsing, cleanup, metadata extraction, and output shaping.

| Option | Default | Behavior |
| --- | --- | --- |
| `base_url` | `None` | Source URL used for metadata and relative URL resolution. |
| `frontmatter_opts` | `{}` | Per-key fallback values used when rendering frontmatter. |
| `created` | `None` | Creation date to include in metadata/frontmatter. |
| `extract_metadata` | `True` | Enables metadata extraction. |
| `emit_frontmatter` | `True` | Prepends YAML frontmatter to `document`. |
| `prefer_article_body` | `True` | Prefers article-like containers during selection. |
| `author_priority` | `"visible"` | Chooses visible author text before metadata unless set otherwise. |
| `frontmatter_tags` | `()` | Extra tags to include in generated frontmatter. |
| `preserve_images` | `True` | Declared option; currently does not change rendering. |
| `preserve_tables` | `True` | Declared option; currently does not change rendering. |
| `preserve_code_blocks` | `True` | Declared option; currently does not change rendering. |
| `strip_hidden` | `True` | Declared option; hidden-element filtering is not currently applied. |
| `remove_selectors` | `()` | CSS selectors to remove. |
| `keep_selectors` | `()` | Declared option; currently does not protect nodes during cleaning. |
| `unwrap_selectors` | `()` | Declared option; use `ExtractionCriteria.unwrap` for Apply. |

Example:

```python
from domdown import DomdownOptions

options = DomdownOptions(
    base_url="https://example.com/article",
    frontmatter_opts={
        "title": "Example Article",
        "source": "https://example.com/article",
    },
    emit_frontmatter=True,
    preserve_images=True,
    remove_selectors=(".share-widget", ".newsletter-signup"),
)
```

## Agent tools

`domdown.tools` exposes nine deterministic Python functions and provider-neutral
tool-call schemas in `domdown.tools.TOOLS`. Results are ordinary JSON-compatible
dictionaries. These functions parse the HTML provided by the caller and do not
fetch URLs or mutate the input string.

- `run(html, options=None, criteria=None, max_markdown_length=None,
  include_trace=True, include_full_criteria=False)` uses the existing
  `HtmlToMarkdownPipeline`. Omit criteria to discover extraction rules; pass an
  `ExtractionCriteria`, JSON object, or criteria JSON string to apply explicit
  rules or replay discovered criteria. `options` is `DomdownOptions` (or its
  object form), separate from extraction criteria. The result contains Markdown,
  document, portable selector criteria, a compact replay summary, metadata,
  warnings, and the pipeline trace. Set `include_full_criteria=True` for
  document-bound node IDs needed for exact replay. Tool calls set
  `allow_external_fetches=False` by default; pass the option explicitly to opt in
  to the pipeline's GitHub release fragment request. The two response controls
  are outside `DomdownOptions`; a Markdown cap retains the full hash and length,
  and `include_trace=False` explicitly marks the trace omitted.
- `discover(html, options=None, max_response_chars=24000, max_candidates=20,
  include_full_criteria=False)` invokes native parsing and cleanup/discovery
  without Markdown conversion. It exposes native candidate ranking components,
  selected root, compact samples, decisions and portable criteria. Candidate
  rows instrument `choose_root`; adapter/site-specific discovery may not expose
  candidate evidence. Exact replay node IDs are opt-in.
- `criteria_schema()` returns JSON Schema-like definitions for every current
  `ExtractionCriteria` and `DomdownOptions` field, plus constructor and serialized
  contracts, version 1 requirements, selector semantics, and a valid example.
- `dom_tree(html, selector=None, max_depth=6, max_nodes=200,
  max_text_length=120, max_response_chars=24000)` returns a compact hierarchy.
  Truncated branches include reusable selectors, paths, omitted counts, and
  descendant summaries plus a ready `dom_query` selector/offset so you can
  continue exploring without requesting the full document again.
- `dom_query(html, selector, limit=20, offset=0, max_html_length=20000,
  max_text_length=2000, max_response_chars=24000)` returns matching elements with
  attributes, bounded HTML and text, DOM paths, and explicit pagination/truncation
  fields.

Invalid arguments return `{ "ok": false, "error": { "code", "message" } }`.
Field errors identify a path such as `options.emit_frontmatter` or
`criteria.schema_version`; unknown options list the valid `DomdownOptions`
fields. Tool argument names are exact: `emit_markdown` is not an option.
Selectors use the same BeautifulSoup/lxml parser and SoupSieve semantics as
DomDown; malformed HTML is handled by that parser's normal recovery behavior.

```python
from domdown.tools import dom_query, dom_tree, run

html = "<article id='story'><h1>Example</h1><p>Article body.</p><aside>Signup</aside></article>"
discovered = run(html, options={"emit_frontmatter": False})
tree = dom_tree(html, selector="#story")
evidence = dom_query(html, "article > aside")

# Edit portable selectors, then apply them through the same pipeline.
criteria = dict(discovered["criteria"])
criteria.update(include=["#story"], exclude=["aside"])
replayed = run(html, options={"emit_frontmatter": False}, criteria=criteria)
assert replayed["ok"] and "Signup" not in replayed["markdown"]
```

For provider-neutral tool calling, pass each object in `TOOLS` as a function
definition; it contains `name`, `description`, and a JSON Schema `parameters`
object. Dispatch the returned function name to the matching conventional Python
function and JSON-encode its result:

```python
import json
from domdown import tools

definitions = tools.TOOLS
result = tools.run(html, options={"emit_frontmatter": False})
wire_result = json.dumps(result, ensure_ascii=False)
```

The three multi-document evidence tools support criterion experiments without
storing documents or results:

- `criteria_match(documents, criteria, sample_limit=5, sample_text_length=160,
  include_pipeline_effects=True, include_pipeline_trace=False,
  max_response_chars=24000)` reports per-selector matches on each original
  DOM, compact element paths/text, misses, overlaps, and aggregate document
  counts. The default pipeline section returns compact native effects; set
  `include_pipeline_trace=True` for the full trace. A selector match alone does
  not establish whether content reaches Markdown. Overlaps distinguish same
  nodes, containment, independent matches and missing matches.
  Response caps set `truncated` and report omitted evidence counts.
- `batch_run(documents, options=None, criteria=None, compact=False,
  max_markdown_length=20000, include_trace=True, max_response_chars=24000)` invokes `run` independently for
  each `{id, html, base_url?}` document. It continues after per-document errors.
  Set `compact=True` to omit Markdown, full traces and full metadata while retaining
  hashes, portable criteria, a replay summary, structural counts, warnings and
  decision effects. `max_response_chars` caps the whole response and explicitly
  counts omitted result rows or decisions.
  Compactness changes only
  the returned representation; the extraction remains the same.
- `compare(baseline, candidate, max_differences=100, max_text_length=400,
  compact=False, max_response_chars=24000)` takes two result objects containing
  `markdown` (and optionally `id`, `criteria`, and `warnings`). The result names
  baseline/candidate IDs and SHA-256 values. Each collection identifies
  `only_in_baseline`, `only_in_candidate`, and `common_count`; modified text and
  link labels carry explicit `baseline_value` and `candidate_value`. Counts
  distinguish link occurrences from unique destinations. `compact=True` limits
  details to 20 rows; response caps retain aggregate counts and report omitted
  details. Structural parsing covers ATX headings, inline links/images, pipe
  tables, fenced code, and paragraph blocks; other Markdown syntax remains in
  text blocks. It reports evidence only; it does not rank the extractions.

`compare` has a deliberate response-shape change: the ambiguous legacy
`markdown`/`structure`/`differences` sections are replaced by `extractions`,
`counts`, and directional `details`. Read hashes from `extractions`, structure
counts from `counts`, and content changes from `details.<category>` fields such
as `only_in_baseline` and `only_in_candidate`. `dom_tree` now starts at the
document's `<html>` element rather than BeautifulSoup's synthetic `[document]`
node. `batch_run` requires unique, non-empty IDs (up to 256 characters), as its
tool schema already declared.

`criteria_schema()` returns a portable example generated and validated through
`ExtractionCriteria.from_json()`. Serialized criteria require `schema_version`;
the minimal JSON object is `{"schema_version": 1}`. Python callers may instead
use `ExtractionCriteria()` directly. Non-empty `include` selectors form a union.
If none match, explicit Apply falls back to generic automatic selection and emits
a warning; it can still fail if no renderable content exists. `exclude` removes
matching nodes; `unwrap` removes matching wrappers while retaining children.
Empty `include` in an explicit criterion also takes that fallback and is not
equivalent to omitting criteria. Omitting criteria enables discovery, including
site rules and eligible adapters. Generated replay metadata is tied to the source HTML
and DomDown version; preserve the complete replay metadata unchanged for exact
replay. Compact `criteria` omits document-specific replay fields and is portable;
that omission does not guarantee equivalent output. Conversion settings
belong in `options` (`DomdownOptions`); parameters such as `max_nodes`,
`max_response_chars`, `compact`, and `max_markdown_length` control tool responses
and are not conversion options. There is no `options.emit_markdown` field.
`DomdownOptions()` allows external fetches for compatibility with the pipeline;
tool-call dictionaries default `allow_external_fetches` to false. Enable it only
when GitHub release asset expansion is needed.

For example, the returned serialized example can be replayed as follows:

```python
from domdown import ExtractionCriteria
from domdown.tools import criteria_schema, run

criteria_json = criteria_schema()["serialization"]["example"]
criteria = ExtractionCriteria.from_json(criteria_json)
result = run("<article><p>Example</p></article>", criteria=criteria)
```

Example workflow over generic HTML documents:

```python
from domdown.tools import batch_run, compare, criteria_match, dom_query, dom_tree

documents = [
    {"id": "one", "html": "<article><h1>One</h1><p>Body one.</p><aside>Signup</aside></article>"},
    {"id": "two", "html": "<main><h1>Two</h1><p>Body two.</p><div class='promo'>Offer</div></main>"},
]
baseline = batch_run(documents, options={"emit_frontmatter": False})

# Inspect representative structures and evidence before forming a candidate.
tree = dom_tree(documents[1]["html"])
promo = dom_query(documents[1]["html"], ".promo")
candidate_criteria = {
    "schema_version": 1,
    "include": ["article", "main"],
    "exclude": ["aside", ".promo"],
    "unwrap": [],
}
matches = criteria_match(documents, candidate_criteria)
candidate = batch_run(documents, options={"emit_frontmatter": False}, criteria=candidate_criteria)
comparisons = {
    old["id"]: compare(old, new_result, compact=True)
    for old, new_result in zip(baseline["results"], candidate["results"])
    if old["ok"] and new_result["ok"]
}
```

`dom_text_map` provides a bounded inventory of text-bearing DOM regions. Text is
collected in DOM order; whitespace collapses across inline elements and block
boundaries remain word boundaries. Scripts, styles, templates, SVG/canvas and
embedded objects are excluded. Character lengths count Unicode code points.
`include_metrics=True` adds coherent direct/descendant character counts and
structural metrics. Region metrics overlap across ancestors and descendants,
so do not sum them as unique document text. Samples are literal normalized
prefix and suffix; short text is returned once in `text_start`, with an empty
`text_end`. `text_truncated` indicates omitted middle content. Density is
normalized text characters divided by serialized element HTML characters, and
link text ratio is normalized anchor text divided by region text length.

```python
from domdown.tools import dom_text_map

html = "<article><h1>Release</h1><p>Read the <em>release notes</em> today.</p></article>"
mapping = dom_text_map(html, selector="body", min_text_chars=0, sample_chars=80)
measured = dom_text_map(html, selector="body", include_metrics=True)
found = dom_text_map(html, text="release notes")  # works across inline elements
batch = dom_text_map([
    {"id": "one", "html": html},
    {"id": "two", "html": "<main><p>Another document.</p></main>"},
], min_text_chars=0)
```

Regions include reusable CSS selectors and DOM paths, structure counts, parent
selectors, order, and start/end samples. `selector` limits analysis to its first
match; `max_regions`, `min_text_chars`, `max_depth`, and `max_response_chars`
bound output. Result truncation is explicit. Passing a list of `{id, html}`
documents returns independent per-document results and aggregate counts.
Optional `text` searches a literal normalized phrase, including phrases split
across inline elements, and returns the smallest containing element, ancestor
selectors, and surrounding context. This is structural evidence, not a content
classification or criteria recommendation.

## Real-world coverage

`domdown` includes curated real-world HTML/Markdown pairs under `tests/real/` to protect the pipeline against regressions on live site shapes.

- `html/` stores the captured HTML for each case.
- `raw/` stores the expected Markdown output for the same case.
- `manifest.json` declares the cases and their relative fixture paths.

To run the real-example suite:

```bash
pytest tests/real/test_real_examples.py -q
```

## Public API

`domdown` exports these names from `domdown.__init__`:

```python
from domdown import (
    DomdownOptions,
    HtmlMetadata,
    HtmlToMarkdownPipeline,
    HtmlToMarkdownResult,
    html_to_markdown,
)
```

## Installation

Install from this repository:

```bash
pip install domdown
```

Install locally for development:

```bash
git clone https://github.com/juanmcristobal/domdown.git
cd domdown
pip install -e ".[dev]"
```

Runtime dependencies:

- `beautifulsoup4`
- `lxml`
- `soupsieve`
- `httpx`

## Support & Connect

* ⭐ **Star the repo** if you found it useful
* ☕ **Support me:** Say thanks by buying me a coffee! [https://buymeacoffee.com/juanmcristobal](https://buymeacoffee.com/juanmcristobal)
* 💼 **Open to work:** [https://www.linkedin.com/in/jmcristobal/](https://www.linkedin.com/in/jmcristobal/)
