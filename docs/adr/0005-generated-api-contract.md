# ADR-0005: API contract is generated, not hand-synced

- Status: accepted
- Date: 2026-12-22

## Context
Backend (FastAPI/Pydantic) and frontend (TypeScript) must not drift (KB §5, §6).

## Decision
FastAPI emits OpenAPI. `docs/openapi.json` is committed and checked for drift in CI. `openapi-typescript` generates `web/src/api/generated/`; that directory is never edited by hand (enforced by the `guard.py` hook).

## Consequences
- Positive: a schema change breaks the build on the side that did not follow.
- Negative: a regeneration step after every API change (`make` target).

## Rejected alternatives
- Hand-written TS types: drift.
