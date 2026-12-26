# Phase 7: universality test on a second domain (E6)

Branch `phase/7-should`, 2026-12-23. Real data. All figures come from runs on this machine; the experiment's own report is `experiments/results/history/e6_hotel_bookings_20261223T162956Z.{json,md}` (repeated in Phase 8 with the same figures: `experiments/results/e6_hotel_bookings.md`).

## Data set
| | |
|---|---|
| Name | Hotel Booking Demand (Antonio, de Almeida, Nunes, *Data in Brief* 22, 2019) |
| Source | <https://raw.githubusercontent.com/rfordatascience/tidytuesday/d75aaa0d31596ad6487ae0db20138067d301e031/data/2020/2020-02-11/hotels.csv> (A-046) |
| SHA-256 | `7c2ae42a7353905ea136e5c2287f17c92c5435826598bfbb8491c6f0c7b1fc06` |
| Size | 119,390 rows, 32 columns, 16,855,599 bytes |
| Arrivals | 2015-07-01 to 2017-08-31 |
| Complete months | 2015-08 to 2017-08 (25; A-043) |
| Dimensions | `hotel` (2 values), `room_type` = `reserved_room_type` (10 values) |
| Metric | revenue = room nights × room mix × ADR |
| Overview KPIs | Revenue, Room nights, ADR, Cancellation rate |
| Totals | revenue 25,885,606.01 €; 254,264 room nights; 74,485 stays; 44,188 cancelled |
| Quarantined | 717 rows, 0.601 % (health score 99.40 %) |

The file is not in the repository. To reproduce, download it to `.claude-tmp/external/hotel_bookings.csv` and run `make e6`.

## Verdict
The claim of KB §1.1 holds for the analytical core and does **not** hold without changes for the platform around it. It took platform work once; a further file of the same shape needs a YAML profile and no code, as long as its column names do not collide with those of the loader (known limitation M20).

### (a) Hotel domain logic in React or `engine/`: 0 lines
- `git diff main -- src/kpitree/engine` is empty.
- A search of `web/src` (tests and fixtures aside) and `src/kpitree/engine` for `hotel`, `room`, `ADR`, `night`, `€`, `EUR` finds no domain use; the only hits are ordinary words in comments and "ADR" in the sense of a decision record.
- `src/test/domainStrings.test.ts` keeps failing the build on profile names in components.

### (b) Generalisation of the platform that E6 forced
Lines added and removed, without tests, fixtures and generated files (`git show --numstat`):

| Area | Lines | What |
|---|---|---|
| Python: commits `3b4573a`, `f0ab3a4` | +1,295 / −63 | flat-file ETL adapter and its contracts (about 660 of the additions); currency, label overrides, axis formats and capability notes in the profile; DQ rules and lineage taken from the profile; experiments scoped by profile. Also holds the column schema the Lineage page needs, so it overstates the cost of E6 alone |
| Python: fixes of commit `876fcbd` | +19 / −4 | lead time, first month, one lineage edge |
| Web: commit `3b4573a` | +125 / −42, 10 files | currency in `format` and `.xlsx`, matrix axes from metadata, the "not available for this profile" page, quality alerts optional |
| `engine/` | 0 | |

Metadata written for the domain: `profiles/hotel_bookings.yaml` (163 lines).

The pages Scenario Comparison and Data Lineage & Schema are Phase 7 features, not part of this count.

## What worked unchanged, and what did not
Worked: the LMDI engine; the SQL generator of the metrics layer; the API's response shapes; Explain with SQL and lineage; capability flags hiding pages; the Overview, KPI Tree, Quality and Methods pages once their wording and currency came from metadata.

Friction found by the test:
- The ETL read only the car-rental extracts: a generic flat-file adapter was added (ADR-0019).
- Currency `₴`, matrix axis steps, several words in formulas, the DQ rules and the lineage graph were fixed in code.
- The audit endpoint answered "unknown audit" instead of "disabled for this profile"; the quality page assumed the margin alert exists.
- Two table contracts with the same name (`silver_bookings`) collided in a validation cache.
- The first month of a flat file looks complete and is not (A-043).

Still visible:
- The measure's registry id `rented_days` appears in the profile YAML and in the SQL of the Explain drawer (`AS "rented_days"`).
- The Explain title of a headline number is a node id (`Headline: headline.change`), on both profiles.
- The file has no booking id, so 31,930 identical rows are only counted (A-044).

## E6 results
**LMDI.** 222 decompositions of revenue: 37 month pairs (previous month and same month a year earlier), for the whole file and each hotel, in both zero modes. Largest relative residual 6.7e-16, largest absolute residual 7.0e-10 €. A non-zero entry/exit term appears in 30 of the 111 comparisons in `entry_exit` mode.

**Latest year on year** (August 2016 to August 2017): revenue 1,822,416.64 € to 2,015,302.46 €; ADR +199,000.15, room nights −7,417.90, room mix +887.58, entry/exit +416.00. Laspeyres and Paasche leave a relative residual of 1.2e-3; sequential substitution depends on the factor order (spread 7.8e-4). There is no ground truth, so this says nothing about the true cause.

**Latency** of one decomposition request over real HTTP (222 requests), recorded run of the second evaluation (2026-12-23, corrected code): median 19.8 ms, p95 23.3 ms, max 51.7 ms. The first run had median 19.7 ms, p95 53.3 ms and max 422.7 ms. Other work was loading the machine in both, so the tail is not a clean measurement. KB target: under 500 ms.

**Data quality.**
| Rule | Outcome | Rows |
|---|---|---|
| H01 missing required field | error | 0 |
| H02 invalid arrival date | error | 0 |
| H03 negative rate | error | 1 |
| H04 rate above 1,000 € (A-045) | error | 1 |
| H05 stay without a night | error | 715 |
| H06 booking without a guest | warning | 110 |
| H07 zero rate | warning | 1,066 |
| H08 guest count missing | warning | 4 |
| H09 row identical to an earlier one | warning | 31,930 |
| H10 arrival outside the period of the data (A-049) | error | 0 |

H10 was added after the system audit. E6 was then repeated on the same file (same SHA-256): apart from this rule, the timings and the time of the run, the recorded results did not change.

**What-If.** Disabled (KB §3.12: the rate is endogenous). The API answers 422 `capability_disabled` for What-If and the PIT audit; the page explains why. That the simulator works for revenue without costs is shown separately on generated data (`tests/metrics/test_whatif_revenue_only.py`); it says nothing about hotels.

## Screenshots
Width 1440; height is the whole page (at least 900). Taken on the development servers against the published real data, with no console errors or warnings, no 4xx or 5xx answers, no alerts, no empty charts and no car-rental words on the hotel screens. Requests aborted by React's StrictMode double mount were all answered on the second try.

| File | Shows |
|---|---|
| `docs/screens/hotel_bookings/01_overview.png` | profile switcher, KPIs, trends, quadrants, segments |
| `docs/screens/hotel_bookings/02_kpi_tree.png` | hotel tree, LMDI waterfall, residual badge |
| `docs/screens/hotel_bookings/03_whatif.png` | capability gate |
| `docs/screens/hotel_bookings/04_quality.png` | DQ summary, health score, quarantine inspector with a source record |
| `docs/screens/hotel_bookings/05_lineage.png` | lineage of the flat pipeline, column schema, read-only profile |
| `docs/screens/hotel_bookings/06_explain_drawer.png` | SQL and lineage of the revenue card |
| `docs/screens/7-scenario-comparison.png` | three saved scenarios, `car_rental` S-42 (on a copy of the app state) |
| `docs/screens/8-data-lineage.png` | Impact Mode on `silver_bookings`, `car_rental` S-42 |

## Cleanup
Deleted:
- `.claude-tmp/external/hotel_bookings.csv` and its directory;
- `.claude-tmp/phase7/` (74 MB: hotel bronze and silver Parquet, `analytic_hotel_bookings.duckdb`, the copies of the demo database and app state, logs, scripts);
- `.claude-tmp/fixture-run/` and the Phase 7 patch scripts in `.claude-tmp/scratchpad/`.

Both servers were stopped; ports 8000 and 5173 were free.

Demo data: the SHA-256 of `data/gold/analytic.duckdb` and of `app_state/app_state.sqlite` are the same as before the phase; run `S-42-92bad0d5`; the app state has its one saved scenario and seven batches; SQLite integrity check `ok`.

After the deletion: `make check` passed (pytest 468, Vitest 251), `pnpm build` succeeded, Playwright with axe passed (25, with the second profile published from the 25-row test fixture into `.claude-tmp/e2e/`).

Without the data set, choosing Hotel Bookings in the application answers "the analytic database is not published yet" until `make e6` has been run. The page then links back to the default profile, and the profile switch keeps working (audit M14; before that fix the page was a dead end).

The file was downloaded again after the system audit for the second evaluation and the current hotel screenshots, and deleted afterwards together with everything derived from it.
