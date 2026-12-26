# ADR-0023: Gold is built in batches of `vehicle_id` at every tier

- Status: accepted (approved by the human, 2026-12-25)
- Date: 2026-12-25
- Relates to: ADR-0009 (replaces how tier L computes gold; its decision not to store `vehicle_days` at tier L stays), ADR-0006, ADR-0012

## Context
KB §4.4 wants the ETL to work on tier L "with spill to disk". ADR-0009 declared the proration chain (`fleet_days`, `maint_days`, `rental_pieces`, `vehicle_days`) as `TEMP VIEW`s there. The first run on `L-42-a4634ac0` (59.8M silver bookings, 51.1M of them completed) failed after 11 minutes: `failed to pin block of size 256.0 KiB (3.7 GiB/3.7 GiB used)`.

A view stores nothing, so DuckDB expands the whole chain into one query. That query holds at the same time the join of rentals with days (about 230M pieces), two window functions per booking over them, `fleet_days` twice (about 300M rows) and a full outer join of both sides. Each of these operators can spill, but every one keeps some blocks pinned in memory, and together they need more than `memory_limit` allows.

## Decision
- Vehicles are cut into contiguous ranges of `vehicle_id` with about `gold_batch_rows` rows each (vehicle-days plus rental-days, default 5,000,000). The chain runs for one range at a time in `TEMP TABLE`s; only the sums per day, class and branch are kept and folded into `vehicle_day_sums`.
- All tiers use this path. `materialize_vehicle_days` only decides whether the rows of each batch are also kept for silver (T, S and M: yes, L: no).
- `memory_limit` stays at 4 GB. A batch never splits a vehicle, so it never splits a rental, a fleet version or a vehicle-day.
- The result cannot depend on the batches: sums are exact decimals (ADR-0006) and the integrity checks are counted per batch and added up.

## Consequences
- Positive: the memory for gold depends on the batch, not on the fleet. One path instead of two. `content_hash` of `S-42` (`cc6e01ce63bbe38a`) and `M-42` (`73f35bb19ae00a50`) is unchanged; S has 1 batch, M 11, L 105. A test compares one batch, some batches and one batch per vehicle in both modes.
- Positive: tier M spills less. Figures per tier: `experiments/results/e5_table.md`.
- Negative: the completed rentals are sorted by vehicle once, and the chain has a loop in Python instead of one statement.
- Outside gold nothing changes: the gate, silver and the hashes still sort whole tables and spill to disk at tier L.

## Rejected alternatives
- Raise `memory_limit` to 16 GB: the need would still grow with the data; the human decided to keep 4 GB.
- Batches by month: a rental or a maintenance window can cross the border, and the largest-remainder split needs the whole rental.
- Batches by class and branch: a vehicle can change its segment, and the segments differ in size.
