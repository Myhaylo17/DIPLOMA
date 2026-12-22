# ADR-0001: Storage formats

- Status: accepted
- Date: 2026-12-22

## Context
Single-user local application (KB §2). Data volumes range from tier T (tiny) to tier L (hundreds of millions of vehicle-days). We need typed, compressed, queryable storage without running a server.

## Decision
- Parquet (zstd, level 3) for raw, bronze and silver layers.
- One DuckDB file, `analytic.duckdb`, for gold tables and serving.
- SQLite, `app_state.sqlite`, for scenarios and batch history.
- CSV only as an interchange format (upload tests, human review).
- Money is `decimal128(12,2)` in Parquet and DuckDB.

## Consequences
- Positive: schemas, statistics and compression for free; DuckDB reads Parquet natively and spills to disk; zero infrastructure.
- Negative: no multi-writer concurrency (see ADR-0008); idempotency must come from batch ids and watermarks, not from table-format transactions.

## Rejected alternatives
- CSV as primary store: no types or statistics.
- Delta Lake / Iceberg: transaction machinery we do not need.
- Postgres: needs a server, against the local-only goal.
