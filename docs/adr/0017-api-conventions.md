# ADR-0017: API conventions: `Num`, `explain_key`, errors, data version, connections

- Status: accepted
- Date: 2026-12-22
- Relates to: ADR-0003, ADR-0005, ADR-0008, ADR-0014

## Context
KB §5 asks for a thin typed REST API where every numeric value carries an `explain_key`, one error format, a read-only analytic database, and an OpenAPI contract that the frontend types are generated from. Several details are left open: what a key is and how Explain resolves it, how the API notices a new data file, and how requests share (or do not share) the DuckDB file.

## Decision
- **Layers.** Routers in `kpitree/api/routes/` only parse parameters, call a service of `metrics/` or `engine/` and shape the response. New services live in `metrics/`: `compare`, `overview`, `quality`, `lineage`, `benchmarks`, `meta`, plus the PIT timeline in `audit`. `api` imports no producer (import-linter).
- **`Num`.** Every number of a response is `{value: float, explain_key: str}`. `value` rejects NaN and infinity; a value that can be undefined (a ratio with a zero denominator) is `Num | None`. Not wrapped: identifiers, counts of rows or draws, pagination, ranks, slider ranges and coverage levels. `tests/api/test_openapi.py` walks the OpenAPI schemas and fails on any other numeric field; the exemptions are a list with a reason each.
- **`explain_key`.** `kind:name=value:...:n=node`, parameters sorted by name, `n` last, values percent-encoded. A key does not look anything up in server state: `GET /lineage/explain/{key}` parses it, validates every part against an allow-list, rebuilds the endpoint's response with the same service and reads the number named by `n` from the rebuilt response (`collect_nums`), so a key can only point at a number that response has. Kinds: `decomp`, `compare`, `whatif` (the request as base64url JSON), `pit`, `dq`, `overview`, `bench`. The explanation (formula, substituted values, rendered SQL with parameters shown separately, upstream tables from `metrics/lineage.py`) is built from the same result. Nothing from a key is put into SQL text; filters and periods reach the services as bound parameters. A key of a number of an old data version explains the number on the current data. Clients must URL-encode a key in the path (`encodeURIComponent`).
- **Errors.** `{code, message, trace_id, details?}` for every non-2xx response, also for 404, 405 and validation. `RequestError` is 422 `invalid_request`, `EngineError` 422 `engine_error`, an unknown profile 404 `unknown_profile`, missing or locked data 503 `data_unavailable` with `Retry-After`, everything else 500 `internal_error` without SQL, paths or stack. `trace_id` is created by a middleware, returned in `X-Trace-Id` and logged with the error.
- **Connections (ADR-0008, ADR-0014).** One read-only connection per request through `common.db.connect`, opened by a dependency and closed in `finally`, also when the request fails. The file is never held between requests. If the open fails (the ETL is replacing the file) it is retried three times with short waits, then the request gets 503. Tests: after every endpoint and after failing requests `os.replace` of a new file over the live file succeeds on Windows, and the next request sees the new version.
- **Data version.** `st_mtime_ns` and size of the file. The elasticity fit is cached per `(data version, profile)` in `ModelCache`, under a lock so that parallel requests fit once. The Monte Carlo seed salt is the `content_hash` of `etl_meta`, not the file time (A-031).
- **State.** Scenarios are rows in `app_state.sqlite` (`scenarios`, schema version in `PRAGMA user_version`, WAL, short connection per call, bound parameters). The result is stored with the data version; `stale` is computed on read. The `batches` table is written only by the ETL.
- **Contract.** `docs/openapi.json` is written by `python -m kpitree.api.openapi` (`make openapi`) with sorted keys; a test compares it with the application. Operation ids are the function names. `make api-types` generates `web/src/api/generated/` from it in Phase 6.
- **Profiles.** `?profile=` selects a catalog loaded and validated at startup (unknown keys in YAML are errors). A profile other than the default reads `analytic_<profile>.duckdb` next to the default file (Phase 7).

## Consequences
- Positive: one place for the error format and the key format; Explain cannot disagree with the response; the API cannot hold the file the ETL needs; a schema change breaks the drift test on the side that did not follow.
- Negative: Explain recomputes the whole response (tens of milliseconds); opening a connection per request costs about 17 ms (measured, `experiments/results/api_latency_*.md`); a long What-If request in a key is limited to 1,200 characters of JSON.

## Rejected alternatives
- Server-side registry of numbers (key to value): state to expire and to keep in step with the data.
- A pool of long-lived read-only connections: blocks `os.replace` on Windows.
- Money as strings: parsing everywhere in the UI (A-032).
