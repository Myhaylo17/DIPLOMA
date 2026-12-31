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

## A-006: Pandera schemas deferred to Phase 2 (closed in Phase 2)
- Decision: Phase 1 declares one Arrow schema per table in `kpitree.contracts.schemas` and checks files against it (V1). Pandera models, which need polars/pandas frames, are added with the ETL in Phase 2.
- Reason: `contracts` must stay free of heavy frame libraries (ADR-0010) and the generator never builds frames. This deviates from `.claude/rules/generator.md` ("Arrow + Pandera") until Phase 2.
- Date: 2026-12-22
- Status: closed in Phase 2. Pandera (polars) schemas are derived from the Arrow contracts in `kpitree.quality.contracts` (not in `kpitree.contracts`, which must not import polars, ADR-0010). Bronze validates every raw batch and silver bookings against them; a violation fails the batch.

## A-007: calibrated parameters are all `assumed` in this repository
- Decision: `calibration.defaults.yaml` marks every parameter group `source: assumed` (seasonality, hourly profile, weekday index, lead time, cancellation, rental duration, class and branch shares). `kpitree-gen calibrate` can overwrite hourly profile, weekday index, seasonality (Munich), lead time and cancellation curve (Hotel Booking) with `source: real` when the human places those files under `data/external/`. Nothing is downloaded.
- Reason: no real files were available when the generator was built; the KB forbids presenting assumed numbers as measured. The hotel file has been here since E6 (Phase 7), but calibration was not run with it: that would change all synthetic data and their stored results.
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

## A-011: batch semantics and global DQ judgement
- Question: KB §3.9 has one `batches` row per ETL run; KB §3.10 asks for idempotency by watermark. When does a rejected row "belong" to a batch?
- Decision: one run appends at most one bronze batch; DQ, silver and gold are rebuilt from all of bronze each run (ADR-0013). A quarantine record carries the row's bronze batch and the batch whose run first rejected it. A run with no new rows records status `noop` and no batch id. `make etl` replays the extract quarterly (`STEP=quarter`, 13 batches at tier S: 12 quarters plus the rows extracted on the morning after the window); `STEP=` gives one batch.
- Reason: R03 and R01 cannot be judged per batch (see ADR-0013); the replay gives the Data Quality page batches to choose from.
- Date: 2026-12-22
- Status: open.

## A-012: R08 band is asymmetric
- Question: KB §3.11 says "price differs materially from tariff x days" without a threshold.
- Decision: a price is normal inside `[tariff x billing_days x (1 - 0.15) - 0.01, tariff x billing_days + 0.01]`: promotions up to 15% are business as usual, any surcharge is not. `billing_days = max(1, round((end_ts - start_ts) / 24 h))`. Thresholds live in `EtlConfig`.
- Reason: a symmetric threshold cannot separate a +30% override on a 15% promotion (net +10.5%) from a plain 15% promotion. Measured: R08 recall and precision 1.0 against the planted overrides on T (11) and S (1,255).
- Date: 2026-12-22
- Status: open.

## A-013: proration, cost timing and complete periods
- Decision: a completed rental is cut at local (Europe/Kyiv) midnights; each piece gets revenue in proportion to its duration, in integer cents by largest remainder (ties: earlier day), so the pieces add up to `price_total` exactly. `rented_days = rented hours / day length` (23, 24 or 25 h). `available_days` = (hours in the fleet - hours in maintenance) / day length. Costs use the cost-rule version valid on the day the cost occurs: per-rental cost on the pickup day (A-003), maintenance % on the revenue day, fixed costs per available vehicle-day; rounded to cents per (day, class, branch) cell. `bookings_count` and `cancelled_count` count pickups in the period by the booked segment.
- The as-of date is the last day every source is complete: `min(last tariff snapshot, last cost snapshot, local date of the last extract_ts - 1)`, because the bookings of day d arrive in the extract after d (A-005). `gold_kpi_agg` holds complete months only (first data day on or before the 1st, as-of date on or after the last day), so periods are never compared at partial length; rentals that run past the as-of date stay in `vehicle_days` (and in the revenue reconciliation) but not in gold.
- Reason: KB §3.10 asks for proration by calendar day, KB §4.1 for comparable periods.
- Date: 2026-12-22
- Status: open.

## A-014: `gold_kpi_daily` in addition to `gold_kpi_agg`
- Question: KB §3.9 lists only the monthly `gold_kpi_agg`, but the Overview page needs a weekly curve and sparklines (KB §6.4) and the master prompt forbids reading raw rows for the UI.
- Decision: gold also holds `gold_kpi_daily` (day x class x branch, same measures); `gold_kpi_agg` is its monthly sum.
- Reason: smallest pre-aggregate that serves both; at tier S it has 49,320 rows (measured, `S-42-92bad0d5`).
- Date: 2026-12-22
- Status: closed 2026-12-22, accepted by the human at the Phase 2 gate; `gold_kpi_daily` is an official gold table for daily series and sparklines (KB §3.9).

## A-015: R03 compares pairs, not an accepted set
- Decision: a completed rental is rejected when any other remaining completed rental of the same vehicle that was booked earlier (tie: lower `booking_id`) overlaps it. A row already rejected by an earlier rule is not considered.
- Reason: KB §3.11 and the generator spec say "quarantine the later-booked one". A greedy accepted-set walk would differ only for chains of three or more overlapping rentals, which the generator does not inject. Known consequence (reviewer, Phase 2): in a chain A < B < C where B overlaps both and C does not overlap A, C is rejected because of B although B is rejected too.
- Date: 2026-12-22
- Status: open.

## A-016: available vehicle-days exclude maintenance
- Question: KB §4.1 defines `A` as "fleet x calendar days in the period"; the generator (Phase 1, `available_days` = in-service vehicle-days) and the ETL subtract hours in maintenance.
- Decision: keep in-service days (fleet hours minus maintenance hours) for `available_days`, utilisation and fixed costs, so gold and `expected_gold` measure the same thing. Measured share of fleet hours in maintenance: 3.64% at tier S (`S-42-92bad0d5`), 3.66% at tier M (`M-42-f1f021f5`).
- Reason: a vehicle in maintenance cannot be rented, so utilisation over calendar days would mix demand and maintenance. Proposed KB wording for the human: "A = in-service vehicle-days (fleet x calendar days minus maintenance)".
- Date: 2026-12-22
- Status: closed 2026-12-22, accepted by the human at the Phase 2 gate; KB §4.1 is to say "A = available in-service vehicle-days (Total Fleet-Days minus Maintenance-Days)" and that U is the operational utilisation of the available fleet.

## A-017: Laspeyres and Paasche as single-factor substitutions
- Question: KB §4.2 calls Laspeyres and Paasche "path dependent".
- Decision: Laspeyres switches one factor at a time from the base (`V(x_k^T, x_-k^0) − V^0`), Paasche one factor at a time back from the comparison period. Both leave the interaction as a residual and do not depend on the order of factors (E3: largest 24-order spread 2.4e-13 and 1.2e-12 of the scale). The path-dependent method is sequential (chain) substitution, which E3 reports separately (largest 24-order spread 7.9e3 of the scale with zeros).
- Reason: these are the textbook index-decomposition definitions (Ang 2004); the path dependence the KB means belongs to chain substitution.
- Date: 2026-12-22
- Status: open, for the human (wording in KB §4.2 and the thesis).

## A-018: E1 event mapping and normalisation
- Decision: each planted event is compared as "month before the event start" versus "first event month", on the metric, factor and scope its `factor_affected` names (G1 price SUV x BR01-03, G2 capacity BR01, G3 utilization BR03, G4 demand mix all, G6 profit price PREM x BR03-04, G7 profit variable rate all). G5 (seasonality) is the background of every comparison and is not scored. The KB error `|found − planted| / |dV|` is reported, and next to it the error relative to the planted effect.
- Reason: with offsetting factors `|dV|` can be far smaller than the event's effect (G7: effect −1.53M, dV −94k), which inflates the KB ratio although the effect is recovered (1.78% of the effect).
- Measured (preliminary, `S-42-92bad0d5`): KB ratio G1 1.20%, G2 38.47%, G3 11.23%, G4 1.73%, G6 14.81%, G7 28.77%; relative to the effect 2.99%, 7.74%, 13.83%, 21.81%, 7.57%, 1.78%; sign right for all six. G2: the planted fleet matches (256.26 vehicles in August in both), but `expected_gold` subtracts the expected maintenance share while gold subtracts realised maintenance (BR01 available days July 4,191 vs 4,082, August 7,526 vs 7,626), so part of the gap is maintenance noise (A-016).
- Measured on tier M (Phase 8, `experiments/results/e1_events_M-42-f1f021f5.md`): KB ratio G1 0.39%, G2 152.19%, G3 7.48%, G4 2.55%, G6 19.48%, G7 13.08%; relative to the effect 1.05%, 4.88%, 8.95%, 26.78%, 6.14%, 1.06%; sign right for all six. More data do not bring the KB ratio to its target.
- Date: 2026-12-22
- Decision of the human (2026-12-26): the thesis reports both errors side by side, relative to the change of the metric (KB) and relative to the planted effect, as in `experiments/results/figures/e1_planted_events.png`. The months stay as they are.
- Status: closed 2026-12-26

## A-019: PIT audit scope in Phase 3
- Decision: the engine and the metrics layer implement the PIT audit for "quantity x versioned rate" (tariffs: billing days x price per day, completed bookings, by booking date). Audits of `dim_fleet` (segment attribution) and `dim_cost_rules` come with the `/audit/pit` endpoint in Phase 5.
- Reason: E2 needs the tariff audit; the other two have a different shape and no consumer before the API.
- Date: 2026-12-22
- Status: open

## A-020: price in the elasticity model
- Question: KB §4.3 regresses on "the price in effect" `P_sm` without saying whether that is the tariff or the realised price.
- Decision: `P = revenue / rented days` per segment and month, the decomposition's price factor `P_i` (profile `whatif.elasticity`). It is defined for any profile with revenue and quantity, with no join to a tariff table.
- Reason: smallest generic choice. An exploratory probe with the day-weighted tariff instead of the realised price gave the same verdict on `S-42-92bad0d5` (SUV out, the other four in). It is not part of the repository runs, so no figures are quoted.
- Date: 2026-12-22
- Status: open

## A-021: What-If baseline is the last 12 months, repeated
- Decision: the baseline is the last 12 complete months of `gold_kpi_agg` per segment, and the horizon is the same calendar months one year later (seasonal naive, no trend). Levers apply from the first horizon month. Profile `whatif.baseline_months` (at most 12) shortens it.
- Reason: KB §4.3 names no forecast model. Seasonal naive keeps G5 (seasonality) in the fan and reproduces gold exactly with no levers.
- Date: 2026-12-22
- Status: open

## A-022: what "outside the historical range" means
- Question: KB §4.3 flags a lever "outside the range of historical changes the model was estimated on" (example: SUV +18 % against ±12 %).
- Decision: for each class, the minimum and maximum of `ln P` net of the segment and month effects (the residual of `ln P` on the model's dummies). A price lever value `p` is extrapolation when `ln(1+p)` is outside that range, intersected over the classes it applies to. On S-42 the SUV range is −9.5 % to +10.7 %, so SUV +18 % is flagged. Only price levers carry the flag: demand, fleet and cost levers have no estimated parameter.
- Reason: the fixed effects absorb the segment level and the common inflation drift, so the residual range is the variation that identifies the slope. Raw `ln P` also includes the segment level and the inflation drift, so its range would be wider and flag less.
- Date: 2026-12-22
- Status: open

## A-023: which costs the levers move
- Decision:
  - Variable costs are split into the maintenance share × revenue (the PIT rate, averaged over the days of each month) and a per-rented-day rest. Fixed costs are charged per available day.
  - The price lever therefore raises maintenance cost with revenue. The fleet lever raises fixed costs. The cost lever "Operating Costs Δ" scales every cost (variable and fixed, including depreciation) and never revenue.
  - Two levers of the same kind on one segment combine multiplicatively.
  - The per-rental cost is charged per rented day, which assumes a constant mean rental length.
- Reason: smallest model that keeps the history exact with no levers and does not count maintenance twice. KB §4.3 says only that the cost lever moves profit and margin, not revenue.
- Date: 2026-12-22
- Status: open

## A-024: tornado and probability outputs
- Decision:
  - Tornado: each lever value (each class, branch, or the global value) at −10 % and +10 % with the others at baseline. Evaluated at the point estimate without noise, for both revenue and profit, and ranked by the profit spread.
  - `P(Δ > 0)` is reported for revenue and for profit. The UI label "Probability Profit > 0" (KB §6.6) means `P(Δ profit > 0)`, the probability that the scenario beats the baseline.
- Reason: KB §4.3 says "the effect of changing each lever by ±10 %" without naming the reference point. Around the baseline, the bars do not change while the user moves other sliders.
- Date: 2026-12-22
- Status: open

## A-025: SUV elasticity is biased by the planted G4 shift
- Question: should the What-If model control for class-specific demand shifts?
- Decision: keep the KB §4.3 model (month effects shared by all classes) as the service default.
  - On `S-42-92bad0d5` the SUV estimate is −0.06 against a true −0.90 (4.8 SE): G4 (SUV demand ×1.20, ECON ×0.95 from month 17) follows G1 (SUV price +8 % from month 14). ECON is biased the other way.
  - Coverage with the KB model: 4 of 5 classes on S-42, S-1, S-2 and S-4; 3 of 5 on S-3 and M-42.
  - Class × month effects (sensitivity option) cover 4, 2, 3, 5, 3 and 5 of 5 on the same runs: unbiased for G4, but attenuated on tier S. ADR-0016 has the table.
  - With about 10 clusters per class the clustered standard errors are too small; on synthetic panels the coverage is below 95 % (the engine test bounds it at 0.82).
  - The SUV estimate is near 0 or positive on every run (from −0.061 to +0.168), so in the demo a SUV price rise shows no volume loss.
- Reason: the human accepted 4/5 with the SUV explanation at the Phase 4 plan. Controlling for the planted events themselves would use ground truth.
- Date: 2026-12-22
- Human decision (2026-12-22, Phase 4 gate):
  - The gate "at least 4 of 5" is judged on the demo run `S-42-92bad0d5`. S-3 and M-42 (3 of 5) stay documented as a limitation: the G1 + G4 bias, and the smaller standard errors on M, which make the bias significant for ECON too.
  - The system keeps one model, the KB §4.3 model, for every tier; there is no split between S and M.
  - The KB model and class × month effects are compared by holdout WAPE in Phase 8 (E4).
- Comparison (E4, 2026-12-25, `experiments/results/e4_summary.md`), WAPE over 12 held-out months on six data sets: for revenue the KB model is better on four (M-42, S-1, S-3, S-4) and class × month effects on two; for profit it is the other way round. The differences are at most 0.8 points for revenue and 4.8 for profit. No reason to change the model of the application.
- Status: closed 2026-12-22 (decision above); the comparison was made in E4.

## A-026: Overview quadrants split at the medians
- Question: KB §6.4 names the quadrants Stars, Volume Trap, Underused Potential and Laggards but not where they split.
- Decision: an axis is high at or above the median of that axis over the segments with revenue in P1; x is utilisation and y is margin. The names come from the profile (`overview.matrix.quadrants`).
- Reason: the median needs no tuning and always yields both halves; the thresholds are returned with the points, so a different rule is a profile or service change only.
- Date: 2026-12-22
- Human decision (2026-12-22, Phase 5 plan): accepted with "go".
- Status: closed

## A-027: periods in the API
- Question: KB §5 lists `period_from` and `period_to` but every page compares two periods (P0 vs P1).
- Decision: P1 is `[period_from, period_to)` and P0 is `[base_from, base_to)`, both half-open dates in `Europe/Kyiv`. Without dates P1 is the last complete month and P0 the month before. A period given with only one end is an error (`invalid_period`).
- Reason: the smallest extension of the KB names; half-open matches the metrics layer and avoids inclusive end-of-month arithmetic.
- Date: 2026-12-22
- Human decision (2026-12-23, Phase 5 gate): confirmed, final contract for Phase 6.
- Status: closed

## A-028: filters as a JSON query parameter
- Decision: `filters` is one query parameter holding a JSON object `{"class": ["SUV"]}`; keys of the profile's dimensions only. In an explain key the same selection is written `class@SUV,ECON+branch@BR01` with percent-encoded values.
- Reason: `Record<string, string[]>` has no native form in a query string; one JSON parameter keeps the OpenAPI contract and the URL search params of the UI simple.
- Date: 2026-12-22
- Human decision (2026-12-23, Phase 5 gate): confirmed, final contract for Phase 6.
- Status: closed

## A-029: the PIT audit covers tariffs only in Phase 5
- Question: what is the "naive" value for `dim_fleet` (segment attribution) and `dim_cost_rules`?
- Decision: `/audit/pit` serves the audits the profile declares; the profile declares `tariffs` (billing days × price per day, KB §4.4 E2). The other two audits wait for the human's definition of the naive method.
- Reason: A-019; a definition invented here would be an unchecked number on a Must page.
- Date: 2026-12-22
- Human decision (2026-12-22, Phase 5 plan): tariffs only, accepted with "go".
- Human decision (2026-12-23, Phase 5 gate): no code for the other two audits in Phase 5. The agreed "naive" method for later:
  - `dim_cost_rules`: join every historical booking to the current rule (`is_current = true`) as of the report date, instead of the point-in-time version on the booking date.
  - `dim_fleet`: attribute historical bookings and vehicle availability to the vehicle's current (`is_current = true`) `class_id` and `branch_id`, instead of the point-in-time state on the rental date.
- Status: closed for Phase 5; the two audits are implemented in a later phase with the definitions above
- Human decision (2026-12-24, ADR-0020): build both audits from the served tables only. The current cost rule applies to variable costs **and** to fixed costs per available day. The fleet audit covers bookings; vehicle availability is left out, because it needs a new gold table that would change `content_hash`.
- Implementation (2026-12-24): a vehicle that left the fleet is attributed to its latest version; relative distortion is divided by `|PIT|` (ADR-0020).

## A-030: scenarios are append-only
- Decision: `POST /whatif/scenarios` simulates and stores the result with the data version; a name is unique within a profile (409 otherwise). There is no update or delete endpoint.
- Reason: KB §5 lists read and save only; a stored result must stay the one the user saw. A scenario whose data version differs from the live one is returned with `stale: true`.
- Date: 2026-12-22
- Change (2026-12-24): the version names the content, so publishing the same data again keeps scenarios current (ADR-0017, amendment).
- Change (2026-12-26, human decision): a saved scenario can be renamed (`PATCH /whatif/scenarios/{scenario_id}`) and deleted (`DELETE`). The stored result still cannot change: a rename touches only the name, and the result, data version, creation time and place in the list stay as saved. A deleted scenario is gone for good and its name is free again. Both work within one profile. A name has 1 to 80 characters, no control characters, and spaces around it are dropped; the same rule holds for saving. The file schema is unchanged.
- Status: open

## A-031: data version and the Monte Carlo seed
- Decision: `data_version` is the modification time and size of `analytic.duckdb` (changes whenever the ETL publishes). The Monte Carlo seed uses the `content_hash` of `etl_meta` instead, so the same data published twice gives the same numbers.
- Reason: a stat is cheap and needs no connection; the content hash makes results reproducible across machines.
- Date: 2026-12-22
- Change (2026-12-24): `data_version` is the start of the content hash; time and size are used only where a database has no hash and to notice a file replaced during opening (ADR-0017, amendment).
- Status: open

## A-032: numbers in JSON are float64
- Decision: money and ratios are JSON numbers computed in `engine/` with float64 (CLAUDE.md); the decomposition response carries `residual` and `relative_residual` so the exactness is visible.
- Reason: the UI formats numbers; strings would have to be parsed everywhere. The gold tables stay `decimal128(12,2)`.
- Date: 2026-12-22
- Status: open

## A-033: Could endpoints are not built
- Decision: `POST /ingest/upload` and `GET /batches` (KB §5, priority Could) are not part of Phase 5; a test asserts that no `ingest` or `batches` path exists.
- Reason: Could-priority work starts only with the human's approval (CLAUDE.md).
- Date: 2026-12-22
- Human decision (2026-12-22, Phase 5 plan): out of Phase 5, accepted with "go".
- Human decision (2026-12-28): the upload is approved and built (ADR-0026). `GET /batches` is still not built.
- Status: closed

## A-034: Health Score SLA line
- Decision: the SLA line of the Data Quality page is 98 % (`HEALTH_SLA` in `metrics/quality.py`).
- Reason: KB §3.11 marks 98 % as an assumption (📌). The demo run has 97.09 % because 3 % of the rows are defects by design.
- Date: 2026-12-22
- Status: open

## A-035: tree tooltip without P0 and P1 for factor nodes
- Question: KB §6.2 asks for "P0 → P1" in the tooltip of every tree node, but `/decomposition` returns `base` and `comparison` only for metric nodes (`null` for factors).
- Decision: the API stays as it is in Phase 6. The tooltip of a factor node shows the effect, the share of the parent's change and the formula, and says that levels are returned for metrics only.
- Reason: `S_i`, `P_i`, `c_i`, `a_i` and `f_i` are defined per segment and have no single level; `A` and `U` do, so an API extension for those two is possible later.
- Date: 2026-12-23
- Human decision (2026-12-23, Phase 6 plan): confirmed.
- Status: open for a later API extension (`A`, `U`)

## A-036: the PIT discrepancy search covers the 100 largest rows
- Decision: `/audit/pit` returns at most 100 discrepancies (`top`). The page asks for 100, searches in them and says so next to the table.
- Date: 2026-12-23
- Human decision (2026-12-23, Phase 6 plan): confirmed.
- Status: closed

## A-037: presentation of changes
- Decision: a relative change is a percentage up to ten times the base and a ratio above it (`×360`); against a zero or negative base it is `n/m`. The change of a share (utilisation, margin) is shown in percentage points, not as a percentage of a percentage.
- Reason: on `S-42-92bad0d5` the default pair (November to December 2025) has a profit base of 9,835 UAH, so the API's `change_pct` is 359.4 (35,940 %).
- Date: 2026-12-23
- Status: open

## A-038: zero on a logarithmic axis
- Decision: the order-spread chart of Methods Lab draws values below 1e-12, including an exact 0, at the floor 1e-12. An exact 0 is labelled `0 (exact)`; a value between 0 and the floor keeps its own number in the label.
- Reason: a logarithmic axis has no zero; without the floor the bar of the exact method would disappear.
- Date: 2026-12-23
- Human decision (2026-12-23, Phase 6 plan): floor and label requested by the human.
- Status: closed

## A-039: display names of branches
- Decision: the profile gives every branch id the city of `dim_branch` as its display name (`dimensions.branch.value_labels`: BR01 Kyiv, BR02 Lviv, BR03 Odesa, BR04 Dnipro, BR05 Kharkiv, BR06 Zaporizhzhia, BR07 Vinnytsia, BR08 Poltava, BR09 Chernivtsi). Screens show the name; pickers and Excel reports show the name and the id. The database, the API parameters, the links and the `explain_key`s keep the ids, so the hash of the demo data does not change. Raw records and quarantine reasons keep ids as well: they show what was received.
- Reason: requested by the human. The data are synthetic, so no conclusion about a real city follows from the numbers.
- Corrected after the Phase 7 audit (M6): the first version named BR06, BR07 and BR08 differently from the generator, which does give every branch a city. A test now compares the names with the generator. Tier M has branches from BR10 on that show their id.
- Date: 2026-12-23
- Status: closed

## A-040: density of tooltips
- Decision: a tooltip has a heading and two to five aligned figures. Formulas, SQL and lineage are only in the Explain drawer. A line about trust appears only when something is wrong (a residual that is not zero). This departs from KB §6.2, which asks every tooltip to say how much, where from and how far to trust.
- Reason: requested by the human after using the application: the three-part tooltips hid the chart. What was cut is still one click away (Explain) or stands on the page itself (residual, stated intervals, the note about the model).
- Date: 2026-12-23
- Status: closed

## A-041: Excel instead of CSV, and the label of the probability card
- Decision: tables are exported as a formatted `.xlsx` (`Export Excel`) instead of `Export CSV` of KB §6.6, and the What-If card is called `Probability Δ {label} > 0` instead of `Probability {label} > 0`.
- Reason: requested by the human. The probability is about the change against the baseline, not about the level.
- Date: 2026-12-23
- Status: closed

## A-042: currency of the hotel booking file
- Question: the file has no currency column.
- Decision: rates are shown in euro (`currency: {code: EUR, symbol: "€"}` in `profiles/hotel_bookings.yaml`).
- Reason: both hotels are in Portugal. The amounts are not converted, so only the symbol depends on this.
- Date: 2026-12-23
- Status: open, check against the data article before citing amounts.

## A-043: complete months of a flat booking file
- Question: which months of a file without an extract calendar are complete?
- Decision: from the month after the month of the first arrival to the last month that ends on or before the last arrival. The month of the first arrival is never complete, even when arrivals start on its first day. Nights after the last arrival are left out of the daily table.
- Reason: stays that began before the file are not in it, so their nights of the first month are missing. In `hotel_bookings` such carried-over nights were 5.3 to 6.6 % of the revenue of August to November 2015 (measured from the file by the Phase 7 reviewer), so July 2015 served as complete would overstate later growth.
- Date: 2026-12-23
- Status: closed

## A-044: repeated rows without a booking id
- Question: the hotel file has no booking id and many identical rows.
- Decision: a row identical to an earlier one is kept and counted by rule H09 (warning).
- Reason: identical bookings are possible (group reservations), and removing them would change revenue on a guess.
- Date: 2026-12-23
- Status: open

## A-045: implausible daily rate
- Question: the file has one rate far above all others. Where is the limit?
- Decision: a rate above 1000 sends the row to quarantine (rule H04 in the profile).
- Reason: an explicit, editable threshold; in this file it catches one row.
- Date: 2026-12-23
- Status: closed

## A-046: which copy of the hotel booking data
- Question: KB §2 names the Zenodo copy; other copies exist.
- Decision: E6 reads `hotels.csv` of TidyTuesday (2020-02-11) at a pinned commit; `experiments/results/e6_hotel_bookings.json` records its URL and SHA-256.
- Reason: a fixed public address that can be downloaded without an account. The data article (Antonio, de Almeida, Nunes 2019) is the source to cite.
- Date: 2026-12-23
- Status: closed

## A-047: what the lineage page leaves out of KB §6.4
- Question: KB §6.4 #7 asks for a graph down to "Metrics & UI" and a dependency card of a column.
- Decision: Phase 7 shows the graph from raw tables to metrics, the columns of every table with types and meaning, and dependencies between tables. There is no layer of KPIs and pages, and no dependencies between single columns.
- Reason: the lineage service records dependencies between tables only; column lineage would have to be written by hand for every SQL step.
- Date: 2026-12-23
- Status: open, the human decides whether to build it.


## A-048: rule R10 and the order of the error rules
- Question: KB §3.11 lists R01 to R09 and has no rule for a negative `price_total`. It asks to keep the first copy of a booking (R01) and does not say what happens when the first copy is itself defective.
- Decision: a negative `price_total` is an error (R10, quarantine), as in the hotel profile; zero is allowed. R01 runs after the row-local rules, so the first *valid* copy is kept: order R07, R10, R02, R05, R04, R06, R01, R03.
- Reason: decided by the human after the Phase 7 audit (H5). With R01 second, a corrected resend was rejected as a duplicate of the defective original and the booking was lost altogether. A negative margin stays a business fact (R09); this rule is about the amount of one booking.
- Evidence: rebuilding `S-42-92bad0d5` gives the same `content_hash` (`cc6e01ce63bbe38a…`), the same counts per rule and 0 rows for R10; the generator plants neither case.
- Date: 2026-12-23
- Status: closed

## A-049: period and cancellation flag of the hotel file
- Question: which arrival dates are plausible, and what does an unknown text in `is_canceled` mean?
- Decision: the profile rejects arrivals outside 2015-07-01 to 2017-08-31 (H10), the period stated for the data set. `1` means cancelled, `0` kept; anything else is unknown and rejected by H01.
- Reason: one mistyped year moved the window of complete months (audit H7), and any text other than `1` counted as sold (audit H6). E6 recorded arrivals from 2015-07-01 to 2017-08-31, so H10 rejects no row of that file. A repeated E6 on the same file confirmed it (0 rows for H10, 717 quarantined as before).
- Limit: a wrong year inside the period is not detected.
- Date: 2026-12-23
- Status: closed

## A-050: when a change is called localized
- Question: the KB defines the decomposition, not a threshold for "the change sits in a few segments".
- Decision: localized means that the top fifth of the segments (rounded up) carries at least 50 % of the gross movement and at least 10 points more than its own size; fewer than three segments get no verdict (ADR-0022, F3). The page says that the limits are conventions, not a test.
- Reason: a share alone would call every change localized in a business with one dominant segment.
- Date: 2026-12-24
- Status: open, the human may choose other limits.

## A-051: what a record that passes the gate would change
- Question: which KPIs would move if an error rule were switched off?
- Decision: the profile says so in an optional `quality.impact` block: the measure that takes the amount, the measures that move by an unknown size, and the payload values that make a record count. For the pilot only completed bookings count, for the hotel only those that are not cancelled.
- Reason: running the gate again needs bronze and an ETL run; the served file holds the quarantine only (ADR-0022, F1).
- Date: 2026-12-24
- Status: closed

## A-052: base and training of the scenario backtest
- Question: which past period does the simulator start from when it is tested on a known one?
- Decision: the last third of the complete months, at most 12, is the horizon; the base is the same months a year earlier, or the months right before when the data are shorter. The elasticity is estimated on the months before the horizon only. One value per lever is replayed for the whole horizon.
- Reason: 36 months give training on 24 and a test on 12, as in KB §4.4. This is not E4, which compares two models in Phase 8.
- Date: 2026-12-24
- Status: closed

## A-053: factors that have no place
- Question: Capacity and Utilization are totals of the selection in `V = Σ A · U · S_i · P_i` (KB §3). Where does their effect sit?
- Decision: nowhere. A factor whose terms are all totals of the selection is **shared**: every segment gets the same logarithm, so its part of the effect only repeats its size. The application gives such a factor its total effect, but no verdict (`shared_factor`, on the page "Not located"), no ranking of values, no tiles below the factor, and no rank in E1. The page says "One value for the whole selection. Filter by a value to see how it changed there."
- Reason: in August 2024 on `S-42-92bad0d5` (Synthetic, calibrated) branch BR01 made the whole change of the available days, yet Capacity was called systemic and BR02, whose days fell, got a positive share (audit of 2026-12-24, H-1). The formula of the KB is unchanged and still adds up to zero residual; per-segment figures of shared factors stay in the breakdown table, with this note.
- How it is recognised: from the registry (`scope: total` on every term of the factor), not from a list of names. With one segment selected the factor is located by the filter itself.
- Not decided: a measure of the change per value for shared factors ("which branch gained vehicles"). It would be a new feature.
- Date: 2026-12-24
- Change (2026-12-26): that measure exists now. `GET /decomposition/concentration` returns `shared_factor_breakdown`: for every distinct measure the shared factors use (available and rented days; room nights on the hotel profile) its value in both periods and the change, per value of one dimension. It shows the measure in its own unit, next to the effect, and is not a split of the effect: verdicts, effects and the LMDI are unchanged, and the factor stays "Not located". The dimension is the first of `segment_by` with `kind: organizational` in the profile (branch, hotel), else the first of `segment_by`. The rows add up to the total. The list is empty for a selection of one segment. In periods of different length the change includes the difference in days, as the factor does.
- Status: closed (approved by the human with the fix of H-1)

## A-054: how an uploaded file is read
- Question: the brief says "map the columns to the metric model" and leaves the reading rules open.
- Decision:
  - A row is booked in full on its date. Without a quantity column a row is one unit. Quantities are whole numbers from 1 to 1,000,000,000; negative amounts are quarantined.
  - A column has a type, a date format or a decimal separator when at least 95 % of its values fit. If more than one format or separator fits, the user chooses.
  - 1, true and yes in a status column mean cancelled only if the column name says so (cancel, refund, скасовано and the like); otherwise they mean kept. The job says which.
  - A month counts when the data cover it from the first to the last day. Since 2026-12-30 a quarantined row with a readable date covers its day too, and the pages name the months that are left out (ADR-0030). A file whose dates are all the first, or all the last, day of a month has one row per month, and every month counts. At least two months are needed.
- Date: 2026-12-28
- Status: open, the human may choose other rules.

## A-055: What-If on uploaded data
- Question: when may the simulator run on data whose prices were not set by an experiment?
- Decision: with at least 12 complete months, prices that move by at least 1 % within a segment, and an elasticity that can be estimated with a variance above zero. The page always shows that observed prices move together with demand. The standard errors are the `serial` ones (ADR-0026).
- Reason: with fewer months a season cannot be told from a reaction to the price. The hotel profile stays without What-If (KB §3.12), because it was decided for that data set.
- Date: 2026-12-28
- Status: open.

## A-056: who gets the existing account
- Question: the brief asks to link or create a user after a sign-in with a provider, but not when an address is proof enough.
- Decision: an e-mail code always proves the address. Google does for `gmail.com` and Workspace domains, as its documentation says. Facebook never does. Without proof a new account is made.
- Reason: joining accounts by an address that nobody checked would open the data sets of one person to another.
- Date: 2026-12-28
- Status: open, the human may choose other rules.

## A-057: a registration for an address that has an account
- Question: the brief asks for a safe behaviour, but not for one in particular.
- Decision: the page answers as for a new address. The mail says that there is an account and that the code replaces its password. With the code the password is set and all sessions end.
- Reason: the code proves the mailbox, which is enough for a reset too. A refusal would tell who has an account.
- Date: 2026-12-29
- Status: open, the human may choose other rules.

## A-058: from which backtest error the simulator warns
- Question: the brief asks for a warning about the error of the backtest next to the profit, but names no limit.
- Decision: the simulator always names the WAPE of the outcome on screen. Above 15 % it is a warning. 15 % is the target of experiment E4 in the KB; the error itself always comes from `GET /whatif/backtest`.
- Reason: with a limit of our own the reader would have to believe one more number.
- Date: 2026-12-30
- Status: open, the human may choose another limit.
