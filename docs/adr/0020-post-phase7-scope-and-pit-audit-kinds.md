# ADR-0020: Work between Phase 7 and Phase 8, and PIT audits for cost rules and fleet

- Status: accepted
- Date: 2026-12-24
- Relates to: ADR-0003, ADR-0007, ADR-0017, A-029; `docs/POST_PHASE7_FEATURE_ROADMAP.md`

## Context
The roadmap proposes six features after Phase 7. The master prompt forbids features beyond the KB without the human's decision, and the KB itself lists PIT audits for `dim_tariffs`, `dim_fleet` and `dim_cost_rules` on a Must page, of which only the first exists (A-029).

## Decision (human, 2026-12-24)

### Scope before Phase 8
| Feature | Decision |
|---|---|
| F1, stage 1: audits for cost rules and fleet from the served tables | approved, first |
| F1, stage 2: `gold_vehicle_monthly` for vehicle availability | **not done**: it would change the `content_hash` of `S-42` |
| F2: change drivers, with event localisation in `experiments/e1_events.py`; G3 reported as measured, no tuning to the planted events | approved, after F1 |
| F3: factor bridge over months | open, the human has not chosen |
| F4: lever leverage and target solver | only after the E4 result in Phase 8 |
| F5 report, F6 data trust | after Phase 8, without multi-batch changes of `content_hash` |
| LLM text, automatic optimiser, ML forecasting, upload UI, accounts | rejected |

F2 to F6 go beyond the KB; this ADR is the record of the approval (`docs/KNOWLEDGE_BASE.md` is not edited). Each feature is built on its own branch and reaches `main` only with the human's "ok".

### The two audits
- **Cost rules.** Naive = the current rule (`is_current`) applied to all history, for the variable costs (per rental and maintenance share) **and** the fixed costs per available day. The point-in-time side is the stored `variable_costs` and `fixed_costs` of gold. The formula repeats `etl/sql/gold.sql` cell by cell, with the same rounding; a test requires that the formula with the version valid on the day reproduces gold to the cent.
- **Fleet.** Naive = history attributed to the vehicle's current class and branch, instead of those on the rental date. Stage 1 covers bookings; vehicle availability (also named in A-029) needs the stage 2 table and is left out. The page says so. A vehicle that left the fleet has no `is_current` row, so its **latest version** counts as today's (roadmap, F1; in `S-42`: 47 vehicles, 4,412 completed bookings, 28.6M UAH).
- **Relative distortion** is `(naive - PIT) / |PIT|` for every audit, so that it keeps the sign of the difference where the value is a loss. The tariff figures do not change: revenue is never negative.
- **Where it lives.** The profile declares each audit with a `kind`; `versioned_rate` (the existing tariff audit) is the default, so that entry does not change. The service builds SQL per kind from allow-listed identifiers. No ETL step, table or `content_hash` changes.

## Consequences
- Positive: the KB page gets its three tabs; no rebuild of any database.
- Negative: the cost formula exists twice (`gold.sql` and the audit query); only the invariant test keeps them equal. The fleet audit does not show the effect of vehicle moves on utilization.

## Rejected alternatives
- Publishing naive values as gold columns: changes `content_hash` and the data version.
- Computing the naive side in Python from fact rows: a second implementation of proration and cost rules.
