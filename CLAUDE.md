# KPI Tree & What-If Simulator

Bachelor's thesis project: LMDI factor analysis and What-If scenario modelling for a car-rental KPI tree.
Metadata-driven core; the domain lives in `profiles/*.yaml` and `metrics/registry.yaml`.
Guests use the built-in data sets; own data sets need a sign-in and are private to their owner (ADR-0028).

## Sources of truth (read before non-trivial work)
- `docs/KNOWLEDGE_BASE.md`: WHAT to build (scope, math, pages, endpoints, experiments). Wins on product questions.
- `docs/prompts/00_MASTER_PROMPT.md`: HOW to build (architecture, phases, gates, standards).
- `docs/prompts/01_GENERATOR_PROMPT.md`: data generator spec and data contracts.
- `docs/adr/` decisions · `docs/PROGRESS.md` status · `docs/assumptions.md` open assumptions.

## Commands (created in Phase 0; use these, not ad-hoc invocations)
- `make setup`: install Python (uv) and web (pnpm) dependencies
- `make check-fast`: ruff + mypy + import-linter + fast tests (run after every meaningful change)
- `make check`: everything CI runs
- `make data TIER=T|S|M|L`: generate raw data and ground truth (`T` = tiny, used in tests)
- `make etl TIER=S`: raw → bronze → silver → gold, publishes `data/gold/analytic.duckdb`
- `make run`: API on :8000 and web on :5173
- `make bench`, `make experiments`
- Run one Python test: `uv run pytest path/to/test.py::test_name -x`
- Run one web test: `pnpm --dir web vitest run path/to/file.test.ts`

## Conventions
- Language: code, identifiers, commits, ADRs, docs in English. Replies to the human in Ukrainian. Thesis text in `docs/thesis/` is Ukrainian.
- Python 3.12, `src/kpitree/` layout, mypy strict, ruff, Pydantic v2 at boundaries. `engine/` and `contracts/` are pure (no I/O).
- Conventional Commits; branch per phase; never commit `data/`.
- Every number in docs or UI must come from a run. Label data "Synthetic (calibrated)" or "Real data".

## Gotchas (not obvious from the code)
- Money is `decimal128(12,2)` in Parquet and DuckDB; cast to float64 only inside `engine/`.
- Timestamps are stored in UTC; business dates (`booking_date`, day boundaries) use `Europe/Kyiv`.
- DuckDB: one read-write process OR many read-only. The API is read-only on `analytic.duckdb`; scenarios live in `app_state.sqlite`.
- Negative margin is a business fact, not a DQ error. Price deviating from tariff is a warning, not a quarantine reason.
- `dpu_per_day` is treated as depreciation per available vehicle-day (assumption A-001; the KB does not define it).
- LMDI zeros: modes `entry_exit` (default) and `delta` (1e-10); zero residual must hold in both.
- Scenario Monte Carlo seed derives from a hash of the lever values so sliders do not flicker.
- Cap on real-data profiles: `hotel_bookings` has no capacity, no tariff versions, no ground truth; What-If and PIT pages are disabled there.

## File system rule (all sessions, subagents and phases)
- Never create, write or download files outside this repository, and never on drive `C:` (including `%TEMP%`, `AppData`, `/tmp` and a session scratchpad there).
- Plans, notes, scratch scripts, logs, PID files, test caches and Playwright artifacts go to `.claude-tmp/` in the repo root (`plans/`, `logs/`, `scratchpad/`); it is git-ignored.
- `make` targets set `TEMP`, `TMP`, `TMPDIR` and the uv/pnpm caches to `.claude-tmp/` themselves. For any other command, script, test or `Start-Process`, set `TEMP`, `TMP` and `TMPDIR` to `<repo_root>\.claude-tmp` first, `UV_CACHE_DIR` to `<repo_root>\.claude-tmp\uv-cache` and `npm_config_cache` to `<repo_root>\.claude-tmp\npm-cache`.
- Set `PRE_COMMIT_HOME` to `<repo_root>\.claude-tmp\pre-commit` before `git commit`: with unstaged changes the hook otherwise writes a patch file to `C:\Users\<user>\.cache`.

## GitHub and CI
- `gh` may be used to read CI logs, check statuses and create pull requests.
- Merge into `main` and push to `main` only after CI is green or with the human's explicit confirmation.

## Never
- Write outside the repository (see the file system rule).
- Edit `web/src/api/generated/`, `data/`, `docs/KNOWLEDGE_BASE.md` (enforced by hook).
- Interpolate request values into SQL.
- Weaken a failing test to make it pass.
- Start Could-priority work without human approval.

## Session protocol
Start: read `docs/PROGRESS.md`, plan first. End: run the gate, update `docs/PROGRESS.md`, commit.
