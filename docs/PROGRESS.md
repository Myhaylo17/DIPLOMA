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

Gate results (this machine, from a run):
- `make setup && make check`: ruff, ruff format, mypy (12 files), import-linter (2 kept, 0 broken), pytest (3 passed), `tsc --noEmit`, ESLint, Vitest (3 passed in 2 files): all green.
- import-linter contracts verified to bite: a probe `import duckdb` in `engine` and a probe `common -> api` import each broke both contracts; probes removed, contracts back to 2 kept.
- `pnpm build` succeeds; Playwright smoke (`pnpm --dir web test:e2e`, Chromium) passes.
- `ci.yml` parses as YAML (jobs `python`, `web`).

Not verified:
- The GitHub Actions workflow has never run (no remote yet); `pnpm/action-setup@v4` with pnpm 12 is untested.
- The reviewer agent has not been run on this phase.
- Docker files are skeletons, untested (no docker here).
- CI does not run Playwright yet; add it with the first real pages (Phase 6).

Next:
- Run the reviewer agent on the Phase 0 diff, then merge to `main`.
- Phase 1 (Contracts + Generator): enter plan mode, present plan, wait for approval.

Blockers: none for Phase 1. `docker` before Phase 9.

Assumptions: A-001 (see `docs/assumptions.md`).
