# Post-Phase 7 feature roadmap

Date: 2026-12-24. Code state: `main` at `baf4ef0` (Phase 7 and `fix/audit-medium` merged).
Status: proposal; what was approved on 2026-12-24 is recorded in
`docs/adr/0020-post-phase7-scope-and-pit-audit-kinds.md`. No code, test, data or configuration
was changed to write it.

**Approval needed.** The master prompt forbids features beyond `docs/KNOWLEDGE_BASE.md`
without the human's decision. F1 completes a KB Must item. F2 to F6 go beyond the KB and need
approval and a KB note or an ADR before any code.

**Data labels.** Car-rental numbers come from run `S-42-92bad0d5`, **Synthetic (calibrated)**.
The hotel profile is **Real data**. New measurements made for this roadmap are exploratory
read-only runs, not stored experiments; section 8 says how to repeat them.

## 1. Summary

| ID | Feature | Tier | Role | Effort | Profiles |
|---|---|---|---|---|---|
| F1 | PIT audits for cost rules and fleet attribution | 1 | Analyst, Executive | M | `car_rental`; hidden for `hotel_bookings` |
| F2 | Change drivers: factor, then dimension, then value | 1 | Executive, Analyst | S–M | both |
| F3 | Factor bridge over many months | 1 | Analyst | M | both |
| F4 | Lever leverage and bounded target solver | 2 | Executive | M | `car_rental`; hidden without What-If |
| F5 | Decision report (`.xlsx`) and re-run of stale scenarios | 2 | Executive | S–M | both (scenario part needs What-If) |
| F6 | Data trust: value on quarantined rows and batch trend | 2 | Data Engineer | S–M | both |

Effort: **S** = one layer, no new contract; **M** = several layers and an API contract change;
**L** = data model change plus a new page or method.

Minimum sprint before Phase 8: **F1 and F2**.

## 2. Diagnosis

### 2.1 What the system already does well

- LMDI-I with a zero residual, including entry and exit; E3 shows a maximum relative residual
  of 1.51e-15, against large residuals for Laspeyres and Paasche.
- Every number has an `explain_key` with formula, inputs and SQL; a test walks the OpenAPI
  schema to enforce it.
- A second domain (`hotel_bookings`, real data) runs on the same engine with no engine change
  (`docs/audits/phase7_universality_summary.md`).
- Deterministic Monte Carlo seeded from the data version and the lever values.
- DQ gate with quarantine; recall and precision of 1.0000 on 7,278 planted defects (E1).

### 2.2 Gaps in the user journeys

**Executive ("what happened, what do we do").**
- The overview gives one headline and one "largest drop". It does not explain a rise, and does
  not say which factor and which part of the business to look at.
- There is no path from a finding to an action: What-If is opened from scratch and answers only
  "what if I move this slider", never "what would it take".
- Results leave the product one table at a time.

**Financial analyst ("is this number right, when did it start").**
- Decomposition compares exactly two periods. Four presets exist (`PeriodPicker.tsx`), but
  finding the month where a change started means opening month pairs one by one.
- The PIT audit covers tariffs only. The KB lists `dim_tariffs`, `dim_fleet` and
  `dim_cost_rules` for this Must page. The "naive" definitions for the other two were agreed
  and left for "a later phase" (A-029). **This is the largest open gap.**

**Data engineer ("can I trust this load").**
- Quality shows counts per rule, but not how much booking value sits on rejected rows.
- Batch history is stored in `app_state.sqlite`, but no health trend is shown.
- The quarantine export covers one page.

### 2.3 Constraints every feature must respect

1. `analytic.duckdb` is read-only for the API; only `app_state.sqlite` is writable.
2. Numeric API fields are `Num` with an `explain_key`, or are listed as exempt in the test.
3. Profile and registry models forbid unknown keys; identifiers come from the allow-list.
4. A new or changed **served** table changes `content_hash`, hence the data version and the
   Monte Carlo seed, and makes stored scenarios stale. Optional YAML keys that only the API
   reads leave the tables, and so `S-42`, as they are.
5. API changes need `make openapi`, `make api-types` and re-recorded fixtures.
6. Components hold no domain strings (`domainStrings.test.ts`); CORS allows GET and POST only.
7. CI runs on tier T, which has fewer than 12 months (see limitation M22).
8. No external services, no LLM, no new runtime dependency unless unavoidable.

### 2.4 Measurements that shaped the choices

All on `S-42-92bad0d5`, **Synthetic (calibrated)**.

**(a) Cost rules: today's rules applied to the past distort profit heavily.**

| Period | Profit, PIT (UAH) | Profit, current cost rules (UAH) | Distortion |
|---|---|---|---|
| 2023–2024 | 148,542,367 | 64,809,430 | −56.4 % |
| 2025 | 32,250,627 | 27,881,232 | −13.5 % |

The tariff audit that exists today shows +2.4 % on revenue for the last 12 months (11.97M UAH,
`docs/PROGRESS.md`). The cost audit is a far stronger demonstration of the same idea.

**(b) Fleet: 68 of 1,159 vehicles changed class or branch.** Attributing completed bookings to
the vehicle's current branch moves booking value by +4.59M UAH for BR08 (+5.6 %) and −4.30M UAH
for BR03 (−2.7 %). All 206,549 completed bookings carry the class and branch that `dim_fleet`
holds at `start_ts`, so the fact columns are the point-in-time truth.

**(c) A naive "top drivers" list does not find the planted events.** Month-over-month,
unfiltered, ranked by absolute effect:

| Event (planted) | Rank among segment × factor cells | Rank of the planted value inside the planted factor, one dimension at a time |
|---|---|---|
| G1 price, SUV in BR01–03 | 50, 64, 71 of 180 | class SUV 1 of 5; branches 1, 3, 2 of 9 |
| G2 capacity, BR01 | best 1 of 180 | BR01 1 of 9 |
| G3 utilization, BR03 | best 47 of 180 | BR03 5 of 9 |
| G4 demand mix, SUV | best 1 of 180 | SUV 1 of 5 |
| G6 price, PREM in BR03–04 | 9, 13 of 315 | PREM 1 of 5; BR04 1, BR03 2 of 9 |

Fine-grained demand-mix effects are large and offset each other, and they fill the top of a
flat list. The factor totals alone are not enough either: the planted factor ranks 4 of 4 for
G1, where the other factors move more. Comparing with the same month of the previous year
lifts it to 2 of 4, but the same change pushes PREM from first to last for G6, so it is an
extra view and not a better default.

**(d) An optimiser over What-If levers would answer at or beyond the edge of the data.** Point
estimate of the profit change over the 12-month horizon, price scanned from −30 % to +30 % in
steps of 2 points, one class at a time:

| | COMP | ECON | PREM | SUV | VAN |
|---|---|---|---|---|---|
| Best price change | −10 % | −18 % | +30 % (limit) | +30 % (limit) | +30 % (limit) |
| Δ profit there (M UAH) | +1.4 | +5.0 | +7.1 | +38.8 | +4.6 |

Three classes rise all the way to the slider limit. The optimum of the other two lies outside
the price changes the model was estimated on (ECON −6.7 % to +11.5 %, COMP −7.7 % to
+11.8 %). SUV is the worst case: elasticity estimate −0.061, 95 % interval [−0.40, 0.28], true
value −0.90 (A-025). For fleet, in the three branches tried (BR01, BR05, BR09), adding
vehicles never raised profit and removing them did, because baseline demand is the observed
rentals. **This is a model property worth stating in the thesis**, whether or not F4 is
built.

## 3. Brainstorm and filter

Criteria: **U** user value for a decision, **G** generality across profiles, **H** mathematical
and engineering honesty, **R** value for the effort. Scale: ++ strong, + adequate, − weak.

| Idea | U | G | H | R | Verdict |
|---|---|---|---|---|---|
| PIT audits for cost rules and fleet | ++ | + | ++ | ++ | **F1, Tier 1** |
| Ranked change drivers within a factor | ++ | ++ | ++ | ++ | **F2, Tier 1** |
| Factor bridge over months | ++ | ++ | ++ | + | **F3, Tier 1** |
| Lever leverage and single-lever target solver | ++ | + | + | + | **F4, Tier 2** |
| Multi-sheet decision report, re-run scenarios | + | ++ | ++ | ++ | **F5, Tier 2** |
| Quarantine value and health trend | + | ++ | + | + | **F6, Tier 2** |
| Diff between two data batches (KB §16) | + | ++ | ++ | − | Later: the demo has one batch |
| Anomaly detection on KPI series | + | ++ | − | − | Later: thresholds would be arbitrary |
| Column lineage, KPI and page layer (A-047) | − | + | ++ | − | Later |
| Calendar heatmap, presentation mode, Ctrl+K | − | ++ | ++ | − | KB reserve, not now |
| LLM narrative or chat | + | + | − | − | **Rejected** |
| Automatic price or plan optimiser | + | − | − | − | **Rejected** |
| ML forecasting, causal pricing on hotel data | + | − | − | − | **Rejected** |
| Upload UI, streaming ingestion | − | + | + | − | **Rejected** |
| Accounts, comments, collaboration | − | + | + | − | **Rejected** |

## 4. Tier 1

### F1. PIT audits for cost rules and fleet attribution

**1. Priority, role, coverage.** Tier 1, first. Analyst and Executive. `car_rental` declares the
audits; `hotel_bookings` has `scd2_audit: false`, so the existing `CapabilityGate` keeps the
page disabled with the profile's note.

**2. Problem.**
- *Before:* the analyst sees that today's tariffs overstate last year's revenue by a few
  percent, and concludes that history rewriting is a minor issue. Cost rules and vehicle moves,
  which distort profit and branch ranking far more, cannot be checked.
- *After:* the analyst switches the audited dimension to "Cost rules" and sees profit by month
  as booked and as a current-rules report would show it (measurement 2.4a), or to "Fleet" and
  sees which branches gain or lose value only because vehicles moved later.

**3. Function and UX.** Page `/pit-audit`, the existing "Audited dimension" switch with three
options from the profile.
- Cost rules: verdict (profit PIT, profit naive, difference, %), monthly chart, breakdown by
  class and branch, version timeline, top differences.
- Fleet: totals are equal by construction, and the page says so; the content is the split
  between segments, a diverging bar per branch and class, and the list of moved vehicles.
- States: loading through `QueryState`; empty when no version boundary falls in the range
  ("current rules were valid for the whole range, difference 0"); `capability_disabled`;
  unmatched quantity shown when a key has no current version.
- Explain: every value opens the formula with the version rule and the SQL (kind `pit`).
- URL: existing `audit_id`, `audit_from`, `audit_to`. Export: existing table export to `.xlsx`.

**4. Implementation.**
- *Definitions* (A-029): naive cost = the current rule (`is_current`) applied to all history;
  naive fleet = history attributed to the vehicle's current class and branch.
  **To confirm with the human:** A-029 speaks of bookings; this design also applies the current
  rule to fixed costs per available vehicle-day.
- *Contracts / YAML:* make `audit` a discriminated union by `kind`. `versioned_rate` is the
  default, so the existing `tariffs` entry stays as it is. New `versioned_cost` (list of
  components: base column, rate columns, stored PIT column) and `versioned_attribution` (fact
  table, entity key, version table, attribute keys, measures). All names go to the allow-list.
- *Stage 1, no ETL change, `content_hash` of `S-42` unchanged:* cost audit from
  `gold_kpi_daily` joined to `dim_cost_rules WHERE is_current`; fleet audit of booking value
  from `fact_bookings` joined to the latest `dim_fleet` version per vehicle.
- *Cost formula*, the same rounding per cell as `gold.sql`:
  `variable = bookings_count * variable_cost_per_rental + round(revenue * maintenance_pct, 2)`,
  `fixed = round(available_days * (dpu_per_day + fixed_daily_overhead), 2)`,
  `naive_profit = revenue - variable - fixed`.
- *Stage 2, optional:* A-029 also names vehicle availability, which needs a served table
  `gold_vehicle_monthly` (vehicle, month, class, branch, revenue, rented days, available days).
  It changes `content_hash` (constraint 4), so it must land **before** the final Phase 8 runs or
  not at all.
- *Engine:* `engine/audit.py` already compares two value vectors; no new mathematics.
- *Backend:* `metrics/sql.py` gets one query builder per kind, `metrics/audit.py` dispatches,
  `api/routes/audit.py` makes `quantity` optional and adds profit totals for the cost kind.
  Cache is not needed beyond the current per-request reads.
- *Frontend:* `features/pit/PitPage.tsx` renders by `kind` returned by the API, with labels from
  the profile. Charts keep the text table alternative (`ChartTable`) for WCAG AA.
- *Tests:* engine-independent SQL tests on tier T; **invariant: the cost formula with the PIT
  version reproduces `fixed_costs` and `variable_costs` of gold to the cent**; fleet totals PIT
  equal naive; API test for each kind and for a profile without audits; Vitest per kind;
  Playwright with axe for the two new views; a tier M latency check for the daily join.

**5. Risks, edge cases, effort.** Effort **M** (stage 2 adds M). Risk: the cost formula then
lives in `gold.sql` and in the audit query; the invariant test is what keeps them equal. A
vehicle that left the fleet uses its last version. Depends on: human confirmation of the
definition. Extends experiment E2.

### F2. Change drivers: factor, then dimension, then value

**1. Priority, role, coverage.** Tier 1. Executive and Analyst. Both profiles, any profile with
`segment_by` dimensions; no capability needed.

**2. Problem.**
- *Before:* "Revenue fell" plus one segment with the largest drop. To learn which factor moved
  it and where, the user reads a tree, a waterfall and a table of 45 segments.
- *After:* a short ranked block: "Utilization −X: mostly branch A, branch B. Price +Y: mostly
  class C", each line clickable to filter the decomposition.

**3. Function and UX.** A "What changed" panel on `/tree`, with a two-line version and a link on
`/`.
- Factors ordered by absolute total, rises and falls both shown.
- Under each of the first factors, one group per `segment_by` dimension with the top three
  values: effect, sign, share of the factor's gross movement.
- Offsetting movement is stated ("gross +A, −B, net C"), which matters for demand mix.
- A link "compare with the same month last year" when the pair is adjacent months, as a second
  view of the same question (2.4c shows it can help or hurt).
- Wording is "largest contribution", never "cause".
- Controls: click a value to set the dimension filter (existing URL `filters`); "Simulate this"
  opens `/what-if` with the filter set, when the capability allows.
- States: loading; empty ("no change between the periods"); single segment (ranking hidden);
  entry/exit shown as its own line; period length mismatch notice reused.
- Explain on every number; `.xlsx` export of the ranked table.

**4. Implementation.**
- *Data / YAML:* none. Optional later: a list of factors to collapse by default.
- *Algorithm:* for factor `f` and dimension `d`,
  `E(v, f) = Σ effects[s, f]` over segments `s` with `s[d] = v`, sorted by `|E|`, ties by value.
  Shares use the gross movement `Σ_v |E(v, f)|`, so they stay defined when the net is near zero.
  Because LMDI is additive over segments, `Σ_v E(v, f)` equals the factor total exactly.
- *Backend:* pure function in a new `metrics/drivers.py` on top of
  `DecompositionResult.by_dimension` (already computed); a `drivers` block in
  `GET /decomposition`; the headline template in `metrics/overview.py` reuses it. No new query.
- *Frontend:* `features/decomposition/DriversPanel.tsx`; a list, not a chart, so it is readable
  by screen readers; all labels from meta.
- *Tests:* sum-to-total property test; stable order on ties; entry/exit; hotel fixture; Vitest
  for filtering on click; Playwright with axe.
- *Experiment:* add "rank of the planted value" to `experiments/e1_events.py`. Report G3 as it
  is (rank 5 of 9 in the exploratory run); do not tune the rule to the planted events.

**5. Risks, edge cases, effort.** Effort **S–M**. Risk: users read a ranking as causality; the
wording and the Explain text must say it is an accounting split. Two dimensions are ranked
separately, so an interaction (class × branch) stays in the existing segment table. The
evidence is one run and one seed. No dependencies; feeds F5.

### F3. Factor bridge over many months

**1. Priority, role, coverage.** Tier 1, after F2. Analyst. Both profiles.

**2. Problem.**
- *Before:* "When did utilization start falling?" means up to 35 two-month comparisons on
  36 months of data.
- *After:* one chart of factor effects per month across the range; a click on a month opens the
  normal decomposition of that pair.

**3. Function and UX.** A "Bridge" view on `/tree` (switch "Two periods / Over time"), not a new
page. No capability gate: every profile can be decomposed.
- Controls: month range (default last 12), comparison mode "previous month" (chain) or "same
  month last year", metric and dimension filters from the filter bar.
- Stacked diverging bars by factor, a marker for the net change, a table below.
- In chain mode the steps add up to `V_last − V_first`, and the panel says so. It also says that
  summed factor effects of a chain differ from one two-period decomposition of the end points
  (chained against non-chained analysis). In year-over-year mode no total is shown.
- States: loading; empty (fewer than two comparable months); months without a full comparison
  month are omitted with a notice; incomplete first month flagged (limitation M21).
- Explain: each cell reuses the existing `decomp` key of that month pair.
- URL: new `view=bridge`, `step=mom|yoy`, reusing `period_from` and `period_to`. Export: one row
  per month and factor.

**4. Implementation.**
- *Data / YAML:* none.
- *Algorithm:* one query of the monthly measures by segment for the whole range, then
  `decompose_product` and `combine` per month pair in memory. Zero residual per step, both zero
  modes.
- *Backend:* `GET /api/v1/decomposition/bridge`; reuse `segment_series_query` and `_align`.
  Cap the range (for example 36 steps). Target below the KB 500 ms decomposition target;
  measure it in `experiments/api_latency.py`.
- *Frontend:* `features/decomposition/BridgeView.tsx`, ECharts option builder next to
  `waterfall.ts`, factor colours from the theme, table alternative through `ChartTable`.
- *Tests:* each step equals the two-period `/decomposition` of the same pair; chain telescopes;
  gaps in months; hotel fixture; tier T with few months; Vitest; Playwright with axe.

**5. Risks, edge cases, effort.** Effort **M**. Risk: a segment that enters and leaves several
times makes noisy entry/exit bars; show them as their own series. Shares a file
(`routes/decomposition.py`) with F2, so build them one after the other.

## 5. Tier 2

### F4. Lever leverage and bounded target solver

**1. Priority, role, coverage.** Tier 2, only after E4. Executive. Profiles with `whatif`;
others keep the disabled page.

**2. Problem.**
- *Before:* the director wants +5M UAH profit and finds it by moving sliders.
- *After:* a table "profit per +1 % of each lever" and a solver "which value of this lever gives
  +5M", which answers or says that the data cannot support it.

**3. Function and UX.** A panel on `/what-if`.
- Leverage table: lever, key, Δ per step, inside the observed range or not, reliability flag.
- Target solver: pick **one** lever and key and a target Δ; result "needs +4.0 %" or "not
  reachable within the observed range (max +X)". "Apply" sets the slider, so the normal Monte
  Carlo gives the interval and `P(Δ>0)`, and the scenario can be saved as usual.
- A price lever whose elasticity interval contains 0 is not solved and is labelled "price
  response not identified". On `S-42` this blocks SUV (2.4d) without any use of ground truth.
- States: loading; empty (lever outside the filter); unreachable; costs absent (revenue only).
- Explain on leverage and solver values; URL keeps `levers`; export of the leverage table.

**4. Implementation.**
- *Data / YAML:* optional `whatif.solver.enabled_levers`.
- *Algorithm:* `engine.whatif.point_delta` per lever key over the intersection of slider
  limits and observed price range. One lever's response is not always monotone (2.4d, COMP and
  ECON; flat once the utilisation cap binds), so scan the slider grid first, then bisect inside
  the first interval that crosses the target, and return the smallest absolute value.
  Deterministic, no noise, seeds untouched.
- *Backend:* `POST /api/v1/whatif/solve`; reuse `ModelCache`.
- *Frontend:* `features/whatif/SolverPanel.tsx`; form with labelled inputs and a live region for
  the result.
- *Tests:* solution fed back into `point_delta` meets the target; unreachable; refused lever;
  determinism; capability gate; Vitest; Playwright with axe.

**5. Risks, edge cases, effort.** Effort **M**. Highest honesty risk in this list: a precise
looking recommendation from a biased or censored model. The fleet lever can only "earn" by
shrinking (2.4d), so either label it "cost effect only" or leave it out of the solver.
Depends on E4 and on the human's decision about the elasticity model (A-025).

### F5. Decision report and re-run of stale scenarios

**1. Priority, role, coverage.** Tier 2. Executive. Report for both profiles; scenario parts
only with What-If.

**2. Problem.**
- *Before:* preparing a meeting means exporting tables one by one; after an ETL run, saved
  scenarios show as stale with no way to refresh them.
- *After:* one workbook with summary, drivers, decomposition, compared scenarios and provenance;
  one button "Run again on current data".

**3. Function and UX.** "Download report" on `/` and `/scenarios`. Sheets: summary (periods,
filters, data label, run and data version), KPIs, decomposition steps, drivers (F2),
scenarios with intervals and extrapolation flags. A stale scenario gets "Run again", which
saves a **new** scenario with a suffixed name and leaves the old one as it was (A-030).
States: progress while building; an error keeps the page and says which sheet failed; with no
saved scenarios the sheet says so; sheets for missing capabilities are omitted and listed on the
summary sheet. The report follows the periods and filters in the URL and adds no parameter.
Each headline number carries its formula text; SQL and inputs stay in the Explain drawer.

**4. Implementation.** No data or contract change. Extend `web/src/lib/excel.ts` to several
sheets; assemble from existing endpoints; re-run is the existing `POST /whatif/scenarios` with
the stored levers. Tests: workbook content in `excel.test.ts`, numbers equal to the API,
omitted sheets for the hotel profile, Playwright download check. Deleting scenarios (a known
LOW limitation) is a separate decision: it needs `DELETE` in CORS and an ADR against A-030.

**5. Risks, edge cases, effort.** Effort **S–M**. Risk: a workbook outlives its data version, so
the provenance sheet is mandatory. Long scenario names must be cut for sheet names. Better
after F2.

### F6. Data trust: value on quarantined rows and batch trend

**1. Priority, role, coverage.** Tier 2. Data Engineer. Both profiles; the amount column comes
from the profile.

**2. Problem.**
- *Before:* "7,278 rows quarantined" says nothing about materiality.
- *After:* booking value on rejected rows by rule, and health score per batch against the 98 %
  SLA.

**3. Function and UX.** Two panels on `/quality`. Measured on `S-42`, **Synthetic
(calibrated)**: 48.33M UAH of `price_total` on rejected rows, largest for `vehicle_overlap`
(12.93M) and `duplicate_booking_id` (9.99M). The panel must say **"value carried by rejected
rows", not "lost revenue"**: a duplicate loses nothing, and this is booking value while gold
revenue is prorated by day. Rows without a readable amount are counted separately. States:
loading; empty quarantine ("nothing rejected"); no `amount_field` in the profile (value panel
hidden); one batch ("one batch, no trend", as in the published demo). Explain, `batch_id` and
`rule_code` URL sync and export as on the current panels.

**4. Implementation.** Optional `quality.amount_field` in the profile; a query in
`metrics/queries/quality.sql` using `json_extract_string(raw_payload, …)` with `TRY_CAST`, the
JSON path from the validated allow-list; batch trend from the published batch summary. Extend
`GET /quality/summary`; new components in `features/quality/`. Tests: unreadable amounts,
empty quarantine, several batches, hotel fixture, Vitest, axe.

**5. Risks, edge cases, effort.** Effort **S–M**. Risk of misreading the amount; mixed
currencies (rule R05) must be excluded from the sum and counted. A trend needs a multi-batch
demo (`make etl` with quarterly steps), which changes the published data version.

## 6. Explicitly rejected

1. **LLM narrative or "ask your data" chat.** Output is not deterministic, needs an external
   service or a large local model, and cannot carry an `explain_key` for what it asserts.
   Template sentences (F2) cover the real need.
2. **Automatic optimiser or recommended price list.** On `S-42` the answer is a slider limit
   for three of five classes and a price outside the observed range for the other two; SUV
   would be pushed up on an estimate of −0.061 where the truth is −0.90 (2.4d). F4 offers the
   honest part of this.
3. **ML forecasting instead of seasonal naive, or causal price optimisation on hotel data.**
   36 months give little to fit and to validate, explainability drops, and hotel prices react
   to demand, so an elasticity from them is biased (KB §3.12). Judge forecasting in E4 first.
4. **Upload UI and streaming ingestion.** Upload is Could in the KB and opens known problems
   (M10, M19, M20); streaming is Won't. Neither improves a decision shown in the demo.
5. **Accounts, comments, collaboration.** The application is local with no authentication by
   design (KB Won't). Shareable URLs and F5 cover handing results over.

## 7. Sprint roadmap

### 7.1 Priority matrix

| ID | Value | Effort | Risk | Universality |
|---|---|---|---|---|
| F1 | high | M | low (stage 1), medium (stage 2) | profile-declared |
| F2 | high | S–M | low | full |
| F3 | medium–high | M | low | full |
| F4 | high | M | **high** | What-If profiles |
| F5 | medium | S–M | low | full |
| F6 | medium | S–M | medium (wording) | full |

### 7.2 Order

| Step | Work | When | Parallel with |
|---|---|---|---|
| 0 | Human decides: F1 definition, F1 stage 2, which non-KB features | now | — |
| 1 | F1 stage 1 (cost, then fleet bookings) | before Phase 8 | step 2 |
| 2 | F2 and its E1 localisation column | before Phase 8 | step 1 |
| 3 | F1 stage 2, if approved | before final Phase 8 runs | — |
| 4 | F3 | before Phase 8 if time, else right after | F6 |
| 5 | Phase 8: E1–E6 final, E4 first | | |
| 6 | F5, then F4 (only if E4 supports the model) | before feature freeze | — |
| 7 | Phase 9 Docker | after feature freeze | — |

KB dates: first demo 14.02.2027, feature freeze 04.04.2027, code freeze 18.04.2027.

F1 and F2 touch different modules and can run in parallel. F2 and F3 share the decomposition
route and page, so they run one after the other. Both branches regenerate `docs/openapi.json`,
the web types and fixtures: merge one at a time and regenerate.

**Why before Phase 8:** F1 and F2 add results to E2 and E1, and F1 stage 2 is the only item
that changes the data version. Doing them first avoids running the experiments twice.

### 7.3 Effect on experiments and Docker

| Item | Effect |
|---|---|
| E1 | F2 adds event localisation next to recovery error |
| E2 | F1 extends it from tariffs to cost rules and fleet |
| E3 | none |
| E4 | none from F1–F3; F4 depends on its result |
| E5 | add the bridge endpoint (F3) and the cost audit (F1) to the timings |
| E6 | run F2 and F3 on the hotel profile; needs the raw file downloaded again |
| `content_hash` | unchanged except by F1 stage 2 and by a multi-batch demo for F6 |
| Phase 9 | no new runtime dependency; the known gap stays: the `Dockerfile` copies only `pyproject.toml`, `uv.lock` and `src`, not `profiles/`, `metrics/` or `experiments/results/` |

Also worth fixing alongside, though not features: M11 (an open tab mixes data versions after a
publish) before a demo with repeated ETL runs.

## 8. How the new measurements were obtained

Read-only connection to `data/gold/analytic.duckdb` (`run_id S-42-92bad0d5`, `content_hash
cc6e01ce63bbe38a…`), current code, no file written by the scripts.

- **2.4a:** `gold_kpi_daily` joined to `dim_cost_rules WHERE is_current` on class and branch,
  with the cost formula given in F1; compared with the stored `profit`.
- **2.4b:** completed rows of `fact_bookings`, `sum(price_total)` by the class or branch of the
  vehicle's highest `dim_fleet` version against the fact's own columns.
- **2.4c:** `metrics.decomposition.decompose` without filters for each event's first month
  against the month before; cells ranked by `|effect|`; "inside the factor" sums the factor's
  effects by one dimension and ranks by the absolute sum.
- **2.4d:** `metrics.whatif.fit_model` and `simulate_scenario(...).profit.point` with one price
  or fleet value at a time; the SUV interval and the observed price ranges are from
  `experiments/results/whatif_S-42-92bad0d5.json`.
- **F6:** `sum(TRY_CAST(json_extract_string(raw_payload, '$.price_total') AS DECIMAL(18,2)))`
  from `quarantine_records` by `rule_code`.

Any of these numbers that goes into the thesis or the UI should first become a stored
experiment under `experiments/`.
