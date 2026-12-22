# ADR-0002: Package layout

- Status: accepted
- Date: 2026-12-22

## Context
KB §7 lists top-level directories (`etl/`, `api/`, `engine/`, ...). Installing those as top-level Python packages would clash with common names.

## Decision
One installable package `kpitree` in `src/kpitree/` with subpackages `common`, `contracts`, `generator`, `etl`, `quality`, `metrics`, `engine`, `api`. The frontend lives in `web/`. KB §7 directories map 1:1 to these subpackages. Non-code assets stay at the repo root: `profiles/`, `metrics/registry.yaml`, `experiments/`, `docs/`.

## Consequences
- Positive: namespaced imports (`kpitree.engine.lmdi`), enforceable boundaries (ADR-0003).
- Negative: KB §7 paths differ cosmetically (`src/kpitree/engine/` instead of `engine/`).

## Rejected alternatives
- Many top-level packages named `etl`, `api`, `engine`: name clashes, no single install unit.
