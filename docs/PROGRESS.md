# Progress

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
