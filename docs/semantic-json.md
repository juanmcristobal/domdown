# Structured and semantic JSON

The APIs in `domdown.structured` are experimental and versioned separately from
the package and Markdown output.

## APIs

```python
from domdown.structured import (
    html_to_json,
    html_to_semantic_json,
    structured_to_semantic_json,
    iter_blocks,
    iter_links,
    iter_text_units,
)
from domdown import document

structured = html_to_json(html)
semantic = html_to_semantic_json(html, document_id="article_123")
same_projection = structured_to_semantic_json(structured)
plain_document = document(html)
markdown_document = document(html, text_format="markdown")
```

`html_to_json()` returns high-fidelity structured schema v2 and does not invoke
Markdown or SentenceX. `html_to_semantic_json()` prepares HTML and projects the
structured result. `structured_to_semantic_json()` projects an existing
structured result without preparing HTML again. Semantic output defaults to
schema v6; `detailed=True` retains the earlier semantic v1 representation.
Text fields are plain by default. `text_format="plain"` preserves literal
source text without Markdown escaping or inline delimiters. `text_format="markdown"`
selects the previous compact projection behavior, including Markdown escapes,
links, emphasis, and inline code. Both modes use the same semantic structure
and identify the choice in the root `text_format` field. Other values raise a
`ValueError`. This setting does not affect `html_to_markdown()`.

SentenceX is optional (`pip install 'domdown[sentencex]'`). If segmentation is
requested without it, Domdown raises an actionable `ImportError`. Set
`segment_sentences=False` to retain text without requesting segmentation.
Language metadata is used when available; `language=` overrides it. Missing
language uses a deterministic English fallback, not language detection.
Mixed-language documents use one document-level language.

Embedded `data:` image sources are preserved by default. To omit large
embedded payloads while retaining image metadata, pass
`omit_embedded_image_data=True` to either HTML conversion API. Domdown does not
download or externally store images.

Tokenization is also optional (`pip install 'domdown[tokens]'`). A tokenizer
encoding name such as `o200k_base` uses local `tiktoken`. A callable tokenizer
may be supplied with a stable `tokenizer_name`. Without a tokenizer, semantic
documents have no token counts and token filters raise `ValueError`.

## Schema and traversal

The semantic document contains metadata, ordered typed blocks, deterministic
document-local addresses, and SHA-256 hashes. Narrative paragraphs carry
`sentences` only when SentenceX segmentation and alignment succeed; otherwise
their full text is retained under `text`. Sentence records have IDs such as
`b4.s1`. Lists use addresses such as `b6.i1`; complex table content uses
`b8.r2.c3.b1`. Top-level block positions are one-based. These positional IDs
are deterministic for the same content and processing configuration, but can
change when a document is revised.

Section references point to the nearest preceding heading at the applicable
level. Paragraph sentence hashes cover the original logical text before
formatting. A paragraph's `content_hash` additionally includes inline
semantics such as link destinations. `document_hash` covers ordered block
hashes and the title, author, language, and publication metadata. Hashing
policy version is `1`: text uses exact UTF-8 bytes with no Unicode or newline
normalization; canonical semantic values use sorted, compact, UTF-8 JSON.
Tokenizer choices and counts do not affect hashes. Text hashes identify exact
text, not equivalent meaning or evidence.

If the caller provides `document_id`, Domdown preserves it. Otherwise it hashes
the exact canonical URL, then source URL, when available. With no source
locator, the content hash is the fallback identity. URL parameters are not
removed. A caller-owned article identifier is recommended when revisions must
share one identity.

The semantic projection simplifies presentation wrappers while preserving
document structure and meaningful inline content. In plain mode, textual
fields contain their source text; inline links contribute their label, and
code and preformatted blocks remain literal. Markdown mode uses a compact
Markdown-compatible inline notation for links, emphasis, code, and deletion.
Complex structures retain typed fallbacks. The structured JSON remains the
high-fidelity source when the semantic projection intentionally omits
presentation attributes.

Read-only helpers include:

```python
from domdown.structured import (
    get_block, get_sentence, get_text_unit,
    iter_blocks, iter_complements, iter_links,
    iter_paragraphs, iter_sentences, iter_text_units,
)

paragraphs = iter_paragraphs(semantic)  # narrative-role paragraphs
sentences = iter_sentences(semantic)    # successfully segmented narrative sentences
links = iter_links(semantic)            # labels, hrefs, block/section references
units = iter_text_units(semantic)       # role-independent textual units
```

Generic text units include available text from paragraphs, headings, list
items, table headers/cells, quotations, captions, links, code, images (alt,
title, caption, and credit), math, audio descriptions, and unknown fallbacks.
Container text is not emitted again when its child items/cells are exposed.
Sentence granularity emits saved sentences where present and explicitly marks
unsplit text as unsegmented. Iteration does not rerun SentenceX or mutate the
document.

Filters can match a unit's own type (`include`, `exclude`) or its containing
block (`block_include`, `block_exclude`), and can be combined with section and
inclusive token bounds:

```python
units = iter_text_units(
    semantic,
    granularity="sentence",
    block_exclude={"code", "preformatted"},
    min_tokens=5,
    max_tokens=500,
    token_budget=8000,
)
```

The optional cumulative budget sums per-unit token counts, skips units that do
not fit, and continues in document order. It does not truncate units or
retokenize concatenated output. It is not an exact LLM request-cost estimate.
Block and sentence views are derived from the semantic document; Domdown does
not persist a duplicate text-unit array.

## Compatibility and limitations

Package version, structured schema version, semantic schema version, hashing
policy version, and tokenization policy version are distinct. Current values
are package `0.5.1`, structured schema `2`, semantic schema `6`, hashing
policy `1`, and tokenization policy `1`. In semantic v5, suitable text units
were extended additively with sentence records and addressable link records.
The document hash changes when those newly persisted links change the
semantic block content; current validation observed such changes in 85 of the
143 saved documents. Consumers persisting experimental semantic data should
reprocess documents and compare schema and hash metadata rather than treating
old document hashes as stable across this development change.

Migration from compact semantic v4 requires reading paragraph sentence strings
as sentence records with IDs, positions, and hashes; simple list items are
addressable `list_item` objects, and links may be read directly through
`iter_links()`. Existing text remains available from the generic iterator.
`detailed=True` remains semantic schema v1; it is a separate compatibility
projection and does not support token counts or caller document IDs.

Structured schema v2 associates a figure's `figcaption` with its image block
under `caption`, including when layout or custom elements wrap the figure
contents. This replaces the former sibling `image` and `caption` blocks for
single-image figures. For figures with multiple images, the caption remains a
standalone caption block because the current schemas have no group-image owner.
Compact semantic schema v6 carries the single-image association and
exposes it through `iter_text_units()` as `image_caption` with the native ID
`<image-id>.caption`; alternative text remains `<image-id>.alt` with type
`image_alt`. Empty alternative text is retained as `""` on the image but does
not yield a text unit. At block granularity, the caption yields one
`image_caption` unit; at sentence granularity, multi-sentence captions yield
`sentence` units with source type `image_caption` and IDs such as
`<image-id>.caption.s1`. Captions without sentence records remain available as
one unsegmented `image_caption` unit in sentence view.

This is a breaking output change: consumers of structured schema v1 or compact
semantic schema v5 should continue reading those historical documents with
their existing block shape and IDs. `structured_to_semantic_json()` accepts
structured v1 and v2 inputs and produces semantic v6; read-only semantic
consumption helpers continue to resolve stored v5 IDs without mutating or
rewriting the document. Re-extract documents whose figure-caption association
is needed. No automatic migration or rewriting of stored documents occurs.

Content removed during existing HTML preparation cannot be restored by
semantic traversal. Tables, code, preformatted text, math, and other atomic
content remain accessible but are not necessarily sentence segmented.
SentenceX detects likely sentence boundaries; it does not extract claims or
understand meaning. Structural roles describe document form, not factuality or
downstream relevance. S3/MinIO persistence, Parquet generation, DuckDB storage,
and claim extraction are outside Domdown.
