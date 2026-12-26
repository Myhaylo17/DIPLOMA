# ADR-0009: `vehicle_days` is not materialized at tier L

- Status: accepted; superseded in part by ADR-0023 (2026-12-25): the views of tier L ran out of 4 GB on 59.8M bookings, so gold is now built in batches of `vehicle_id` at every tier. Still valid: `vehicle_days` is not stored at tier L
- Date: 2026-12-22

## Context
Tier L has hundreds of millions of vehicle-days; materializing them exceeds local disk and memory budgets (master prompt, architecture decisions).

## Decision
For tier L, gold aggregates (`gold_kpi_agg`) are computed by SQL range expansion and aggregation directly from silver `bookings` and `fleet` versions. `vehicle_days` is materialized only for tiers T, S and M. Results of both paths must agree on tiers S and M (tested).

## Consequences
- Positive: L-tier ETL fits in the configured DuckDB memory limit with spill.
- Negative: two code paths; the equivalence test is mandatory.

## Rejected alternatives
- Materialize everywhere: infeasible at L.
