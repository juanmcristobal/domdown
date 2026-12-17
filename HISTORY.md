# History

## 0.5.0 (2026-12-17)

* Preserve figure captions on their associated image blocks in structured
  schema v2 and semantic schema v6. Captions are addressable as native
  `image_caption` text units; nonempty image alternatives remain addressable as
  `image_alt` units, while empty alternatives do not produce text units.
* Preserve responsive `<picture>` source metadata and retain captions as
  standalone caption blocks when a figure contains multiple images, avoiding
  an arbitrary image-caption association.
* This release changes the public structured and compact semantic output
  shapes. Consumers that depended on standalone figure caption blocks should
  read the image block's `caption` field. Existing structured v1 and semantic
  v5 documents remain readable through the supported projection and
  read-only consumption APIs; they are not rewritten.

## 0.4.1 (2026-12-14)

* Restore the original article content when default cleanup would otherwise
  produce an empty or nearly empty result.


## 0.4.0 (2026-12-14)

* Add experimental high-fidelity structured JSON and semantic JSON v5 APIs
  while preserving the HTML-to-Markdown interface.
* Add optional local SentenceX sentence segmentation and optional local
  tokenizer counts, with deterministic document/block/sentence identifiers,
  hashes, section references, and inline-link retrieval.
* Expose role-independent text units and structural/token filters for
  downstream document processing; Domdown does not extract claims.
* Keep SentenceX and tokenization optional. DuckDB, S3/MinIO, and Ingestra
  remain downstream integrations.
* Document the semantic schema, hashing policy, optional dependencies, and
  migration notes. Preserve semantic schema v5 and hashing policy v1.


## 0.3.9 (2026-11-19)


* Add declarative extraction criteria for supported sites and route known-site extraction through the shared Apply pipeline, while keeping Discover as the fallback for unknown sites.
* Improve exact Discover-to-Apply replay, selector application diagnostics, and content-retention metrics.
* Add reusable criteria operations for ordered include fallback and text filtering, and improve cleanup of article chrome and promotional content.
* Improve preservation of article titles, body content, images, code, tables, and mixed document structures across real-world pages.
* Expand regression and coverage tests for site criteria, replay, and extraction behavior.


## 0.3.8 (2026-11-13)


* Improve generic editorial extraction and cleanup across news and security sites, including removal of campaign banners, comments, recommendations, and trailing editorial modules.
* Preserve article text marked with `toc-visible` classes and retain CISA KEV vulnerability records while removing promotional cards.
* Reduce repeated DOM and Markdown work in content selection, cleanup, metadata extraction, and rendering; streamline integration-test replay while retaining the real-document snapshots.
* Add and refine real-world regression coverage for editorial extraction, promotional content, and security articles.


## 0.3.4 (2026-07-14)


* Improve generic article chrome cleanup for blog metadata, TOCs, CTAs, and related modules.
* Improve HTML table rendering for merged cells, uneven rows, escaped pipes, and line breaks.
* Add real-world regression fixtures for Okta and Socket security articles.


## 0.1.0 (2026-05-21)


* First release.


## 0.2.0 (2026-06-03)


* Fix release workflow checkout for PyPI publish.
* Change installation instructions to use `pip install domdown` (breaking change).
