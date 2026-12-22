# ADR-0003: Layering enforced by import-linter

- Status: accepted
- Date: 2026-12-22

## Context
The math (LMDI, baselines, Monte Carlo) must be verifiable without a database or web stack (KB §4, §7.1).

## Decision
- `engine` and `contracts` are pure: no I/O, no DuckDB, no Polars I/O, no FastAPI, no SQLite. What exactly each may import is defined in ADR-0010.
- `etl` and `quality` may use DuckDB and Polars.
- `api` reaches `metrics` and `engine` through small service functions.
- Dependency direction: `api` -> `metrics` -> `engine`/`contracts` -> `common`; `etl`/`quality` -> `contracts` -> `common`; `generator` -> `contracts` -> `common`.
- Enforced by `import-linter` contracts (layers + forbidden imports) in `pyproject.toml`, run by `make check-fast` and CI.

## Consequences
- Positive: property tests on the math need no fixtures beyond arrays; violations fail CI.
- Negative: some plumbing code in service functions.

## Rejected alternatives
- Convention-only layering: erodes silently.
