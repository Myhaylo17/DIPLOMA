# ADR-0008: State and concurrency

- Status: accepted
- Date: 2026-12-22

## Context
DuckDB allows one read-write process or many read-only processes, not both. The API serves reads while ETL refreshes data (KB §2).

## Decision
- The API opens `analytic.duckdb` read-only, one connection per request via dependency injection; cursors are never shared across threads.
- ETL writes `analytic.next.duckdb`, validates it, then replaces the live file atomically with `os.replace`.
- The API watches the file's mtime and reopens connections after a swap.
- All writable state (scenarios, batch history) lives in `app_state.sqlite`.
- Connection factory reads `memory_limit`, `threads`, `temp_directory` from settings.

## Consequences
- Positive: readers never see a half-written file.
- Negative: on Windows, replacing a file that is still open fails; the API must close old connections before the swap or ETL must retry. To be verified in Phase 2.

## Rejected alternatives
- Writing scenarios into the analytic file: breaks the read-only guarantee.
