# ADR-0010: What "pure" means for `contracts`

- Status: accepted
- Date: 2026-12-22
- Amends: ADR-0003

## Context
ADR-0003 made `engine` and `contracts` pure. The generator prompt puts each table schema once in `kpitree.contracts` as an Arrow schema plus a Pandera model, and ADR-0001 requires `decimal128(12,2)` money. A schema needs `pyarrow` types, so forbidding `pyarrow` in `contracts` makes the first schema fail `lint-imports`.
Pure means "no side effects and no storage or network access", not "no type vocabulary".

## Decision
- `engine` forbids all of: duckdb, polars, pyarrow, pandas, pandera, sqlite3, fastapi, uvicorn, httpx.
- `contracts` may import `pyarrow` (type definitions) and `pandera` (validation models). It forbids duckdb, polars, pandas, sqlite3, fastapi, uvicorn, httpx.
- `contracts` code never opens files or connections. import-linter squashes external packages to their root, so it cannot forbid `pyarrow.parquet`; this rule is enforced by review and by a test that imports `kpitree.contracts` with the filesystem patched out once schemas exist.
- Direction rules from ADR-0003 are now enforced, not only the layer order: `api` does not import `etl`, `quality` or `generator`; `metrics` and `engine` do not import producers; producers (`generator`, `etl`, `quality`) do not import `engine`, `metrics` or `api`.

## Consequences
- Positive: schemas live in one place; the ADR text and the config say the same thing.
- Negative: the no-I/O rule for `pyarrow` inside `contracts` is not machine-checked at the submodule level.
- If `api` later needs a producer constant (for example DQ rule codes), move it into `contracts`, not an import exception.

## Rejected alternatives
- Keep `pyarrow` forbidden and duplicate schemas in `generator` and `etl`: schemas drift.
- Drop purity for `contracts`: loses the guarantee that schemas carry no behaviour.
