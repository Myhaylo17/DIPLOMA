# Post-Phase 7 full-system audit

Date: 2026-12-23. Branch `phase/7-should`, HEAD `007a243`. Scope: Phases 0 to 7. Read-only: no code, data or configuration was changed.

## 1. Verdict

**Must fix blockers first.** No `CRITICAL` finding. There are 7 `HIGH` findings, all local fixes; none needs a change of architecture.

- Two are visible on default screens and should be fixed before the merge in any case: **H1** (Explain shows days as money and loses the percent format) and **H2** (the monthly "Baseline" in What-If is not the history).
- The other five give a silently wrong attribution, total or period, but only for inputs that the published demo data do not contain. They matter for Phase 8, which relies on the methods comparison and on the claim that a second domain needs only a YAML file.
- The stored data and the core mathematics are sound. No published table has to be rebuilt because of a `HIGH` finding.

## 2. How the audit was done

Six independent read-only agents, each on private copies of the databases:

| Agent | Area |
|---|---|
| FE-1 | UX, accessibility, universality, workbooks |
| FE-2 | frontend contract, state, races, tests |
| BE-1 | API, SQL, concurrency, Windows |
| BE-2 | engine, metrics, What-If, experiments |
| DATA-1 | generator, contracts, ETL, DQ, flat loader |
| DATA-2 | published databases, reconciliation, files on disk |

- **Interruption.** The first run was cut off when the application was closed. BE-2 had already reported; the other five continued from their recorded transcripts.
- **Memory.** The machine was short of commit memory in the first run, which caused 500s, lost test workers and timeouts. These were repeated with memory available and are not counted as defects.
- **Verification by the coordinator.** H1, H2, H3, H4, H6 and H7 were reproduced again independently. H5 was confirmed from the code and the agent's run log. `MEDIUM` and `LOW` findings rest on the agents' evidence.
- **Severity changes by the coordinator.** H1, H5, H6 and H7 were reported as `MEDIUM` and raised to `HIGH`, because a number or unit is wrong without any warning. M9 (500 on malformed input) stays `MEDIUM`, although the audit scale lists "500" under `CRITICAL`: only hand-crafted requests cause it, and nothing leaks or breaks.
- **Data untouched.** At the end, the SHA-256 of all 11 databases (including `data/gold/analytic.duckdb` and `app_state/app_state.sqlite`) and the listing of `data/` equal the baseline taken before the audit. The only change in the repository is this file.
- **Evidence.** Agent reports, scripts and logs are in `.claude-tmp/scratchpad/audit/<agent>/` (git-ignored, local).

## 3. System health scorecard

| Subsystem | Status | Summary |
|---|---|---|
| Frontend | Good, fixes needed | Contract exact, no request races found, axe clean. Weak: new data published while a tab is open, error containment, profile switch |
| Backend API | Good, one `HIGH` | 21,856 explain keys return the right value, no injection or path traversal. Units in Explain are wrong |
| Math / Engine | Core correct, three `HIGH` at the edges | LMDI, Shapley, elasticity and Monte Carlo match independent references. Attribution fails on empty selections; monthly baseline is noisy |
| ETL / DQ, car rental | Good, one `HIGH` | Deterministic, recovers from 7 simulated crash points. Corrected resends are lost |
| Generic flat loader | Weak | Works on the known file shape. Silent wrong totals and raw tracebacks on plausible variants |
| Live data integrity | Very good | Raw to gold reconciles to the cent on S-42 |
| Universality | Partly proven | The second profile works without engine changes. Loader and some texts still assume the first domain |

## 4. Severity matrix

After merging three duplicates (61 reported, 58 unique).

| Area | CRITICAL | HIGH | MEDIUM | LOW | Total |
|---|---|---|---|---|---|
| Frontend | 0 | 0 | 8 | 13 | 21 |
| Backend API | 0 | 1 | 2 | 6 | 9 |
| Math / Engine / Metrics | 0 | 3 | 8 | 3 | 14 |
| ETL / DQ / flat loader | 0 | 3 | 4 | 4 | 11 |
| Live data | 0 | 0 | 1 | 2 | 3 |
| **Total** | **0** | **7** | **23** | **28** | **58** |

## 5. CRITICAL and HIGH findings

No `CRITICAL` findings.

### H1. Explain shows the wrong unit, or none
`src/kpitree/api/routes/audit.py:301-308`; also `overview.py`, `decomposition.py`, `quality.py`, `benchmarks.py` in the same folder. Source: BE-1.

- **Evidence (browser, default screens):**

  | Page | Number clicked | Drawer shows |
  |---|---|---|
  | PIT Audit | 234,234 days | 234,234.00 ₴ |
  | Data Quality | 97.09% | 0.97 |
  | Overview | +14.6% | 0.15 |

- **Cause:** every PIT node except relative ones and version bookings gets the unit `money`; ratios get `unit: null`.
- **Risk:** the drawer exists to make numbers trustworthy, and it contradicts the screen. The value itself is right.
- **Fix:** return `days`, `count` and `share` per node type (the web `byUnit` already supports them), and add a test of the unit for every node type.

### H2. The monthly "Baseline" in What-If is not the history
`src/kpitree/metrics/whatif.py:388` (`_fan`). Source: DATA-2.

- **Evidence, no levers, S-42:** profit for November 2025 is -546.85 on the fan chart and 9,835.00 in gold. All 24 monthly values differ from gold. With SUV price +5 % the same past month reads 7,626.46.
- **Cause:** the value is the mean of 1,000 noisy draws, and the seed depends on the levers.
- **Risk:** a past month changes when a slider moves, and can have the wrong sign. In filtered views DATA-2 measured errors from -63 % to +25 %. Totals, deltas and probabilities are not affected.
- **Fix:** pass the historical monthly revenue and profit into `_fan`; test each month against gold for both metrics, with and without levers.

### H3. Mix gets part of the change when the whole selection was empty in one period
`src/kpitree/engine/factors.py:207-240` (`undefined`, `_fill_undefined`). Source: BE-2.

- **Evidence:** one hotel segment, 0 nights in May, change +200. `delta` and Shapley give volume 100 and mix 100; sequential gives mix 200. With one segment the share is 1 by definition, so mix must be 0. On the demo data, PREM/BR06, 7 to 8 January 2023, `delta`: utilization -2,316.53, mix -2,497.13.
- **Cause:** a zero total-scope denominator is written as 0 instead of being treated as undefined.
- **Risk:** wrong attribution with zero residual, so nothing warns the user. It affects `delta` mode and Methods Lab. The default `entry_exit` mode is right. No S-42 segment-month has zero rentals (0 of 1,620), so the demo shows it only for daily periods.
- **Fix:** treat it like the undefined segment-scope ratio and take the other period's value. Test with one entering and one leaving segment.

### H4. The profit headline can name a cause with an effect of -0
`src/kpitree/metrics/overview.py:273`. Source: BE-2.

- **Evidence:** PREM/BR02, 30 June to 1 July 2023: change -2,617.22, named cause "Overhead rate" with -0.0, while entry/exit is -4,850.77.
- **Cause:** entry/exit is considered only when no factor effect is negative; rounding noise is enough to win.
- **Risk:** a wrong main cause in the headline, for a segment without rentals in one period. Daily ranges only on S-42.
- **Fix:** take the minimum over the factor effects and `entry_exit[i]` together; test with the profit metric.

### H5. A corrected copy of a booking is lost
`src/kpitree/contracts/pipeline.py:161` (`ERROR_RULE_ORDER`), `src/kpitree/quality/sql/rules.sql` (`r01`). Source: DATA-1.

- **Evidence:** a defective first copy and a corrected later copy with the same `booking_id`. For R02, R05 and R06 both are quarantined (`[(1,'R05'),(2,'R01')] in silver: 0`). For R07 the corrected copy is kept.
- **Cause:** the duplicate rule R01 runs before R02, R05, R04 and R06. This contradicts the comment above the constant.
- **Risk:** the revenue of a corrected booking disappears. The generator never creates this case, so `verify` cannot see it, and the demo data are not affected.
- **Fix (needs a decision):** run R01 after the row-local rules (`R07, R02, R05, R04, R06, R01, R03`) and add a resend test, or record the present behaviour as an assumption. After a reorder, check that the S-42 content hash is unchanged.

### H6. A cancelled hotel booking can count as sold
`src/kpitree/etl/sql/flat.sql:30`, `profiles/hotel_bookings.yaml` (`cancelled: {equals: "1"}`). Source: DATA-1.

- **Evidence:** a cancelled stay added to the test fixture. With flag `1`, May revenue is 1,473.50. With `true` or `1.0` it is 2,473.50. The row is not quarantined and adds no warning.
- **Cause:** any non-empty value other than the exact text `1` means "not cancelled".
- **Risk:** revenue overstated without a sign when a file uses another notation.
- **Fix:** declare both values in the profile, trim the text, and turn anything else into NULL so that H01 quarantines it.

### H7. One mistyped year publishes incomplete months as complete
`src/kpitree/etl/flat.py:252-285` (`_complete_months`). Source: DATA-1. This makes Phase 7 fix 1 incomplete.

- **Evidence:** one extra row in the fixture. Year 2061: partial July 2016 appears as a complete month (550.00). Year 16: partial April 2016 appears (160.00). No rule fires.
- **Cause:** the window is taken from the smallest and largest arrival date, without a plausibility check. A profile cannot express one, because a rule value must be a number.
- **Risk:** the incomplete month becomes comparable, and a false collapse or growth can appear.
- **Fix:** allow date values in rule conditions and add an arrival-date range rule to the hotel profile.

## 6. MEDIUM findings

**What the user sees**

| ID | Where | Problem | Fix |
|---|---|---|---|
| M1 | `metrics/decomposition.py:154` | "The difference in days is part of the capacity effect" is shown for hotels, which have no capacity factor (FE-1, BE-2) | Name the factor from the profile |
| M2 | `metrics/overview.py` top drop, `OverviewPage.tsx` | The headline blames mix (-130,186 for PREM/BR09); its own link opens a view where mix is 0 | Open the full tree with the segment highlighted, or state the scope |
| M3 | `metrics/overview.py` `_quadrant` | A single segment is its own median, so a segment with margin -14.1 % is labelled "Stars" | No quadrant below two segments, or medians of all segments |
| M4 | `metrics/overview.py:197-208`, `KpiCard.tsx` | Days without rows vanish from the sparkline; "vs the day before" may be 11 days earlier (BE-2, DATA-2; tooltip by reading) | Return every day, `null` where empty |
| M5 | `OverviewPage.tsx` | When no rows match: "Revenue did not change", and blank charts (FE-1, FE-2) | Empty state on the `no_data` notice |
| M6 | `profiles/car_rental.yaml:23-32` | Three of nine branch names contradict `dim_branch`: BR06 Vinnytsia / Zaporizhzhia, BR07 Ivano-Frankivsk / Vinnytsia, BR08 Ternopil / Poltava. The reason given in A-039 is false | Align the names, correct A-039 (needs a decision) |
| M7 | `api/routes/whatif.py:31-37` | The displayed cap formula, `max(u_cap · A, history)`, is not the one computed; for fleet -30 % it would give 0 instead of -43.0M | Correct the text; take the number of draws from the profile |

**API and data safety**

| ID | Where | Problem | Fix |
|---|---|---|---|
| M8 | `common/settings.py`, `api/routes/health.py` | With only `KPITREE_PROFILE=hotel_bookings` set, `/health` calls the synthetic car data "Real data" and the main endpoints fail with 500 | Store the profile id in `etl_meta` and check it on opening |
| M9 | `api/context.py`, `api/routes/whatif.py` | Lone surrogates and JSON nested 5,000 levels deep give 500 instead of 422 (33 of 9,526 fuzz requests) | One shared validator; catch `RecursionError` |
| M10 | `etl/paths.py`, `etl/pipeline.py` | Two overlapping ETL runs share `analytic.next.duckdb`. One run failed in every try; in 1 of 6 the log named success for a run that was not live | Exclusive lock file, unique name per run |

**Frontend state**

| ID | Where | Problem | Fix |
|---|---|---|---|
| M11 | `web/src/api/queries.ts:38-51` | After a new database is published, an open tab mixes two data versions; the drawer does not say so | Invalidate all queries of that profile; notice in the drawer |
| M12 | `web/src/api/queries.ts:43-48` | Versions are compared across profiles, so after a switch every answer refetches `meta` and `health` | Compare within one profile |
| M13 | `web/src/routes.tsx`, `App.tsx`, `api/client.ts` | An unreadable 200 answer in the drawer replaces the application with the router's developer screen | `ApiError` for a non-JSON 2xx, `errorElement`, boundary around the drawer |
| M14 | `web/src/shell/Sidebar.tsx` | A link to an unpublished profile is a dead end: the profile list is empty. `phase7_universality_summary.md:107` describes this wrongly | Link to the default profile; correct the document |
| M15 | `web/src/shell/Sidebar.tsx` | The profile switch disappears below 1280 px, also at 200 % zoom | Compact switch in the rail |
| M16 | `web/src/features/lineage/LineagePage.tsx` | Dimmed but clickable nodes have contrast 2.85:1 and 1.99:1 (AA: 4.5:1) | Dim borders and edges, not text |
| M17 | `web/src/features/whatif/Scenarios.tsx` | The dialog accepts 100 characters, the API 80; the error does not say why | Limit of 80 from the schema |

**Generic loader and other profiles**

| ID | Where | Problem | Fix |
|---|---|---|---|
| M18 | `etl/flat.py:118-120` | The CSV quote character is guessed from the start of the file: a late quoted value crashes the load or creates a second segment `"City"` | Set quote, escape and delimiter |
| M19 | `etl/cli.py:92-94` | Raw DuckDB tracebacks for an empty file, UTF-16 or cp1251; one absurd row stops the load | Wrap `duckdb.Error`, add an upper bound on nights |
| M20 | `etl/sql/flat.sql:23-32`, `contracts/ingest.py` | Ordinary column names (`units`, `date`, `revenue`) collide with internal ones, against the "YAML and no code" claim of ADR-0019. Fails loudly | Prefix source columns, reject reserved names |
| M21 | `metrics/sql.py`, `PeriodPicker.tsx` | The incomplete first month is still reachable through daily ranges, without a notice | Notice, and a matching minimum in the picker |
| M22 | `metrics/whatif.py` `_baseline` | With less than 12 months of data, missing months become zeros without a notice (latent) | Refuse, or shorten with a notice |
| M23 | `metrics/sql.py` `_filters` | Filtering fails for a dimension that is not text (latent) | Cast, or validate on load |

## 7. LOW findings

- **Metrics (3):** a NULL and the text `"None"` in a dimension merge and lose a row (latent); the API headline text ignores A-037 ("rose by 35940.0 %"); some latency and carry-over figures in the Phase 7 summary and A-043 have no stored run.
- **API (6):**
  - One corrupt scenario row hides the whole list, state-file errors are a generic 500, and there is no limit or delete.
  - 409 and 500 are missing in OpenAPI.
  - Publishing gives up under constant unpaused load (the old file stays valid).
  - There is no `Host` check.
  - `GET /whatif/scenarios` is not gated by capability, and names accept control characters.
  - The "Run the ETL" advice is wrong for an unpublished hotel profile.
- **ETL (4):** a failed full rebuild loses the batch history; negative `price_total` is only a warning (-9,000,000 passes; **needs a decision**); fractional nights and odd lead times are not checked; raw files are not compared with their manifest hashes.
- **Frontend state (6):** a scenario can be saved while the old answer is on screen; duplicate ids in `compare`; an incomplete period in a link is ignored silently; the workbook currency is wrong if the profile changes during export; `Retry-After` is unused; no warning when compared scenarios have different data versions.
- **Frontend display (7):**
  - Axis ticks repeat on narrow ranges.
  - Compact counts lose decimals ("12K, +88").
  - The lineage workbook does not name its profile and version.
  - The domain-string test misses general rental wording such as "rate" and "booking date".
  - Screenshots `docs/screens/1-*` to `6-*` predate Phase 7.
  - `P(Δ > 0)` is exported as 100 % where the screen says "> 99.9%".
  - Long scenario names push columns out of view.
- **Live data (2):** the published demo was built as one batch, while `make etl TIER=S` makes 13 (same KPI tables, but another content hash, What-If seed and batch list); about 550 MB of local leftovers in `data/tmp/whatif` and `.claude-tmp`.

Already documented, impact checked: `validate_batch(table=...)` raises `TypeError`, but the live file stays untouched, the batch is logged as failed and the next run succeeds. Only the name of the failing check is lost.

## 8. The seven Phase 7 fixes

| # | Fix | Result |
|---|---|---|
| 1 | First month of a flat file is never complete | **Incomplete**: H7 (wrong year) and M21 (daily ranges) |
| 2 | Booking date from lead time | Holds; implausible values are not guarded (`LOW`) |
| 3 | `dq_warnings -> dq_batch_summary` edge | Holds in both graphs |
| 4 | Impact Mode loading and errors | Holds |
| 5 | Reports of stored scenarios name their scope and version | Holds; the lineage export uses the same switch and lost its origin (`LOW`) |
| 6 | One scenario stays ticked | Holds, except for duplicate ids in a hand-edited link (`LOW`) |
| 7 | Room types not labelled twice | Holds |

## 9. What works today

**End to end, on synthetic calibrated data (`S-42-92bad0d5`)**
- Generator, raw, bronze, silver, quarantine and gold: 249,849 raw rows = 242,571 accepted + 7,278 quarantined. Quarantine matches the planted defects row by row. Completed revenue of 1,404,801,157.92 UAH reconciles to the cent. Tier M passes a lighter version of the same checks.
- All eight pages, both profiles, `₴` and `€`, Excel reports, saved scenarios and links that restore the view.
- KPI decomposition: against a 50-digit reference, the largest error in 400 cases is 2.4e-15 of scale.
- What-If: elasticities, standard errors, `P(Δ > 0)` and totals match independent calculations; the same levers give the same answer.
- PIT audit for 2025: 489,297,585.31 against 501,263,006.78 UAH with today's tariffs (+2.45 %), confirmed by an independent join.
- Publishing while the API is in use: at a realistic load, 63 of 63 publishes succeeded with 340 answers of 200 and no error.

**Proven on real data**
- E6 on the real hotel file: 119,390 bookings, 222 decompositions, largest relative residual 6.7e-16. The file was deleted afterwards, so this audit could check only that the stored results are consistent, not repeat them. Revenue only: no costs, What-If or PIT.
- The hotel database is not published on this machine now. The second profile returns after the CSV is downloaded and `make e6` is run.

**Known limits**
- The SUV elasticity is biased towards 0 (A-025), so a higher SUV rate looks free of volume loss.
- Revenue and profit effects of What-If are model estimates on synthetic data.
- Lineage is at table level (A-047); EUR is an assumption (A-042).
- Tier L has never been run.

**Test results in this audit**

| Check | Result |
|---|---|
| pytest: engine and metrics | 147 passed |
| pytest: API, common, connections | 91 passed |
| pytest: ETL, generator, contracts and others (overlaps with the line above) | 239 passed |
| Vitest | 251 passed, 7 of 7 runs with enough memory |
| Playwright | 25 passed, 3 of 3 runs with 1 or 2 workers |
| mypy, ruff, import-linter, `tsc`, ESLint, Prettier | pass |
| axe, WCAG 2.1 A and AA | 0 violations on 8 pages, both profiles |

## 10. Not checked

- Real hotel data, tier L, a tier M rebuild.
- Firefox and Safari in this audit, screen readers, printing.
- Client disconnect in the middle of a request; a full ETL run against a live API (only the publish step was tested).
- E3 at the full 10,000 scenarios (1,500 were repeated) and the stored latency figures.

## 11. Proposed fix plan

1. **Before the merge:** H1 to H7, each with a test that fails first. Add M1, M5, M6 and M7: small text or empty-state changes on main screens.
2. **Before Phase 8:** M2, M3, M4, M8, M10, M11, M12, M13, M14 and M18 to M21. Check whether H3 changes the stored E3 result, and rerun it if so.
3. **Later, or accept as a limitation:** the remaining `MEDIUM` and the `LOW` findings.

Decisions for the human:
- **H5:** change the rule order, or keep it as an assumption.
- **M6:** which branch names are right.
- **Negative `price_total`:** quarantine, or keep as a warning.

## 12. Closed after the audit

Sections 1 to 11 describe the state at `007a243` and were not edited. The human then approved the fixes below (2026-12-23, same branch). Each has a regression test that was seen failing on the old code, except H4 and M7, whose tests call a function that did not exist before.

| Finding | Fix | Regression test |
|---|---|---|
| H1 | Every Explain answer carries the unit of the page, with `points` for a changed share; the drawer shows shares with two digits | `tests/api/test_api_explain_units.py`, `ExplainDrawer.test.tsx`, `format.test.ts`, `e2e/interactions.spec.ts` |
| H2 | The monthly baseline is the history from gold, the same for any lever | `tests/metrics/test_whatif_service.py` |
| H3 | A share of an empty selection is undefined, not zero, so mix gets nothing | `tests/engine/test_profit.py` |
| H4 | The cause of the top drop is the most negative of the factor effects and entry/exit | `tests/api/test_api_overview.py` |
| H5 | R01 runs after the row-local rules (A-048) | `tests/etl/test_dq_rules.py` |
| H6 | The cancellation flag lists both meanings; anything else is quarantined (A-049) | `tests/etl/test_flat_pipeline.py` |
| H7 | Rule H10 rejects arrivals outside the period of the data (A-049) | `tests/etl/test_flat_pipeline.py` |
| M1 | The notice names the factor of the profile | `tests/api/test_api_flat_profile.py` |
| M5 | Overview shows the empty state when nothing matches | `overview.test.tsx` |
| M6 | Branch names equal `dim_branch.city` (A-039) | `tests/metrics/test_profile_labels.py`, `tests/api/test_api_overview.py` |
| M7 | The What-If formula is the computed one, with the number of draws of the profile | `tests/api/test_api_whatif.py` |
| Negative `price_total` | New error rule R10 (A-048) | `tests/etl/test_dq_rules.py` |

**Data.** `S-42-92bad0d5` was rebuilt from its raw files in a separate directory: `content_hash` is unchanged (`cc6e01ce63bbe38a16d1ab3127411697cceb4d529a254415c53ea675f1403410`), all checks against the ground truth pass, 7,278 rows are quarantined as before. `pipeline_schema_hash` changed, because it covers the rule catalogue (schema version 1.1.0). The published databases were not replaced; their SHA-256 equal the baseline of the audit.

**Consequences to know.**
- The determinism hashes stored in `experiments/results/whatif_*` cover the fan baseline, so they are no longer reproduced after H2. The experiment was not run again.
- Scenarios saved before the fix keep the fan baseline they were saved with.
- Screenshots in `docs/screens/` were taken before the fixes.
- E6 was not run again: the raw file is deleted.

All other `MEDIUM` and `LOW` findings are open.

## 13. Second round of fixes

Branch `fix/audit-medium` (2026-12-23), after the merge of Phase 7. Every test below was seen failing on the code before the fix.

| Finding | Fix | Regression test |
|---|---|---|
| M2 | The link of the headline opens the whole tree with the segment marked, where its effects equal the sentence | `overview.test.tsx`, `e2e/interactions.spec.ts` |
| M3 | Fewer than two segments get no medians and no quadrant | `tests/api/test_api_overview.py` |
| M14 | A profile without published data offers the default profile, and the profile switch keeps its list | `AppShell.test.tsx` |
| M15 | The profile switch is an icon in the narrow rail | `e2e/interactions.spec.ts` (1024 px) |
| M16 | Nodes are dimmed by border and fill; the lowest contrast of their text is at least 4.5:1 (1.97:1 before, measured) | `e2e/interactions.spec.ts` |
| M17 | The dialog takes 80 characters and says so; the test reads the limit from `docs/openapi.json` | `whatif.test.tsx` |
| M18 | Quote, escape and delimiter are stated; a profile may name another delimiter | `tests/etl/test_flat_pipeline.py` |

The consequences listed in section 12 are resolved:
- **What-If** was repeated on `S-42`, `S-1` to `S-4` and `M-42`. Estimates, intervals, deltas and coverage are identical to the stored ones; only the determinism hashes and the timings changed. New hash for `S-42`: `934a075dd00abee1…` (was `b0c0124ea1e27f55…`), the same in two separate runs. `S-3` and `M-42` still cover 3 of 5 elasticities, below the gate of 4, as recorded in Phase 4.
- **E6** was repeated on the downloaded file: the same results, 0 rows for the new rule H10.
- **Screenshots** in `docs/screens/` are current.

The other 12 `MEDIUM` and 26 `LOW` findings were accepted: `docs/known_limitations.md`.
