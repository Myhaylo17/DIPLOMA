# ADR-0007: Metadata-driven metrics layer

- Status: accepted
- Date: 2026-12-22

## Context
The system must support at least two domains (`car_rental`, `hotel_bookings`) with zero code changes in the UI or engine (KB §1.1).

## Decision
`metrics/registry.yaml` and `profiles/*.yaml` are validated by Pydantic models at startup. SQL is generated from them with identifier allow-lists built from the YAML and bound parameters for values. Request input never becomes an identifier.

## Consequences
- Positive: domain knowledge lives in data; injection surface is closed by construction.
- Negative: a small SQL generator and its tests are required (Phase 3).

## Rejected alternatives
- Hard-coded SQL per domain: no universality, domain strings in code.
