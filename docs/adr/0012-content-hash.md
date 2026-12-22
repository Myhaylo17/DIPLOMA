# ADR-0012: Content hash independent of file layout

- Status: accepted
- Date: 2026-12-22
- Relates to: ADR-0006

## Context
ADR-0006 requires that the same seed gives the same files. Parquet bytes depend on row-group boundaries, compression and library versions, so a byte hash of the files cannot be compared across machines or writer settings.

## Decision
- Each table has a `content_hash`: SHA-256 over the schema, the row count and one SHA-256 stream per column (validity bytes, then little-endian fixed-width values, or string lengths and UTF-8 payload). Chunk and row-group boundaries do not matter.
- The manifest also stores a per-file `sha256` and `rows`, and covers `ground_truth.json` and `config.json` by file hash. The overall `content_hash` combines table hashes and these file hashes. `generated_at` and library versions are informational and not hashed.
- `ground_truth.json` contains no wall-clock values (run time is printed, not stored).
- `config.json` is the merged, validated configuration; `verify` rebuilds the thresholds from it and refuses a run whose configuration hash differs from the run id.
- Check V10 recomputes every hash from the files on disk.

## Consequences
- Positive: determinism is testable (same seed, same hashes) and a golden test pins tier T.
- Negative: golden hashes depend on the numpy generator algorithms; the test is skipped on another numpy minor version and must be re-recorded deliberately.
