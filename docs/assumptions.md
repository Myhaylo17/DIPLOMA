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
- Decision: cancellations are decided before capacity. Cancelled and no-show rows get a random vehicle of the segment but block nothing, so checks V2 and R03 consider only `completed` rows.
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
- Decision: expected starts are `demand * (1 - B(n, a))` with `n` = available vehicles (continuous) and `a` = offered vehicle-days per day. The loss system is insensitive to the duration distribution, so tier S matches the simulation within 0.3% (completed 206,774 realised vs 206,063 expected). Tier T (about 4 vehicles per segment) realises about 4-5% more rentals than expected because `n` is an integer in the simulation and the assumed maintenance share (4%) exceeds the realised one (3-4%).
- Reason: a hard capacity cap overstated blocking at small scale; Erlang-B removes the bias for S and above. The remaining T bias stays inside the ±10% tolerance and is reported by `verify`.
- Date: 2026-12-22
- Status: open.
