# domdown

`domdown` extracts article content from HTML and converts it to Markdown. The
experimental `domdown.structured` APIs also expose high-fidelity structured
JSON and a compact semantic document for downstream processing.

## HTML to Markdown

```python
from domdown import DomdownOptions, html_to_markdown

markdown = html_to_markdown(
    html,
    DomdownOptions(base_url="https://example.com/article", emit_frontmatter=False),
)
```

For pipeline metadata, cleaned HTML, extraction criteria, warnings, and the
rendered document, use `HtmlToMarkdownPipeline`:

```python
from domdown import DomdownOptions, HtmlToMarkdownPipeline

result = HtmlToMarkdownPipeline(
    DomdownOptions(base_url="https://example.com/article")
).run(html)
print(result.markdown)
print(result.metadata)
```

Markdown conversion remains independent of structured and semantic JSON.

## Structured JSON

`html_to_json()` reuses Domdown's HTML preparation and extracts ordered,
typed blocks without invoking the Markdown renderer:

```python
from domdown.structured import html_to_json

document = html_to_json(html)
print(document["metadata"])
print(document["blocks"])
```

The structured schema preserves inline nodes, links, tables, lists, images,
preformatted text, and unsupported structures. It is the more detailed
representation when source structure matters.

## Semantic JSON and text access

Semantic JSON is a compact, addressable projection intended for downstream
document processing and analytical queries. It does not extract claims. The
`domdown.document()` entry point returns plain text by default; choose
`text_format="markdown"` when text fields should retain inline Markdown.

```python
from domdown import document

plain = document(html)
markdown_text = document(html, text_format="markdown")
```

Both modes keep the same semantic blocks, IDs, links, URLs, and metadata. Plain
text preserves source characters such as `example[.]com` and backslashes,
without Markdown escapes or emphasis, link, and code delimiters. Markdown mode
preserves the prior compact projection, for example `**bold**`,
`[label](https://example.com)`, and `` `code` ``. The root `text_format` field
records the selected mode. This option affects semantic JSON only;
`html_to_markdown()` continues to return Markdown as before.

Sentence segmentation uses the optional local SentenceX package. Token counts
use the optional local `tiktoken` package. Install either or both as needed:

```bash
pip install 'domdown[sentencex]'
pip install 'domdown[tokens]'
pip install 'domdown[sentencex,tokens]'
```

Without SentenceX, high-fidelity structured JSON remains available; semantic
conversion can also preserve paragraphs without segmenting them:

```python
document = html_to_semantic_json(html, segment_sentences=False)
```

Text units are derived read-only views. The default block view exposes text
from paragraphs, headings, lists, tables, quotations, links, code, images,
captions, mathematics, and retained unknown structures:

```python
from domdown.structured import iter_text_units

for unit in iter_text_units(document):
    print(unit["id"], unit["type"], unit["text"])
```

Sentence granularity and filters can be combined. Token filters require a
document created with tokenization enabled:

```python
units = iter_text_units(
    document,
    granularity="sentence",
    block_exclude={"code", "preformatted"},
    min_tokens=5,
    max_tokens=500,
    token_budget=8000,
)
```

The budget skips units that do not fit and continues in document order; it
does not truncate text and is not an estimate of a model request's complete
token cost. Inline hyperlinks are available without parsing Markdown:

```python
from domdown.structured import iter_links

for link in iter_links(document):
    print(link["text"], link["href"])
```

See [semantic JSON usage and schema](docs/semantic-json.md) for APIs, optional
dependencies, addressing, hashes, token counts, and compatibility details.

## Validation

The experimental APIs were exercised against 143 local HTML documents. This
includes 100 external documents whose stored source hashes were verified.
The earlier external holdout has already been inspected and is not an unseen
linguistic evaluation set. See the [validation summary](docs/validation.md)
for scope, results, and limitations.

## Extraction criteria

`HtmlToMarkdownPipeline.run()` can return the extraction criteria and trace
used to select and clean content. Criteria can be serialized and replayed:

```python
from domdown import DomdownOptions, ExtractionCriteria, HtmlToMarkdownPipeline

pipeline = HtmlToMarkdownPipeline(DomdownOptions(emit_frontmatter=False))
first = pipeline.run(html)
criteria = ExtractionCriteria.from_json(first.criteria.to_json())
replayed = pipeline.run(html, criteria=criteria)
assert replayed.markdown == first.markdown
```

## License

Domdown is distributed under the [MIT License](LICENSE).

## Limitations

- Text removed during HTML preparation cannot be recovered by later traversal.
- SentenceX identifies sentence boundaries; it does not understand meaning or
  extract claims. Sentence boundaries have not been independently human
  validated against a real-article reference set.
- Structural types describe document form, not downstream relevance or truth.
- Token counts depend on the selected tokenizer and counting policy; a unit
  budget is not an exact LLM request-cost estimate.
- Positional IDs can change across document revisions or processing
  configurations. Store the document ID and document hash with references.
- Equal text hashes identify equal text under the documented hash policy, not
  equivalent meaning or evidence.
- S3/MinIO persistence, Parquet generation, DuckDB storage, and claim
  extraction are downstream responsibilities.
