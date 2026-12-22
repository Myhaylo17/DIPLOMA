# ADR-0014: Publishing `analytic.duckdb` while a reader holds it

- Status: accepted
- Date: 2026-12-22
- Relates to: ADR-0008 (resolves its open point "to be verified in Phase 2")

## Context
ADR-0008 publishes by `os.replace(analytic.next.duckdb, analytic.duckdb)`. Measured on this machine (Windows 11, DuckDB 2.0.1): with a read-only DuckDB connection open on the live file, `os.replace` fails with `PermissionError [WinError 5]`; after the reader closes, it succeeds.

## Decision
- The ETL builds the next file, drops every view, checkpoints, closes it, reopens it read-only and compares table row counts with what it wrote, then replaces the live file.
- The replace is retried on `PermissionError` (`publish_retries`, default 40, every 0.25 s). If the file stays locked the run fails with `PublishError`; the next file is kept and nothing is half-published.
- Readers (the API, Phase 5) must open one short-lived connection per request and never hold the file between requests, so the lock window stays short.
- Every connection sets `TimeZone = 'UTC'`: without it the machine zone (here Europe/Kiev) leaks into Arrow timestamp types of results.

## Consequences
- Positive: readers never see a partial file, on Windows too; the retry and the give-up path are tested.
- Negative: a reader that keeps a connection open blocks publishing for up to 10 s and then fails the run. The API must honour the per-request rule.

## Rejected alternatives
- Swap a symlink or directory: needs privileges on Windows.
- Readers copying the file: doubles disk use and still races.
