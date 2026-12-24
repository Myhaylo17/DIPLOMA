# Full system audit after the expansion sprints

Date: 2026-12-24. Branch `main`, HEAD `813b324`. Scope: Phases 0 to 7, F1 to F6, Release Diff and the visual analytics suite (ADR-0022). The audit was read-only: this file was its only change in the repository. Sections 1 to 8 describe the state at `813b324`; section 9 says what was fixed afterwards.

Data in all runs: private copies of `S-42-92bad0d5` (Synthetic, calibrated), the hotel test fixture, tier T and tier M. Release Diff was tested on an **invented** older release, because the published demo has only one.

## 1. Executive verdict

**GO WITH FIXES.** Phase 8 can start after the short list in section 6.

- No `CRITICAL` finding. The stored data and all arithmetic are correct: independent implementations of LMDI, elasticity, break-even, backtest and point-in-time joins agree with the application, and S-42 reconciles from raw to gold to the cent.
- Two `HIGH` findings. **H-1**: for Capacity and Utilization the application names a place of the change that is wrong. **H-2**: a wrong test makes the gate and CI fail at random.
- The common theme of the important findings is not wrong numbers but **words that claim more than the numbers support**: "Systemic", "Safe", `P = 100 %`, a rank in E1. A thesis committee would attack exactly these.

### State of the subsystems

| Subsystem | State | Summary |
|---|---|---|
| Math and analytics | Correct, wording to fix | 2,160 random decompositions, 5,992 surface cells, 398 break-even cases, 0 errors. H-1 and four `MEDIUM` are about meaning |
| Backend API and Explain | Very good | 2,039 answers match the schema; 7,308 explain keys return the right value. Two reachable 500s |
| ETL, DQ, data integrity | Very good | Rebuild gives the published `content_hash`; only `LOW` findings |
| Frontend function and state | Very good | 12 routes on both profiles without console messages; only `LOW` findings |
| UI/UX and accessibility | Good | axe clean; four `MEDIUM` that axe cannot see |
| Performance | Very good | Every target met on tiers S and M |
| Code, architecture, security | Good | Clean static checks, no injection or XSS found. Docker image does not start (Phase 9) |
| Tests, CI, documentation | Good, one `HIGH` | One test fails at random; some documents are stale |

### Number of findings

72 findings were reported; 67 remain after merging 5 duplicates.

| Subsystem | CRITICAL | HIGH | MEDIUM | LOW | Total |
|---|---|---|---|---|---|
| Math and analytics | 0 | 1 | 4 | 3 | 8 |
| Backend API | 0 | 0 | 2 | 11 | 13 |
| ETL, DQ, loader | 0 | 0 | 0 | 8 | 8 |
| Frontend function and state | 0 | 0 | 0 | 5 | 5 |
| UI/UX and accessibility | 0 | 0 | 4 | 7 | 11 |
| Performance | 0 | 0 | 0 | 4 | 4 |
| Code, security, Docker | 0 | 0 | 1 | 7 | 8 |
| Tests, CI, documentation | 0 | 1 | 0 | 9 | 10 |
| **Total** | **0** | **2** | **11** | **54** | **67** |

### How it was done
- Eight independent agents (`AUD-1` to `AUD-8`), each with its own database copies and ports. IDs below start with the number of the agent (`A5-02` is from `AUD-5`). `A6-01` to `A6-04` are `F-01` to `F-04` in the report of `AUD-6`.
- The lead reproduced again: H-1, H-2, A1-02, A1-03, A1-04, A7-01, A7-02, A5-01, A5-02, A5-04 and A1-07. A7-03 was confirmed from the Dockerfile. The other findings rest on the evidence of the agents.
- Severity changed by the lead: H-2 was reported as `MEDIUM` and raised, because it can turn any pull request red.
- Interruption: `AUD-2`, `AUD-4`, `AUD-5` and `AUD-8` were stopped by a usage limit and continued from their saved state.
- Agent reports, scripts and logs were local (`.claude-tmp/scratchpad/audit_final/`, 1.7 GB) and were deleted after the fixes. This file is the only record; paths such as `aud6/…` below refer to that folder.

## 2. CRITICAL and HIGH findings

No `CRITICAL` findings.

### H-1 (A1-01). Capacity and Utilization get a verdict and a ranking by place that mean nothing
Subsystem: Concentration Treemap and change drivers. Where: `src/kpitree/engine/concentration.py`, `src/kpitree/metrics/drivers.py`, `by_dimension` of `/decomposition`, verdict text in `web/src/features/decomposition/concentration.ts:26`.

- **Reproduce:** `GET /api/v1/decomposition/concentration?metric_id=revenue&base_from=2024-07-01&base_to=2024-08-01&period_from=2024-08-01&period_to=2024-09-01`, then compare with `available_days` per branch in `gold_kpi_agg`.

  | Available vehicle-days | July 2024 | August 2024 | Share of the company change |
  |---|---|---|---|
  | BR01 | 4,191.0 | 7,525.9 | **100.5 %** |
  | BR02 | 4,045.0 | 4,032.0 | -0.4 % |

- **Actual:** Capacity is "Systemic". BR01 gets 18 % of the capacity effect. BR02, whose fleet shrank, gets +785,071 UAH.
- **Expected:** either BR01 is named, or the page says that this factor cannot be located.
- **Cause:** in `V = Σ A · U · S_i · P_i` the factors `A` and `U` are totals of the selection. Every segment gets the same `ln(A1/A0)`, so its effect is only its size. The numbers follow the formula of the KB and add up; the reading is wrong. In all 35 pairs of neighbouring months both factors are "Systemic".
- **Impact:** wrong answer to "where did it happen?" for the planted event G2, the most natural demonstration. No notice, ADR, assumption or limitation mentions it.
- **Fix:** no verdict and no ranking for factors shared by the whole selection. Show "One value for the whole selection. Filter by a value to locate it" (this already works: with BR01 selected, capacity is +4,754,900 UAH) and add the change of available days per value next to it. Record it as an assumption.

### H-2 (A8-01). A wrong test makes `make check` and CI fail at random
Subsystem: tests. Where: `tests/engine/test_concentration.py:165`, `test_bounds_of_the_indices`.

- **Reproduce:** run the test with a fresh Hypothesis store. The lead got 6 failures in 30 runs, `AUD-8` 2 in 20. Smallest case: effects `[0, 0, 0, 0, 0, 1]`, equal weights.
- **Actual:** the test expects exactly `ceil(n/5)` segments in the top. The engine returns only segments that moved.
- **Expected:** `K = min(ceil(n/5), moved)`, as ADR-0022 says (line 386) and as `test_one_moved_segment_is_localized` in the same file expects. **The engine is right, the test is wrong.**
- **Impact:** any pull request can turn red without a reason, and the evidence "`make check` is green" depends on chance. The green CI run on `813b324` was luck. Numbers in the application are not affected.
- **Fix:** compare with `min(k, number of |effect| > TOL)` and pin the case with `@example`. No other Hypothesis test failed in 12 sweeps over all 15 files.

## 3. MEDIUM and LOW findings

### MEDIUM

| ID | Where | Finding and evidence | Fix |
|---|---|---|---|
| **Math** | | | |
| A1-02 | `experiments/e1_events.py:97` (`localise`), `docs/PROGRESS.md:74` | The E1 ranks for G2 and G3 measure the size of a branch, not detection (same cause as H-1). BR01 is first in Capacity in 27 of 35 month pairs, also without an event. The effect sizes of E1 are not affected | Drop both ranks, or print the rank of months without the event beside them |
| A1-03 | `/whatif/simulate`, `engine/whatif.py` | Fleet -30 % gives +82.8M UAH profit on a baseline of 32.3M, `P = 1.0` and `notices: []`. The hard cap is a decision (ADR-0016), but nobody tells the user that no lost demand is modelled. An Erlang-B estimate of the auditor gives about +57.8M | Return `no_observed_range` here too, and say "no demand is lost below the cap" |
| A1-04 | `/whatif/surface`, `SurfacePanel.tsx:134`, `surface.ts:237` | "Safe: no loss" can be a coin flip. On COMP × VAN prices 15 of 29 safe cells have `P(profit rises) < 0.9`; the cell -6 %/-6 % has 0.502 with a 95 % interval of -2.41M to +2.53M. The notice `point_estimate` softens this only partly | Say "No loss at the point estimate", or require the verdict of the robustness panel |
| A1-05 (known, worse) | `/whatif/backtest` | The 90 % interval holds 3 of 12 months for revenue and 4 of 12 for profit; about 11 are expected. The page shows the count without the expected value. The cause is not established | Print "about 11 expected" and link this result from the intervals of What-If |
| **API** | | | |
| A7-01 | `metrics/sql.py:63` (`Period.month`) | `GET /audit/release-diff?month=9999-12-01` and its explain key answer 500 | 422 for a year above 9999 |
| A7-02 | `common/db.py:43`, `api/context.py:103` | If the DuckDB temp directory cannot be created, every database request and `/health` answer 500. Likely in Docker with a wrong owner of the volume (inferred, not run) | Check at start; turn `OSError` into 503 |
| **UI/UX** | | | |
| A5-01 | `web/index.html:6` | Every page has the same `<title>` (WCAG 2.4.2), and a page change is not announced to a screen reader | Title per route, focus on the `h1` |
| A5-02 | `web/src/shell/FilterBar.tsx` | The page is 210 px too wide at 320 px and 155 px at 375 px on every route checked (WCAG 1.4.10; 320 px is 400 % zoom of 1280 px) | Let the filter bar wrap |
| A5-03 | `surface.ts` (`hatchSegments`) | The hatch that means "not claimed safe" has a contrast of 1.48 to 2.89 on all 165 hatched cells; 3.0 is needed (WCAG 1.4.11). Text and table carry the same information | Dark hatch lines or lighter fills |
| A5-04 | `web/src/features/lineage/Graph.tsx` | 40 tab stops of the graph come before the rule switches of Blast Radius. Listed as open in PROGRESS, missing in `known_limitations.md` | Put the rule panel first, or one tab stop for the graph |
| **Docker** | | | |
| A7-03, A8-05 | `Dockerfile`, `docker-compose.yml` | The image cannot start: `profiles/` and `metrics/` are not copied. `experiments/results/` is missing too. Not recorded so far: nothing builds or serves the web application, no health check, no `.dockerignore`, stale comments. Simulated with a copy of the files; Docker is not installed here | Phase 9 |

### LOW

| ID | Where | Finding |
|---|---|---|
| **Math** | | |
| A1-06 | `experiments/results/whatif_S-42-*` | The stored determinism hash is out of date, because two fields were added to the result; without them the old hash is reproduced, so no number changed |
| A1-07, A2-04 | `/audit/pit` | A period outside the data (2030) or an unknown filter value gives zeros with 200 and no notice; other pages answer 422 or `no_data` |
| A1-08 | `/whatif/simulate`, tornado | SUV price is ranked second although its reaction is not measured, without a notice in the API |
| **API** | | |
| A2-01 | `api/errors.py` | 405 answers have no `Allow` header |
| A2-02 | `api/context.py`, `/health` | A valid DuckDB file without the gold tables gives 500 on 10 of 13 endpoints while `/health` says `ok` |
| A2-03 | `/lineage/explain/{key}` | Titles in the Explain drawer are raw ids for six kinds: `What-If: u_cap`, `Backtest: profit.fx.cost_drift`. A few nodes show the formula of another quantity |
| A2-05 | same | Keys are accepted in several spellings (`t=-5`, unknown extra parameters). No issued key gives a wrong number |
| A2-06 | `api/scenarios.py:64` | A corrupt state file stays locked on Windows until the API restarts |
| A2-07 (known, stale) | `known_limitations.md`, M9 | Deeply nested JSON no longer gives 500. Lone surrogates still do |
| A2-08 | uvicorn | Three kinds of server errors are outside the error model that ADR-0017 promises for every answer |
| A2-09 | `tests/api/test_api_openapi.py` | The test for bare numbers misses `dict` and nested lists; no gap today for indicators |
| A2-10 | API | Mixed error codes for unknown ids, double `Vary`, loose types (`"0.1"`, `"yes"`), names equal except for Unicode form |
| A7-10 | API | No limit on the request size; an invalid 21.6 MB request is echoed back whole |
| A7-14 | logs | Access log lines carry no `trace_id` |
| **ETL and DQ** | | |
| A3-01 | `etl/bronze.py` | Rows below the watermark are dropped silently if the source breaks its order |
| A3-02 | `etl/sql/gold.sql` | Reversed or overlapping maintenance windows are not checked (none in S-42) |
| A3-03 | `etl/flat.py` | Blank lines before the CSV header turn the header into a data row |
| A3-04 | `metrics/quality.py` | A NULL payload in quarantine gives 500 on `/quality/quarantine` (only for a file that breaks its contract) |
| A3-05 (known, worse) | `contracts/ingest.py` | Source headers must be lower-case snake_case; M20 describes only name collisions |
| A3-07 | `common/releases.py` | A stray `.next.duckdb` of an archive is never removed |
| A3-08 | published S and M files | They carry pipeline schema 1.0.0 while the code writes 1.1.0; the content hash is the same |
| A8-03 | `etl/pipeline.py:275` | A contract violation raises `TypeError` instead of `ContractError`; in PROGRESS, not in `known_limitations.md` |
| **Frontend** | | |
| A4-01 | `WhatIfPage.tsx:308`, `PitPage.tsx`, `BreakdownTable.tsx`, `ConcentrationView.tsx` and others | Some switches are not in the URL (Revenue/Profit on What-If and Backtest, treemap zoom), so a copied link opens another view |
| A4-02 | What-If | After a click on a cell the card shows the median and the cell the point estimate, up to 5.5 % apart, without a word about it |
| A4-03 | `Scenarios.tsx:42` | A double Enter sends two save requests; the second gets 409, one scenario is stored |
| A4-04 | `compare.ts:16` | Unknown scenario ids in a link silently show the newest scenario |
| A4-05 | `urlState.ts:97` | A broken `levers` value is removed from the URL without a message |
| **UI/UX** | | |
| A5-05 | `Select.tsx` | The visible hint ("BR01") is not part of the name of an option (WCAG 2.5.3) |
| A5-06 | `Select.tsx` | axe reports `aria-hidden-focus` while a list is open; focus is in fact contained. The browser tests never open a list |
| A5-07 | shell | The filter bar lies outside every landmark |
| A5-08 | Overview | Four sparklines have no values for a screen reader |
| A5-09 | `/lineage` | Text in the graph is 8.6 px high at a width of 1440 px |
| A5-10 | print | The table under Blast Radius prints empty, the profile definition is cut |
| A5-11 | `/backtest` | A profit error of 71.9 % stands without its reason; the footnote is about 2,000 px lower and does not name the frozen cost rates |
| **Performance** | | |
| A6-01 | `engine/factors.py:117` | 70 % of the Bridge on tier M is repeated conversion of decimals. The target is met |
| A6-02 | `metrics/backtest.py:410` | Two model fits per request without a cache; Explain repeats them |
| A6-03 | `web/vite.config.ts` | The comment says 570 kB; the main bundle is 1,992 kB, 637 to 645 kB gzipped depending on the tool |
| A6-04 | API | Aborted requests are computed to the end |
| **Code and security** | | |
| A7-04 | settings, `metrics/models.py` | Unclear start-up errors; a repeated YAML key silently wins |
| A7-05 | `api/routes/` | Three route files compute, against ADR-0017; `decomposition.py` has 1,088 lines; four private imports across modules |
| A7-06 | `metrics/` | "Interval contains 0" and the price-range check exist three times each; they agree today |
| A7-07 | several | Nine unused Python names, two unused types, four unused CSS variables |
| A7-08 | `pyproject.toml` | `scipy` is imported but not declared |
| A7-09 | `.claude/hooks/guard.py` | The guard misses PowerShell and `cd docs && rm …` (by reading, not run) |
| A7-12, A3-06 | `PitPage.tsx`, `api/context.py:229`, `registry.yaml` | Car-rental words outside the profile; the note "4 of 5 classes" in Methods Lab is fixed text |
| **Tests, CI, documentation** | | |
| A7-11, A8-11 | `ci.yml` | Actions pinned by tag and on a deprecated Node 20; `experiments/` is not type-checked; no Windows job, no S-42 run |
| A7-15 | `test_api_release_diff.py:234` | The test for open file handles cannot fail on Linux |
| A8-02 | `PROGRESS.md:4` | Says the visual suite is "not merged"; PR #7 is merged |
| A8-04 | `PROGRESS.md` | Some latencies have lost their source, because each `make bench` overwrites the file |
| A8-06 | `docs/screens/` | Hotel screenshots are older than two menu entries; none of Release Diff |
| A8-07 | docs | No `README.md`; missing commands in `CLAUDE.md`; missing amendment notes in ADR-0008, 0015, 0017, 0019 |
| A8-08 | `assumptions.md` | 31 of 52 assumptions are "open" without an owner or a date |
| A8-09 | releases test | A slow test (8.6 s) named "timed" checks no time |
| A8-10 | tests | Untested branches: short history in the backtest, unreadable release, payload that is not JSON |

## 4. Verdict on the features

| Feature | Mathematics | UX | Universality | Performance (p95, S) | Verdict |
|---|---|---|---|---|---|
| **DQ Blast Radius** | Equals an independent sum: 7,278 rows, phantom 21,287,239.95 UAH | Clear; too many tab stops (A5-04), small text | Works on both profiles | 34.8 ms | **Ready** |
| **2D Safe Operating Zone** | 5,992 cells equal | Best keyboard support of the four; "Safe" is too strong (A1-04), weak hatch (A5-03) | Off on hotel, with an explanation | 33.9 ms (15 × 15), 41.0 ms (21 × 21) | **Fix the wording** |
| **Concentration Treemap** | Arithmetic exact, meaning wrong for two factors (H-1) | Good; labels readable | Works on both | 31.6 ms | **Fix H-1** |
| **Backtest Replay** | No look into the future; the error splits exactly | Clearest at first sight; the reason for the profit error is hidden (A5-11) | Off on hotel, with an explanation | 117.0 ms | **Ready**, add the expected coverage |
| Factor Bridge | 1,566 steps identical to `/decomposition` | Good | Works on both | 128.9 ms (M: 309.0) | Ready |
| Change drivers (F2) | Sums exact | Same defect as H-1 | Works on both | part of `/decomposition` | Fix with H-1 |
| Decision robustness | 398 break-even cases correct | Honest about SUV | What-If profiles | part of simulate | Ready |
| PIT audits (F1) | Difference 0.0 from independent SQL | Good; silent zeros outside the data (A1-07) | Declared in the profile | 82.6, 40.7, 50.0 ms | Ready |
| Data trust (F6) | 43,383,014.29 UAH in 6,275 rows confirmed; currencies never mixed | Good | Works on both | 27.8 ms | Ready |
| Release Diff | Equal on two altered releases | Good | Works on both | 108.0 ms with one archive | Ready; the demo has one release |
| Executive Report, re-run | 49 workbooks reopened, values equal | Good | Works on both | in the browser | Ready |
| Second profile | Third invented profile worked with YAML only | Good | Limits: A3-05, A7-12 | not measured | Ready |

**Latency** on the quiet machine (40 requests per endpoint, CPU load 11 %, `aud6/latency_quiet.md`): all targets of the KB and ADR-0022 are met on S and M. Slowest on M: backtest 341.0 ms and Bridge 309.0 ms, target 500 ms.

**Resources:** no leak found over 1,200 mixed requests and 40 page changes, no DuckDB handle left open, no duplicate request on any page.

## 5. Integrity and cleanliness

| Check | Result |
|---|---|
| SHA-256 of all 847 files in `data/`, before and after | identical |
| SHA-256 of `app_state/` (3 files) | identical |
| All files tracked by git, HEAD | identical, `813b324`; the only new file is this report |
| ruff, format, actionlint, mypy, import-linter | clean; mypy 101 files, 6 contracts kept |
| pytest | **1 failed (H-2)**, 1,131 passed; with a fixed seed 1,132 passed, 94 % branch coverage |
| Vitest | 554 passed in 28 files, three times, no native crash |
| `pnpm build` | successful |
| Playwright with axe | S-42: 182 passed (`--repeat-each=2`); tier T: 90 passed, 1 skipped |
| Extra axe scans | 240 scans with the standard states: 0 violations; open lists: see A5-06 |
| Linux CI on `813b324` | green in all three jobs |
| Processes and ports of the audit | none left |
| Drive `C:` | no files from the application, tests or tools. The Claude Code harness keeps logs of its background commands in its own folder there; the audit cannot change that |

SHA-256 of the databases, the same before and after:

| File | SHA-256 |
|---|---|
| `data/gold/analytic.duckdb` | `aa0cfd432a0f90d361be40ab65c3324b8f845f136a2d010f0d8536e7ba25ad80` |
| `data/gold/analytic_M.duckdb` | `d80db5da021c6cdf4a3f5cc2d2d97fae5cbbc471d3b72134f10a8fc5e37eeda6` |
| `data/tmp/app_state_dev.sqlite` | `ee87d0045ce1c59bbecb78e0736619f900d890027b0bea543efd92ed7407b22a` |
| `data/tmp/etl_state_M.sqlite` | `0c6fea22bb39a038c256749a7455290b13cd8e42e9f8ef79cfc8ea48b3c8cc63` |
| `data/tmp/whatif/app_state.sqlite` | `cf11639cdd10f887a71d8642371bbc76325b21b7cd665a565871389ac3eed634` |
| `data/tmp/whatif/M-42.duckdb` | `dfc26b050977502320b9f1d0e00f88c48cfe2d334739bb9dedf63398ec258a1e` |
| `data/tmp/whatif/S-1.duckdb` | `21433922dcdf38fd072ce00a711af9dbf03538cf013ae3929cae9e2fef37f400` |
| `data/tmp/whatif/S-2.duckdb` | `70720791eacd143f76cfd352efec28266e5a62e71459a16b124e88ddee74bbeb` |
| `data/tmp/whatif/S-3.duckdb` | `fd4240ae8c59b68562842d0aaae1ca7c60af8d6746f486ebfe9cfe240ba90059` |
| `data/tmp/whatif/S-4.duckdb` | `9577139cf6fcd62cab3bfae4c3536ac8b12248cc574436f1f31dc2bc47cf5dd4` |
| `app_state/app_state.sqlite` | `d80a7b760c5a231f1856213a89c0385cdd45f700fd2903bcbb24d37799ba7910` |

**Side effects in git-ignored places:** `web/dist` was built again; caches and test output were written in `web/node_modules`, `web/test-results` and `.claude-tmp/`. Hypothesis stored the failing case of H-2 in `.hypothesis/`, so `make check-fast` now fails **every time** on this machine until the test is fixed. The audit folder took 1.7 GB; it is deleted.

**Not checked:** a real Docker build; dependencies against an advisory database; real screen readers; Firefox and WebKit; tier L; a new ETL run on tier M (only a comparison of its database); every single `LOW` entry of `known_limitations.md`.

## 6. Plan before Phase 8

### Must be fixed now
In this order. All are local changes; no table has to be rebuilt.

1. **H-2**: correct the test. First, because nothing else can be verified with a gate that fails at random.
2. **H-1 with A1-02**: no verdict or ranking for shared factors; correct the E1 ranks. E1 is part of Phase 8.
3. **A1-04 and A4-02**: wording of "Safe", and point estimate against median.
4. **A1-03 and A1-05**: a notice for the fleet, demand and cost levers; the expected coverage of the interval.
5. **A7-01, A7-02 and A1-07**: 422 instead of 500, a clear 503, no silent zeros.
6. **A1-06, A8-02 and A8-04**: repeat `whatif_check`, correct PROGRESS, and keep a dated file per bench run. Otherwise Phase 8 quotes numbers without a source.

### Worth doing in the same branch, if time allows
A5-01, A5-02, A5-03, A5-04, A5-11, A2-03, A4-01, A4-05, A8-03.

### Move to `docs/known_limitations.md`
- A1-08; A2-01, A2-02, A2-05, A2-06, A2-08 and A2-10; A3-01 to A3-05 and A3-07; A4-03 and A4-04; A5-05 to A5-10; A6-02 and A6-04; A7-10 and A7-14. Correct M9 (A2-07) and M20 (A3-05) there.
- The hard capacity cap (A1-03) and the narrow intervals (A1-05) belong there **as well as** on the page.

### Leave for Phase 9
A7-03, A7-11, A8-07 (README).

### Backlog without a deadline
No effect on users or on published numbers: A2-09, A3-08, A6-01, A6-03, A7-04 to A7-09, A7-12, A7-15, A8-06, A8-08, A8-09, A8-10.

### What Phase 8 itself still needs
- E1 on tier M: on S-42 only 2 of 6 events meet the 1 to 2 % target.
- E2 as a stored experiment; the audits exist, a script and a result file do not.
- E4: the backtest page is not E4. The KB target WAPE of 15 % holds for revenue (4.9 %) and not for profit (71.9 %).
- E5: tier L was never generated.

## 7. Weak spots of the present implementation

| Area | Weak spot | Improvement |
|---|---|---|
| Honesty of verdicts | Each panel has its own rule: "Safe" uses the point estimate, robustness uses the interval, the card uses the probability | One shared verdict for all three, computed in one place |
| Shared factors | Company totals are spread over segments (H-1) | Mark each factor in the registry as shared or per segment; the API and the page follow the mark |
| What-If uncertainty | The interval covers elasticity and monthly noise only, and the backtest shows that this is too narrow | Widen it with the errors measured in the backtest, or show those errors next to the fan |
| Fleet lever | Cutting the fleet looks like pure profit up to the cap | A term for lost demand, or an observed range as for prices |
| Backtest of profit | Cost rates stay at the level of the base period | An option "known cost rates", so that the page shows what remains once this is removed |
| Links | Part of the view is local state, and broken values are dropped in silence | All view switches in the URL, one message for every ignored value |
| Explain | Correct numbers under technical titles | Readable titles from the registry for every kind |
| Duplicated rules | The interval check and the price range exist three times | One function each in `engine/` |
| Large files | `routes/decomposition.py` 1,088 lines, `ConcentrationView.tsx` 777, `BacktestPage.tsx` 699 | Split them; move sums from routes to `metrics/` |
| Test method | Property tests depend on chance; the browser tests see closed states at one width only | `@example` for zero cases, a fixed seed in CI with a separate random run, axe on open lists and narrow widths |
| Evidence | `make bench` overwrites its own source | Dated result files |
| Start-up | Configuration errors appear with the first request | `kpitree-api --check` for profiles, paths and the database |

## 8. Useful features that are still missing

Proposals only; none is approved. Ideas already rejected in `docs/POST_PHASE7_FEATURE_ROADMAP.md`, section 6, are left out.

- **Change per value for shared factors**: next to the capacity effect, how many available days each branch gained or lost. Answers "where did the fleet change?", which today needs trying filters one by one.
- **Actual against plan**: a target per month as the base of the decomposition. A manager is asked why the plan was missed, not only why this month differs from the last one.
- **Target solver for one lever** (F4 of the roadmap, after E4): "what has to change for +5M UAH?", with a refusal where the data do not show the reaction. Saves moving sliders by hand.
- **Delete and rename scenarios**: names stay taken and the list only grows, since each scenario is 88 kB and cannot be removed. Changes decision A-030.
- **Saved against now**: the stored result of an older scenario next to a new calculation. Today Explain shows the current data for a number the user saved earlier.
- **Calendar of known events**: tariff changes, new vehicles, repairs and holidays marked on the charts. The reader sees at once that a jump has a known reason.
- **DQ rules for the other sources**: maintenance, tariffs and fleet, not only bookings. A wrong repair window changes capacity without any warning today (A3-02).
- **Column mapping for a new source**: an alias table in the profile from any header text to the internal name. Removes the need to edit a foreign CSV by hand (A3-05).

## 9. Status after the fixes (branch `fix/post-expansion-audit`, 2026-12-24)

Approved by the human: section 6, "Must be fixed now", and A5-01 to A5-04 and A5-11. No feature of section 8 was built.

| ID | Status | What changed |
|---|---|---|
| H-1 | fixed | Factors that are one value for the whole selection get no verdict, no ranking and no tiles (A-053, ADR-0022 amendment). The table of available days per value was not added: it is a new feature |
| H-2 | fixed | The test expects `min(ceil(n/5), moved)`; the case is pinned with `@example` |
| A1-02 | fixed | E1 reports G2 and G3 as not located |
| A1-03 | fixed on the page, limit stays | `no_observed_range` and `capacity_keeps_demand` in `/whatif/simulate`, shown under the cards |
| A1-04, A4-02 | fixed | A cell says "no loss at the point estimate", not "safe"; the panel keeps the name of the feature. Median against point estimate explained |
| A1-05 | fixed on the page, limit stays | Expected number of months next to the count; link from the interval of What-If |
| A1-06 | fixed | `whatif_check` repeated on six databases: only hashes and timings changed |
| A1-07, A2-04 | fixed | 422 outside the data, notice `no_data` for an empty selection |
| A5-01 | fixed | Title per page, focus on the heading after a page change |
| A5-02 | fixed | No page is wider than the window at 320 and 375 px (browser test over all pages) |
| A5-03 | fixed | Hatch in the ink colour |
| A5-04 | fixed | The graph is one tab stop with arrow keys |
| A5-11 | fixed | The frozen cost rates and their size stand next to the profit error |
| A7-01 | fixed | 422 for a month outside the calendar |
| A7-02 | fixed | 503 `data_unavailable` that names the setting |
| A8-02, A8-04 | fixed | PROGRESS corrected; `api_latency.py` keeps every run in `experiments/results/history/` |
| A2-07 | closed | M9 corrected |
| A7-03, A8-05 | open, Phase 9 | Docker |
| other `LOW` | recorded | `docs/known_limitations.md`, "Post-expansion audit" |

Left of the numbers in section 1: 0 `CRITICAL`, 0 `HIGH`, 1 `MEDIUM` (Docker).
