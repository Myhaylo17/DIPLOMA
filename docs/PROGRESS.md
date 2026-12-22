# Progress

## Phase 1: Contracts and Generator (branch `phase/1-generator`)
Status: implemented, reviewed, gate green locally (2026-12-22). Awaiting the human's "go" for Phase 2.

Done:
- `kpitree.contracts`: one Arrow `TableSpec` per table (7 raw, 6 ground-truth), `schema_hash`, `SCHEMA_VERSION`; `docs/data_dictionary.md` is generated from it (`kpitree-gen describe`, in-sync test).
- `kpitree.generator`: config (strict Pydantic, tier files T/S/M/L over `base.yaml`, calibration provenance), named RNG streams, Kyiv clock, world (fleet events, SCD2 tariffs/costs), fluid model (Erlang-B blocking, bisection for the demand scale, per-class margin solve, G6 depth search), day-by-day vectorised simulation, defect injection R01-R07 (appended rows), streaming Parquet writer with row-group-independent content hash, manifests, `verify` (V1-V11), `calibrate`, CLI `kpitree-gen` (`generate [--verify]`, `verify`, `describe`, `fluid`, `calibrate`). `make data TIER=.. SEED=..` generates and verifies.
- Tests: 123 passed (contracts, config, clock/RNG, tier-T pipeline incl. verify, determinism, golden hashes, ordered rule checker, Erlang-B vs exact recurrence with hypothesis, calibration, contracts do no I/O).
- Assumptions A-002..A-010 in `docs/assumptions.md`; ADR-0011 and ADR-0012.

Reviewer findings (12, none blocking) and how each was closed:
1. `verify` used the default tier config: the run now stores `config.json`; `verify` rebuilds thresholds from it and refuses a run whose hash differs from the run id.
2. `ground_truth.json` was not hashed and held wall-clock time: it is deterministic now, and it and `config.json` are covered by the manifest (ADR-0012). Same seed, same hashes: tested on T, checked on S.
3. V9 read the truth tables for G1 and G7: it now checks `expected_gold` for G1-G4, G6, G7 (G2 and G6 also check utilisation against control segments; G1 compares gold with the tariff step).
4. Missing tests: golden T hashes, ordered reference checker for all seven rules (each defect row fires exactly its own rule first, clean rows fire none), hypothesis over seeds for the structural checks, decimal and rounding tests, calibration tests with synthetic inputs.
5. Defect copies: price halving removed, rows with price overrides are never copied, forcing of `cancelled` documented (A-009).
6. `KyivClock` covered too short a range: it now spans the tariff pre-history and rentals that end after the window.
7. Zero-length fleet versions (same-instant events): one fleet event per vehicle and day; V4 rejects empty versions.
8. Row groups: files carry row groups of the configured size; the manifest has per-file row counts, V10 checks them.
9. Event dates: G3 and G6 use `to_exclusive`; G2 starts on the real first day of its month.
10. A-004 extended to V5 and V6.
11. Calibration: seasonality per observed day and smoothed; DuckDB errors become `ConfigError`; Cornell/Getaround gaps documented (A-010).
12. ADR-0011 (Erlang-B), ADR-0012 (content hash), A-008, A-009, A-010.
One change made for a measured reason: the Erlang offered load uses whole-day holding time (a vehicle starts again on its return day).

Evidence (runs on this machine, seed in the run id):
- Tier T, seeds 1-8: V1-V11 pass for every seed; completed 2075-2114 vs target 2000 (+3.8% to +5.7%, tolerance 10%), utilisation 0.665-0.694 (target 0.65, tolerance 0.05).
- Tier S, seed 42 (`S-42-92bad0d5`): completed 206,549 vs 200,000 (+3.3%, tolerance 5%), utilisation 0.650 (tolerance 0.03), 242,571 clean rows, 7,277 defects (3.00%), V1-V11 pass. Two runs give identical content hashes (raw `cc40e226...`, truth `bf0eb79e...`); another seed differs (test on T, hashes on S).
- Tier M, seed 42 (`M-42-f1f021f5`): 10.6 s, 0.51 GiB peak working set, 5,113,728 completed (+2.3%), utilisation 0.643, 5,979,712 clean rows, V1-V11 pass. Tier L not run (not required).
- V9 at S: G1 tariff x1.104 (gold x1.095), G2 fleet 137 to 256, G3 relative utilisation x0.77, G4 SUV share 0.223 to 0.251, G6 5 negative-margin segment-months with relative utilisation x1.28, G7 variable-cost share 0.088 to 0.128.
- `make check`: ruff, format, actionlint, mypy (29 files), import-linter (6 kept), pytest (123), web checks: green.

Deviations and findings:
- Pandera schemas deferred to Phase 2 (A-006); Arrow schemas plus V1 cover Phase 1.
- Erlang-B instead of the prompt's `U_cap` (ADR-0011). Tier T keeps a 4-6% upward bias (A-008) and uses 57 vehicles.
- DuckDB views over the partitioned bookings need `hive_partitioning=false`.

Not verified:
- All calibrated parameters are `assumed`; `calibrate` ran only on synthetic stand-in files (none are available here).
- Tier L was not generated. The reviewer did not re-review the fixes; they are covered by tests and by the runs above.
- CI has still never run.

Next: wait for the human's "go" for Phase 2 (ETL).

## Phase 0: Bootstrap (branch `phase/0-bootstrap`)
Status: gate passed locally (2026-12-22). CI itself has not run yet (no remote), see "Not verified".

Done:
- Read CLAUDE.md, KB, master prompt, generator prompt.
- Toolchain: uv 0.14.0, pnpm 12.30.1, GNU Make 4.4.1, Python 3.12.10, Node v26.15.1. `docker` is still missing (needed before Phase 9). Git identity configured.
- `git init -b main`; `.gitignore`, `.gitattributes`, `.editorconfig`, `.env.example`, `docs/assumptions.md`.
- ADR-0001..0008 from the master prompt, plus ADR-0009 (no `vehicle_days` at tier L).
- `pyproject.toml` (ruff, mypy strict, pytest, two import-linter contracts), `uv.lock`, `src/kpitree/` skeleton with all eight subpackages, `common/{errors,logging,settings}.py`, `tests/test_common.py`.
- `Makefile`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`, `Dockerfile` and `docker-compose.yml` skeletons.
- `web/` scaffold: Vite 8, React 19, TypeScript 5.9 strict (`noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`), Tailwind 4, shadcn/ui config (`components.json`, `cn`, `Button`), TanStack Query, ESLint (typescript-eslint strictTypeChecked) + Prettier, Vitest + Testing Library, Playwright with one smoke test.

Fixed while bringing the gate up:
- Ruff linted `.claude/hooks/*.py`: rewrote `try/except/pass` as `contextlib.suppress`, flattened a nested `if`, wrapped long lines, allowed `T20` for the hooks (they report to the harness via stderr).
- `import-linter` refused the `forbidden` contract without `include_external_packages = true`.
- TypeScript 7.1.2 (latest) violates the peer range of `typescript-eslint` (`<6.1`) and `openapi-typescript` (`^5`): pinned `typescript@5.9.3`. Revisit when both support TS 6+.
- CI web job pinned pnpm 9 / Node 22 against a pnpm 12 lockfile: now reads `packageManager` from `web/package.json` (`pnpm@12.30.1`) and uses Node 24.

Reviewer findings (10) and how each was closed:
- CI: `hashFiles` in a job-level `if` is invalid. `actionlint` rejected the old workflow (exit 1) and accepts the fixed one. The condition is removed. `actionlint` is a dev dependency (`uv run actionlint`), part of `make lint` and CI. CI also runs `format:check`.
- `contracts` could not hold Arrow/Pandera schemas under the old forbidden list. ADR-0010 lets it import `pyarrow` and `pandera`; `engine` stays fully pure. Probes: pyarrow/pandera pass in `contracts` and fail in `engine`; duckdb/polars fail in `contracts`.
- ADR-0003 direction rules are now enforced: `api` imports no `etl`/`quality`/`generator`; `metrics`/`engine` import no producers; producers import no `engine`/`metrics`/`api`. Each rule was probed with a violating import (6 contracts, 6 kept; probes removed).
- Stop hook moved to `.claude/hooks/stop_check.py`: honours `stop_hook_active` (blocks once, never loops) and prints the tail of the failure. Tested.
- `Dockerfile`: no unlocked fallback (`--frozen` only), uv pinned to 0.14.0 via pip, non-root user. Compose notes that `kpitree.api.main` arrives in Phase 5.
- Guard hook: case-insensitive on all paths. Also covers `MultiEdit`, `NotebookEdit` (`notebook_path`) and Bash commands that write to the knowledge base, `web/src/api/generated` or `.env`. The Bash check looks at redirects and at write commands (rm, mv, cp, tee, sed -i, ...) per simple command and ignores heredoc bodies; the first version matched mere mentions and blocked a commit message, which is why it was narrowed. It does not follow `cd`, and `data/` is excluded there (generator and ETL write it), so it is a safety net, not a sandbox. 54 tests in `tests/test_hooks.py`.
- `.gitignore`: `/data/` and `/app_state/` anchored to the repo root.
- Prettier: files fixed, `format:check` added to `web-check` and CI.
- `make setup` runs `pre-commit install` when `.git` exists.

Gate results (this machine, from a run):
- `make setup && make check` after the fixes: ruff, ruff format, actionlint, mypy (12 files), import-linter (6 kept, 0 broken), pytest (57 passed), `tsc --noEmit`, ESLint, Prettier check, Vitest (3 passed in 2 files): all green. `uv lock --check` and `pnpm install --frozen-lockfile` are clean.
- `pnpm build` succeeds; Playwright smoke (`pnpm --dir web test:e2e`, Chromium) passes.
- `actionlint` passes on `ci.yml` (jobs `python`, `web`).

Not verified:
- The GitHub Actions workflow has never run (no remote yet); `pnpm/action-setup@v4` with pnpm 12 is untested.
- The reviewer has not re-reviewed the fixes; they were verified by tests, probes and `actionlint` instead.
- Docker files are skeletons, untested (no docker here).
- The hook matchers in `.claude/settings.json` changed this session. The new guard already applied after the change; the Stop hook is covered by tests only.
- ADR-0010 relies on a test that `kpitree.contracts` does no file I/O once schemas exist; add it in Phase 1.
- CI does not run Playwright yet; add it with the first real pages (Phase 6).

Next:
- Merge `phase/0-bootstrap` to `main`.
- Phase 1 (Contracts + Generator): enter plan mode, present plan, wait for approval.

Blockers: none for Phase 1. `docker` before Phase 9.

Assumptions: A-001 (see `docs/assumptions.md`).
