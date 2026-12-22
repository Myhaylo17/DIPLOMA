# Assumptions

Format: id, question, decision, reason, date. Add a row when a requirement is ambiguous and you take the smallest reasonable interpretation.

## A-001: meaning of `dpu_per_day`
- Question: the KB does not define `dpu_per_day`.
- Decision: depreciation per available vehicle-day (not per rented day).
- Reason: smallest interpretation consistent with `fixed_daily_overhead` being per available vehicle-day and with the margin decomposition in KB §4.1.
- Date: 2026-12-22
- Status: open, confirm with the supervisor.

## A-002: tier "target bookings" counts completed rentals
- Question: the KB tier formula gives a booking count; the generator also emits cancelled and no-show rows.
- Decision: the target applies to `completed` rentals (the rows that earn revenue). Cancelled and no-show rows come on top (about 17% more rows at tier S).
- Reason: utilisation and revenue depend only on completed rentals, so the target is comparable with the KB formula. `verify` prints both counts.
- Date: 2026-12-22
- Status: open.

## A-003: variable cost is recognised on the pickup day
- Question: when is `variable_cost_per_rental` booked?
- Decision: on the day of pickup, per completed rental. Revenue is prorated by day over the rental, depreciation and overhead per available vehicle-day.
- Reason: the cost is incurred when the rental starts (cleaning, handover); proration of revenue follows KB §4.1.
- Date: 2026-12-22
- Status: open.

## A-004: cancelled and no-show rows occupy no capacity
- Decision: cancellations are decided before capacity. Cancelled and no-show rows get a random vehicle of the segment but block nothing, so checks V2, V5, V6 and rule R03 consider only `completed` rows (cancelled rows can sit on a vehicle that is in maintenance; the KB does not forbid it).
- Reason: a cancelled booking releases the vehicle; modelling the blocked window would need cancellation-time dynamics that the KB does not specify.
- Date: 2026-12-22
- Status: open.

## A-005: extract semantics
- Decision: `extract_seq = (extract_day << 22) | row_in_day` (monotone, gaps allowed); `extract_ts` is the local midnight after the pickup day. Defect rows are appended after the clean rows of their day, so they get later sequence numbers than their source.
- Reason: gives the incremental ETL a watermark and gives R01 a defined "later duplicate".
- Date: 2026-12-22
- Status: open.

## A-006: Pandera schemas deferred to Phase 2
- Decision: Phase 1 declares one Arrow schema per table in `kpitree.contracts.schemas` and checks files against it (V1). Pandera models, which need polars/pandas frames, are added with the ETL in Phase 2.
- Reason: `contracts` must stay free of heavy frame libraries (ADR-0010) and the generator never builds frames. This deviates from `.claude/rules/generator.md` ("Arrow + Pandera") until Phase 2.
- Date: 2026-12-22
- Status: open, log in the Phase 1 gate report.

## A-007: calibrated parameters are all `assumed` in this repository
- Decision: `calibration.defaults.yaml` marks every parameter group `source: assumed` (seasonality, hourly profile, weekday index, lead time, cancellation, rental duration, class and branch shares). `kpitree-gen calibrate` can overwrite hourly profile, weekday index, seasonality (Munich), lead time and cancellation curve (Hotel Booking) with `source: real` when the human places those files under `data/external/`. Nothing is downloaded.
- Reason: no real files are available to the agent; the KB forbids presenting assumed numbers as measured.
- Date: 2026-12-22
- Status: open.

## A-008: fluid model uses Erlang-B blocking; small tiers carry a known bias
- Decision: see ADR-0011. Expected starts are `demand x (1 - B(n, a))`, `n` the available vehicles (continuous), `a = demand x mean_days`.
- Measured: tier S realises 206,549 completed rentals against 206,063 expected (+0.2%); tier M is +2.3% against the target. Tier T (about 4 vehicles per segment) realises 4-6% more rentals than the target and a utilisation 0.015-0.045 above 0.65, because vehicles are integers and a returning vehicle can serve a request on its return day.
- Tier T therefore uses 57 vehicles instead of the 60 of the first plan, so that all eight tested seeds stay inside the tolerances (bookings 10%, utilisation 0.05). The target of 2,000 completed rentals is unchanged.
- Date: 2026-12-22
- Status: open.

## A-009: defect copies other than R01 and R03 are cancelled rows
- Decision: copies for R02, R04, R05, R06 and R07 get status `cancelled` and a cancellation time one minute after booking; R03 copies stay `completed` (the rule needs a completed overlap). Rows with a planted price override are never copied, and R03 copies keep the tariff price.
- Reason: with an ordered reference checker each injected row fires exactly its own rule (tested). A completed copy with an invalid time window would also overlap its source and fire R03. The consequence is that the DQ gate sees these defects on rows that would not earn revenue; R01 and R03 cover the revenue-bearing case.
- Date: 2026-12-22
- Status: open.

## A-010: calibration gaps
- Decision: `calibrate` fits Munich (hourly profile, weekday index, seasonality per observed day, smoothed with a circular (1, 2, 1) / 4 kernel) and Hotel Booking (lead time, cancellation curve, arrival-month seasonality, smoothed). Cornell and Getaround class shares are not implemented; they stay `assumed`.
- Reason: the column layout of those two sources is unverified and no file is available.
- Date: 2026-12-22
- Status: open.
