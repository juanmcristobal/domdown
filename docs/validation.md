# Structured and semantic API validation

This summarizes the latest reproducible local evaluation. It is not a claim
that the APIs generalize to every website or that sentence boundaries are
linguistically correct.

## Scope and results

- 143 saved HTML documents: 43 original fixtures, 80 external development
  documents, and 20 previously inspected external holdout documents.
- SHA-256 values for all 100 external HTML files matched the local corpus
  manifest.
- 190 preformatted regions were preserved exactly.
- Generic traversal exposed 54,346 block-granularity text units and 11,075
  successfully segmented sentence units. The former includes 45,170 table
  header/cell units and is not a paragraph count.
- 7,829 hyperlink records had resolved destinations. 1,652 had reliable
  sentence associations in the saved validation summary.
- Deterministic-output checks, reference checks, and repeated tokenization
  comparisons reported no failures.
- With `o200k_base` (`tiktoken` 0.14.0), the full documents contained 825,090
  tokens under the documented separator policy. Summed individual block
  units contained 786,034 tokens; those values differ because token counts
  are not additive across containers and separators.
- Python and DuckDB 2.0.1 selected identical IDs for the tested filters:
  26,357 block units and 32,137 sentence units.
- The project `.venv` run collected and passed 554 tests with no skips. The
  system-Python diagnostic skips SentenceX-dependent tests when the optional
  package is absent.

## Interpretation and limitations

The external holdout was inspected during earlier structural work. It is not
an unseen structural or linguistic evaluation set. No independent human
sentence-boundary reference set was completed, so these results do not
establish sentence precision or recall.

The checks measure extraction against the locally prepared structured
documents. Text already removed during shared HTML preparation cannot be
recovered. Document hashes changed in 85 documents relative to saved earlier
semantic outputs because meaningful link text and destinations were newly
persisted; 58 documents remained unchanged. Existing nonempty paragraph
sentence arrays compared in that run were unchanged. This API remains
experimental, and consumers should reprocess stored documents when adopting
the extended semantic v5 representation.

The historical scripts, reports, generated JSON, and external HTML files are
kept in a local archive outside the release source tree. No corpus content is
included in the package distribution.
