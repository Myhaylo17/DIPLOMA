# ADR-0004: SCD2 is derived from source snapshots and events

- Status: accepted
- Date: 2026-12-22

## Context
Real source systems keep only current state. E2 (point-in-time audit) is meaningful only if the pipeline has to reconstruct history (KB §3, §4.4).

## Decision
Tariffs and cost rules arrive as daily full snapshots; the fleet arrives as an event log. ETL derives versions with `valid_from`, `valid_to`, `is_current`. The "naive" method joins to the latest snapshot; the PIT method joins on the interval. The generator also writes `*_versions_true.parquet` as ground truth to compare against.

## Consequences
- Positive: reproduces the real pain point; derived SCD2 can be checked exactly against truth.
- Negative: ETL must implement snapshot diffing and event folding.

## Rejected alternatives
- Generator emitting ready-made SCD2: makes E2 trivial and hides the ETL work.
