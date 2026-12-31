# Progress

## Mail and provider buttons on a local start (branch `fix/auth-email-and-oauth-setup`)
Status: pull request into `main`, waits for the review of the human.

Why no mail came and no button was shown: there was no `.env` in the repository, so the API used its defaults (`console`, no provider). That part worked as designed, but nothing said so clearly. Faults found in the code on the way:
- **Every POST from another port than 5173 got 403** `cross_site_request`, registration included. The short form of the Vite proxy replaced the `Host` header, which the check of the origin compares. Vite passes it on now; the check itself is unchanged.
- **A copied App Password could end in an error 500**: a no-break space in it was an error nobody caught.
- **Port 465 waited 10 s and failed**, because STARTTLS was the default for every port. The port decides now unless `SMTP_SECURITY` is set.
- **The log named only the type of a mail error.** It has the answer of the server and a hint now, without secrets, codes and addresses. A user without a password was ignored without a word; it stops the start now.
- **`.env` was looked for in the working directory**, and one written by `>` of Windows PowerShell (UTF-16) stopped the start. It is the one in the root now, in UTF-8 or UTF-16. From another directory the API still does not start without absolute `KPITREE_*` paths, as before.
- **The tests read the `.env` of the developer.** They read none now, and the browser tests refuse a running API that sends real mail or has a provider.

Added: one line about the configuration at the start, a frame around the code in the terminal, a warning when the application is open at another address than `PUBLIC_URL`, `scripts/check_auth_config.py` (also `make check-auth EMAIL=...`), and "Auth setup" in the README.

Evidence (2026-12-31, local, Windows):
- `make check`: pytest 2021 passed, Vitest 805 passed (41 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- Playwright with axe on a copy of `S-42`, no violation: 176 passed, 4 skipped (they need an older release of the data).
- Running servers: registration through port 5174 was 403 before and is 202 now; another origin still gets 403. With a `.env` both buttons are there, and both providers get the callback address of `PUBLIC_URL`.
- SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`) equal to the baseline.

Not tried: real Gmail, Resend, Google and Facebook accounts, which need the credentials of the human.

## Faster CI (branch `fix/audit-p1-and-defense-polish`)
Status: part of pull request #17, waits for the review of the human.

Measured first (the last run of five successful ones and the range of all five, without the queue):
- `python` 617 s (421 to 617): pytest in one process. No single test is slow. Argon2id is about 1 % (366 hashes in 5.2 s), so its parameters stay the same in the tests.
- `e2e` 487 s (413 to 576): two workers; two tests waited 60 s each for a second sign-in code.
- `load` 244 s (208 to 244) and `web` 166 s (104 to 166) were never the longest job.
- The queue is GitHub's: 25 minutes on 2026-12-30, and 42 minutes without a runner before that, during its incident "Run start delays for Actions runners". On other days 5 to 19 s.

Done:
- **pytest** in parallel (`pytest-xdist`, one process per file). `make test` and `make check-fast` too; `PYTEST_WORKERS=0` runs them in one process.
- **Browser tests** in two shards. Their API gives a second code after 30 s; the default stays 60 s and has a test.
- **Timeouts** of 8 to 12 minutes per job. They do not count the queue.
- **Load tests** stay as they are on pull requests, 5 million rows included: they run beside longer jobs, so a smaller set would not end the run earlier.
- **Three hidden faults** that the new timing showed. Two were in tests (an order of tests, an event loop that ended before its job). One was in the application: of two scenarios run again together, the second could put the first one's old run back into the link.

Evidence: run 52950013036 on Linux: `python` 284 s, `e2e` 272 and 231 s, `load` 233 s; the same tests as before (1973 pytest, 179 Playwright, 803 Vitest, 11 load). Its `web` job failed on the fault in the application, which is fixed after it. SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`) equal to the baseline.

## Findings of the full audit (branch `fix/audit-p1-and-defense-polish`, ADR-0030)
Status: pull request into `main`, waits for the review of the human. Source: the full audit of 2026-12-30; its report is kept locally and is not in git.

Done:
- **SEC-1.** A JSON body has at most 64 KB (413 before it is read; the upload of files has its own limits). A 422 names at most 20 errors with their total and never repeats the input.
- **BE-1.** Quarantined rows cover their day, so one bad amount on the first of a month no longer removes the month. Months that are really incomplete stay out of the monthly figures, and every page names them with dates and rows.
- **FE-3.** A workspace without a session shows "Sign in to open this data set", with the sign-in and a way to the built-in data. A refusal makes the page ask again who is signed in.
- **PR-1.** No interval and no probability where every simulated year gives the same change, in the cards, the fan chart, the scenario comparison and Excel. Saved scenarios follow the same rule.
- **PR-2.** The simulator names the backtest error of the outcome on screen; above 15 % it is a warning (A-058).
- **PR-3.** The head of a printed page names data set, period, metric and filters.
- **PR-4.** `make e6` ran on the real hotel file (Real data, 119,390 rows): largest relative residual 6.71e-16, 717 rows quarantined, the same as the stored result. The hotel database is in `data/gold/` on this computer.

Evidence (2026-12-30, local, Windows):
- `make check`: pytest 1973 passed, Vitest 803 passed (40 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- Playwright with axe on a copy of `S-42`, no violation: 175 passed, 4 skipped (they need an older release of the data).
- A running server with a copy of `S-42`: 666 KB of invalid JSON, four in parallel, 413 with 127 bytes, `/health` at most 21 ms.
- SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`) and `analytic_M.duckdb` equal to the baseline. `app_state.sqlite` has the entries of the E6 load and is otherwise the same.

Open:
- SEC-2 (deployment) gets a pull request of its own.
- No independent review of this branch.

Next: the human reviews the pull request; then SEC-2 and Phase 9.

## Accounts with a password (branch `feat/auth-credentials-signup-signin`, ADR-0029)
Status: merged into `main` (PR #16, merge commit `c3a94a9`, 2026-12-29).

Done:
- **Create account and Sign in** with an address and a password, next to Google, Facebook and the one-time code. A code from the mail confirms the address; "Forgot password?" sets a new password with one.
- **Storage.** Argon2id; a registration is no user before its code comes back; codes have a purpose. Older state files get the new tables at the first start.
- **Interface.** One window with two tabs, the providers on both, and one step for all codes.

Independent security review (fresh context, two rounds): 1 Must-Fix, 6 Should-Fix and 4 Minor. All are fixed except two Minor ones: the new holder of a reassigned Workspace address joins the old account (documented), and state files made by earlier commits of this branch do not work (they were never released). The Must-Fix one: when the mail for a new password did not leave, the next answer told that there is an account. The fixes of the second round had no third review.

Evidence (2026-12-29, local, Windows):
- Every step of `make check`: pytest 1948 passed, Vitest 786 passed (40 files), mypy, ruff and import-linter clean. `pnpm build` succeeded. `make check` itself stops at the linter here, because of scripts in `.tmp_defense/` and `docs/defense/` that are not in git; both were left out.
- Playwright with axe on a copy of `S-42`, no violation: 171 passed, 4 skipped.
- SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`), `analytic_M.duckdb` and `app_state.sqlite` equal to the baseline.

Open:
- No real sign-in with Google or Facebook and no real mail was tried; credentials are needed.
- A password cannot be changed from inside the account, only over "Forgot password?".

## Accounts and private workspaces (branch `feat/auth-and-private-workspaces`, ADR-0028)
Status: merged into `main` (PR #15, merge commit `3c28423`, 2026-12-28).

Done:
- **Sign-in** with a code by e-mail (console, SMTP or Resend), Google and Facebook. Guests keep all pages on the built-in data.
- **Private workspaces.** Uploads, jobs and workspaces have an owner; for everybody else they do not exist (404).
- **Interface.** Sign-in window, account menu, and the way of a guest from "Upload dataset" through the sign-in into the wizard.
- **Limits** per person and for the server on uploads and waiting jobs; 50 saved scenarios per data set.

Independent security review (fresh context, two rounds): 4 Must-Fix and 7 Should-Fix. All are fixed except one, which is up to the host and is documented: a proxy has to set `X-Forwarded-For` itself. The Must-Fix ones: the limit of codes counted every IPv6 address on its own; guests could save scenarios without limit, first in number and then in size; an upload under way showed its file to the next person in the same tab. The fixes of the second round had no third review.

Evidence (2026-12-28, local, Windows):
- `make check`: pytest 1885 passed, Vitest 769 passed (39 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- `make load`: 11 passed before the last fixes of the review; the CI runs it again.
- Playwright with axe on a copy of `S-42`, no violation: 169 passed, 4 skipped. The two runs before had failures: a wait of 5 s in a test that has to queue behind others (fixed), and a crash 0xC0000005 of a Playwright worker in each, see the memory note in `docs/known_limitations.md`.
- SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`), `analytic_M.duckdb` and `app_state.sqlite` equal to the baseline; `content_hash` `cc6e01ce63bbe38a…`.

Open:
- No real sign-in with Google or Facebook and no real mail was tried; credentials are needed.
- The pictures in `docs/screens/` do not show the account in the sidebar yet.
- An account cannot be deleted in the application.

## Uploads of up to 2 GB and 15 million rows (branch `feat/scalable-ingest-15m`, ADR-0027)
Status: merged into `main` (PR #14, merge commit `e73fe78`, 2026-12-28).

Done:
- **Limits** from the environment (`INGEST_MAX_MB`, `INGEST_MAX_ROWS`, `DUCKDB_MEMORY_LIMIT`, `DUCKDB_THREADS`, `INGEST_TIMEOUT_SEC`), `GET /ingest/limits`, and a wizard that reads them and recommends `.csv.gz` or `.parquet` above two million rows.
- **`.csv.gz`**, unpacked as a stream with a limit of its own.
- **Pipeline.** The layers are built in a work database that is thrown away. A published workspace holds the tables the application reads and nothing else.
- **Load tests** `tests/load` (`make load`, `make load-heavy`), also as a job of the CI.

Independent review (fresh context): 2 Must-Fix, 2 Should-Fix, 3 Minor, all fixed. A refused large upload lost its 413 in browsers, because the connection was closed while they were sending; the first parallel writes to a new state file could fail with 500. The first of them was checked again in Chromium with 62 to 900 MB. The fixes had no second review.

Evidence (2026-12-28, local, Windows):
- `make load` and `make load-heavy`: 11 and 3 passed. 15 million rows: ETL 68 to 70 s, worker at most 1249 MiB, `/health` at most 78 ms.
- `make check`: pytest 1750 passed, Vitest 722 passed (38 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- Playwright with axe on a copy of `S-42`, no violation: 166 passed, 4 skipped.
- SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`), `analytic_M.duckdb` and `app_state.sqlite` equal to the baseline.

Open:
- An upload that breaks off starts again; there is no progress bar for the transfer.
- Smaller memory limits were not measured.

## Data ingest through the UI and isolated workspaces (branch `feat/ui-data-ingest`, ADR-0026)
Status: merged into `main` (PR #13, merge commit `11394f7`, 2026-12-28).

Done:
- **Upload.** "Upload dataset" in the sidebar: CSV, Parquet, JSON and NDJSON up to 25 MB, 1,000,000 rows and 100 columns. Three steps: upload, map columns, build and verify. The server suggests a mapping; it asks when dates or decimals can be read in two ways.
- **Workspaces.** Every upload gets `data/workspaces/<id>/` and a row in `app_state.sqlite`. Its id is a profile id, so every page, link and explain key works with `?profile=`. A workspace can be deleted, the built-in data sets cannot.
- **Pipeline.** The flat pipeline of ADR-0019 in a child process: DuckDB with 256 MB and two threads, one job at a time, `analytic.duckdb.tmp` and `os.replace`.
- **What-If** on uploads only where the elasticity can be estimated, with standard errors that fit few segments (A-055).
- **Dataset selector** in the sidebar replaces the profile selector.

Independent review (fresh context): 2 Must-Fix, 5 Should-Fix, 4 Minor. All are fixed except one, which is only reduced and documented: the What-If fit of an upload runs in the API process (the regression matrix is now limited to 5 instead of 15 million numbers).

Evidence (2026-12-28, local, Windows):
- `make check`: pytest 1722 passed, Vitest 722 passed (38 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- Playwright with axe on a copy of `S-42`, no violation: 165 passed, 4 skipped, twice in a row on the final code. The run before failed once on `/methods` with a syntax error in a bundle that is valid on disk; the cause is not proven, see the memory note in `docs/known_limitations.md`.
- SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`), `analytic_M.duckdb` and `app_state.sqlite` equal to the baseline; `content_hash` `cc6e01ce63bbe38a…`.
- Memory of the child: peak 464 MiB for a CSV of 19.4 MB with 750,000 rows, 5.5 s.

Open:
- The API process and the child together do not fit into a host with 512 MB.
- The four skipped tests of Release Diff need an older release.
- The fixes after the review were checked by tests, not by a second review.
- Disabled pages still say "Not available for this profile", while the selector says "Dataset".

## Lineage badges and demo scenarios (branch `fix/lineage-badges-and-demo-scenarios`)
Status: pull request into `main`, waits for the review of the human. Frontend only: `src/kpitree/`, the API and the data did not change.

Done:
- **Badges of the blast radius.** A badge has two short lines, the figure and what it is of ("1.5% of the value", "part of the change", "fewer quarantined"), instead of one line that was cut. Nodes are 64 px high (was 58) with a gap of 14 px (was 10).
- **Visual test.** `visual_qa.spec.ts` checks at 1440 and 1280 px, for the two largest amounts and for every rule, that no badge is cut, leaves its node or the canvas, or covers another node. It fails on the build before the fix ("▼ 3,274 fewer quarantined" was cut).
- **Demo scenarios.** The local `app_state.sqlite` (not in git) holds "Premium Rate +8%" and "Economy Rate +8%", both without filters, on one baseline. The draft `test` was deleted through the API. A smaller fleet in Kyiv was not used: on `S-42` it changes revenue by exactly 0, so there is nothing to compare.
- **Report test.** It expected the names of offered scenarios and failed on a database with two saved ones; it now compares the sheet with the names the page was given.

Evidence (2026-12-27, local, Windows):
- `make check`: pytest 1399 passed, Vitest 665 passed (34 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- Playwright with axe on a copy of `S-42`, no violation: 161 passed, 4 skipped, with two saved scenarios and with none. One earlier run without scenarios failed once in `1-overview` on a name inside axe-core that was wrong by one bit; see the memory note in `docs/known_limitations.md`.
- SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`) and `analytic_M.duckdb` equal to the baseline; `content_hash` `cc6e01ce63bbe38a…`.

Open:
- The four skipped tests of Release Diff need an older release. Tier T runs in CI only.
- No independent review of the diff was made.

Next: the human reviews the pull request; then the memory test and Phase 9 as below.

## Precision Studio UI (branch `feat/ui-ux-precision-studio`, ADR-0025)
Status: pull request into `main`, waits for the review of the human. Frontend only: `src/kpitree/`, the API and the data did not change.

Done:
- **Design system.** New palette by tokens, cards with 8 px corners and a light shadow, trays for related cards, a tactile switch, tabular figures, 1.5 px trend lines with a light gradient. The data version moved from the header to the footer.
- **KPI tree.** The flicker is gone. Before, one hover changed the style of nodes 30 times and rebuilt 28 elements on the profit tree; now neither happens and no box moves.
- **Explain drawer.** Titles in words (A2-03), verdict first, proof one click below.
- **What-If.** Three groups (Executive Verdict, Stochastic Projections, Decision Solver), a tick at 0 % and the seen range on the sliders, three counts over the operating zone, saving waits for the answer and sends one request (A4-03).
- **Navigation.** The report button stands beside the page title, the filters are a named region (A5-07), Revenue/Profit and the treemap zoom are in the link (A4-01), the lineage graph is readable at 1440 px with a lane per layer (A5-09).
- **Visual tests.** `web/e2e/visual_qa.spec.ts`: all 10 pages at 1440, 1280 and 375 px, the open drawer, the tree under the pointer.

Evidence (2026-12-27, local, Windows):
- `make check`: pytest 1399 passed, Vitest 665 passed (34 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- Playwright with axe, no violation: copy of `S-42` 157 passed, 4 skipped; tier T 157 passed, 4 skipped (the four need an older release).
- SHA-256 of `analytic.duckdb` (`aa0cfd432a0f90d3…`) and `analytic_M.duckdb` equal to the baseline; `content_hash` `cc6e01ce63bbe38a…`.

Two older end-to-end tests were adapted, not weakened: one opens "Technical proof" before it reads the formula, one waits for the zoom, which now goes through the link.

Open:
- No independent review of the diff was made.
- The four skipped tests of Release Diff did not run on this branch.

Next: the human reviews the pull request; then the memory test and Phase 9 as below.

## Product UX and performance (branch `feat/product-ux-and-perf`, ADR-0024)
Status: pull request into `main`, waits for the review of the human. Six improvements requested by the human on 2026-12-26. No ETL output, table or `content_hash` change.

Done:
- **Saved scenarios.** `PATCH` and `DELETE /whatif/scenarios/{scenario_id}`, with "Rename" and "Delete" on Scenario Comparison and What-If. The stored result cannot change (A-030, changed by the human's request).
- **What changed behind a shared factor.** `shared_factor_breakdown` in `/decomposition/concentration` and a table next to "Not located" (A-053, ADR-0022 amendment).
- **Source headers (M20).** Any header works in a flat CSV: names are normalized, `column_mapping` in the profile maps the rest, names of the loader cannot clash (ADR-0019 amendment). Nothing about the file is guessed any more, and a file that DuckDB does not read to the end is refused.
- **Tornado (A1-08).** Bars whose reaction the data do not show carry `unmeasured` and `notice`; the page draws them pale and hatched.
- **Goal seek.** `POST /whatif/goal-seek` and a panel on What-If: the value of one lever that gives a wanted change of revenue. Profit is refused because of E4, a price without a measured reaction as well.
- **Speed.** Each model is fitted once per data version, the bridge converts each decimal once, the blast radius keeps the totals per rule.

Latency (Synthetic, calibrated; 100 warm requests, median / p95 in ms; `experiments/results/history/`, files `*_20261226T15*.md` before and `*_20261226T16*.md` after):

| Endpoint | S-42 before | S-42 after | M-42 before | M-42 after |
|---|---|---|---|---|
| Backtest | 124.9 / 132.8 | 65.3 / 68.8 | 355.1 / 363.8 | 130.5 / 136.5 |
| Factor bridge | 129.6 / 137.2 | 52.7 / 54.8 | 300.5 / 314.4 | 85.8 / 89.5 |
| Blast radius | 33.2 / 35.5 | 21.5 / 22.8 | 123.6 / 135.6 | 22.7 / 24.2 |
| Simulate (not changed) | 58.8 / 60.9 | 60.2 / 66.2 | 112.2 / 120.0 | 114.4 / 123.5 |

Goal seek: 30.3 / 32.3 on S-42, 43.7 / 46.7 on M-42.

Evidence (2026-12-26, local, Windows):
- `make check`: pytest 1399 passed, Vitest 622 passed (32 files), mypy, ruff and import-linter clean. `pnpm build` succeeded (main bundle 2,015 kB, 652 kB with gzip).
- Playwright with axe, no violation: copy of `S-42` 108 passed, 4 skipped; tier T 111 passed, 1 skipped (they need an older release).
- 550 stored requests on `S-42` and on `M-42` give the same answers as `main`, apart from the new fields.
- SHA-256 of all files in `data/` and `app_state/` equal to the baseline; `analytic.duckdb` `aa0cfd432a0f90d3…`, `content_hash` `cc6e01ce63bbe38a…`.
- Independent review of the backend: 1 major finding (a quote that nothing closes dropped the rest of a CSV without a word) and 4 smaller ones, all fixed with tests. The fixes and the frontend were not reviewed again by an independent reviewer.

Open:
- Tier L was not measured again: `data/bench` was deleted on 2026-12-26. The figures of E5 describe the code before this branch.
- E6 was not repeated with the new CSV reader: the real hotel file is not on this computer. The test fixture gives the same `content_hash`.
- On phones the labels of the tornado overlap (`docs/known_limitations.md`).

Next: the human reviews the pull request; then the memory test and Phase 9 as below.

## Phase 8: Experiments and docs (branch `phase/8-experiments`)
Status: gate accepted by the human (2026-12-26); merged into `main` through a pull request once CI was green.

Done:
- **Scripts.** E1 to E6 write JSON and Markdown with command, commit and environment, and a dated copy of every run (`experiments/_store.py`). `experiments/figures.py` draws seven figures from the stored JSON.
- **Repeatable.** `make experiment-data` builds M-42 and S-1 to S-4, `make experiments-all` runs E4 on all six data sets and E1 to E3 on S-42 and M-42 (`make experiments`: S-42 only), `make e5`, `make e5-table`, `make e6`, `make figures`.
- **Tier L.** The first ETL run on L ran out of memory; gold is now built in batches of vehicles (ADR-0023). `content_hash` of S-42 and M-42 is unchanged. The run also found one pickup a minute before its vehicle joined the fleet (generator, fixed; S and M are unchanged).
- **Docs.** `README.md`, `docs/modelled_vs_real.md` (with sources and licences), limitations of Phase 8. The data dictionary is generated and tested since Phase 1.

Results (Synthetic, calibrated, except E3: random scenarios, and E6: real data):
- E1: defects recall and precision 1.0000 on S and M. Events: sign right for 6 of 6; within 2 % of the change for 2 of 6 on S and 1 of 6 on M. Target missed.
- E2: on `S-42`, 36 months, today's tariffs give +6.80 % revenue at tariff, today's cost rules -48.73 % profit. A second calculation from the ground truth agrees to the cent.
- E3: largest relative residual of LMDI 1.51e-15 on 10,000 scenarios.
- E4: WAPE on six data sets 2.8 to 4.9 % for revenue (target 15 % met) and 65 to 94 % for profit (missed). Repeating last year without a model gives 3.8 to 5.3 % and 90 to 121 %. 32 of 72 months of revenue and 22 of 72 of profit are inside the 90 % interval; 64.8 are expected.
- E5: ETL 3.6 s on S, 110.4 s on M, 1,795.6 s on L; peak RAM 714, 4,192 and 4,690 MiB; spill 0, 3,245 and 32,150 MiB. All checks against the ground truth pass on every tier. Three endpoints miss 500 ms on L.
- E6: largest relative residual 6.7e-16, 717 of 119,390 rows quarantined, as in Phase 7.

Evidence (2026-12-26, local, Windows):
- `make experiments-all` twice from clean commits (`01a364a`, `9dff301`): every number of E1 to E4 equals the runs of 2026-12-24; only times differ.
- `make experiment-data` in an empty data root: the five content hashes equal those of the existing databases.
- `make check`: pytest 1160 passed, Vitest 564 passed (28 files), mypy, ruff and import-linter clean.
- Playwright with axe (2026-12-25, after the last change of the application code): copy of `S-42` 94 passed, 1 skipped; tier T 94 passed, 1 skipped.
- SHA-256 of the published and the experiment databases and of `app_state.sqlite` unchanged.
- Independent review: 12 findings, 1 blocking (a placeholder in this file) and 4 major: E4 without its simple reference, a wrong reason why nothing was calibrated, "all six data sets" for E1 to E3, a target line where the KB sets none. All fixed; the fixes were not reviewed again.

Open:
- A memory test of this computer (`docs/known_limitations.md`, Phase 8). If the memory has to run slower, repeat E5.
- E5 on the large real file (Evo) and a calibration with real data are not done, by decision of the human (2026-12-26); `docs/modelled_vs_real.md` says so.
- Closed: the thesis reports both errors of E1 (A-018). `data/bench` (9.9 GB) was deleted; `make e5` builds it again.

Next: the human tests the memory and installs Docker, then Phase 9 (hardening: Docker, clean clone, DoD checklist) after the "go".

## Fixes after the full audit (branch `fix/post-expansion-audit`)
Status: merged into `main` with the human's "ok" (PR #8, merge commit `946b381`, 2026-12-24); CI was green in all three jobs. The audit (`docs/audits/full_system_audit_post_expansion.md`) found 0 CRITICAL, 2 HIGH, 11 MEDIUM and 54 LOW. After the fixes: 0 CRITICAL, 0 HIGH, 1 MEDIUM (the Docker image, Phase 9). No ETL, table or `content_hash` change, no new feature.

Done (section 9 of the audit report has the full list):
- **H-1, shared factors.** Capacity and Utilization are one value for the whole selection, so they get no verdict, no ranking and no tiles; E1 reports G2 and G3 as not located (A-053, ADR-0022 amendment).
- **H-2.** The property test for the top K is right now; 30 of 30 runs with an empty Hypothesis store passed (6 of 30 failed before).
- **Wording.** No cell of the operating zone is called safe; What-If names levers without an observed range and the hard capacity cap; the backtest shows the expected months inside the interval (10.8 of 12) and the frozen cost rates (-32.80M UAH of an error of -13.78M UAH on `S-42`, Synthetic, calibrated).
- **API.** 422 for a month outside the calendar and for a PIT period outside the data, 503 instead of 500 when the DuckDB temp directory cannot be made, notice `no_data`.
- **Accessibility.** Title and focus per page, no page wider than the window at 320 and 375 px, darker hatch, one tab stop for the lineage graph; new `web/e2e/a11y.spec.ts`.
- **Evidence files.** `experiments/api_latency.py` keeps every run in `experiments/results/history/`; the earlier runs were restored there from git. E1 and `whatif_check` (six databases) repeated: only hashes, timings and the two ranks changed. `S-42`: sha256 `472fd5aef355f7d7…`.

Evidence (2026-12-24, local, Windows):
- `make check`: pytest 1146 passed, Vitest 564 passed (28 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- Playwright with axe, no violation: copy of `S-42` with an invented older release 95 passed; tier T 91 passed, 4 skipped (they need an older release).
- SHA-256 of all 847 files in `data/` and the 3 in `app_state/` equal to the baseline; `content_hash` `cc6e01ce63bbe38a…`.

Open:
- One hash check read a wrong copy of a raw tier M file (`bookings/extract_month=2025-05`) from the memory of the machine; a read past the cache and every later read gave the hash of the manifest, so the file is intact. Together with the native crashes 0xC0000005 noted below this may be a memory fault; a memory test is advised before the measurements of Phase 8.
- Accepted findings: `docs/known_limitations.md`, "Post-expansion audit".

## Visual analytics suite (branch `feat/visual-analytics-suite`, ADR-0022)
Status: merged into `main` with the human's "ok" (PR #7, merge commit `813b324`, 2026-12-24); CI was green in all three jobs. Audited afterwards, see the section above. Four features requested by the human on 2026-12-24. No ETL, table or `content_hash` change; new YAML block `quality.impact` (optional).

Done:
- **F1, DQ blast radius** (`GET /lineage/blast-radius`, `/lineage`). Switching error rules off shows the rows that would pass the gate, the nodes and edges they reach and the phantom amount on the KPIs. All error rules of `S-42` (Synthetic, calibrated): 7,278 rows, phantom 21,287,239.95 UAH, 1.5 % of revenue over 36 months.
- **F2, safe operating zone** (`POST /whatif/surface`, `/what-if`). A grid of point estimates over two levers with the break-even line and four reliability classes. A click sets both sliders and runs the Monte Carlo. Price ECON against fleet of Kyiv on `S-42`: 22 of 225 cells without a loss at the point estimate, 165 extrapolated; price SUV: every cell that changes it is marked unidentified.
- **F3, concentration of a change** (`GET /decomposition/concentration`, `/tree?view=concentration`). Treemap total, factor, dimensions; HHI, share of the top fifth, verdict localized or systemic (A-050).
- **F4, scenario backtest** (`GET /whatif/backtest`, `/backtest`). 2025 predicted from 2023-2024 on `S-42`: revenue WAPE 4.9 %, bias -4.7 %, 3 of 12 months inside the 90 % interval; profit WAPE 71.9 %, bias +42.7 %, 4 of 12 inside. The profit error of -13.78M UAH is volume +21.69M, price -2.67M and cost rates -32.80M: the model holds the cost rates of 2024, the data raise them.

Evidence (2026-12-24, local, Windows):
- pytest 1132 passed, Vitest 554 passed (28 files), mypy, ruff and import-linter clean; `pnpm build` succeeded (main bundle 1,992 kB, 637 kB with gzip and 645 kB as Vite counts it; 595 kB before the fourth sprint).
- Playwright with axe, no violation, `--repeat-each=2`: copy of `S-42` 182 passed; tier T 174 passed, 8 skipped (they need an older release).
- 21,508 numbers of the four responses on S, T and the hotel fixture explain to their own value (QA script). Largest relative residual: concentration 1.3e-14, backtest 3e-15.
- SHA-256 of `analytic.duckdb`, `analytic_M.duckdb`, `app_state.sqlite` and the five files in `data/tmp/whatif` unchanged; `content_hash` `cc6e01ce63bbe38a…`. `simulate` byte-identical in 54 runs.
- p95 on tier S (`experiments/results/history/api_latency_S-42-92bad0d5_20261224T172014Z.md`): surface 43.5 ms, backtest 124.8 ms, concentration 65.1 ms, blast radius 35.1 ms.
- Independent review: no critical finding, 3 high ones, all fixed, all about wording: "safe" under a revenue map, "inside the observed data" for levers nobody checked, and the meaning of "systemic". Medium ones fixed too: segments that stood still could fill the top K, entrants were missing from the tree, a wrong formula in Explain for the interval, a second copy of the scenario formula, two 500 answers (one older than this branch).

Open:
- `ConcentrationView.tsx` and `BacktestPage.tsx` have about 700 lines each and should be split. "Interval contains 0" and the price-range check are written in three modules.
- The backtest page finds synthetic data by its label.
- Closed in the audit fixes: a keyboard user passed the graph nodes before the rule switches on `/lineage`.
- At 640 px width one label of the backtest waterfall is cut.
- Vitest workers ended with the native crash 0xC0000005 in 2 of 8 full runs on this machine, in `report.test.tsx` where it was recorded; the other six passed.

## Fourth sprint (branch `feat/senior-expansion`, ADR-0021)
Status: merged into `main` (PR #6, merge commit `726dab8`). Four directions, approved by the human on 2026-12-24 before Phase 8; they build on the third sprint.

Done:
- **A, data trust in money.** `GET /quality/summary` gets a `materiality` block: the value carried by rejected rows, split by rule into rows that can be valued, rows in another currency and rows without a usable amount. It is a weight, not lost revenue. The profile names the amount fields in a `quality` block.
- **B, executive report and re-run (frontend).** The report is built from answers of one data version only and lists scenarios saved on older data by name. "Run again on current data" on Scenario Comparison saves the stored levers as a new scenario `<name> (run N)`; the old one stays (A-030).
- **C, release archive and release diff.** The ETL keeps up to 12 earlier versions of the monthly table next to the live file. `GET /audit/release-diff` compares the live release with an older one: revised months, the change by factor and by dimension, the largest segments. History starts with the first publication after this change, so the demo shows one release until then.
- **D, unmeasured price reactions.** `/whatif/simulate` and stored scenarios get `unmeasured`: the groups with a changed rate whose reaction the data do not show, and `leading`, true when they carry at least half of the sum of absolute price effects. It covers the price part only. Backend written (`metrics/whatif.py`, `api/routes/whatif.py`) with unit tests built from hand-made entries, a revenue-only case and an API case for a result stored without the field. Checked read-only on `S-42-92bad0d5` (Synthetic, calibrated): price +10 % on every class gives groups `["SUV"]` and `leading` true.

Evidence (2026-12-24, local, Windows):
- `make check`: pytest 742 passed, Vitest 406 passed (24 files), mypy, ruff and import-linter clean. `pnpm build` succeeded.
- Playwright with axe, no violation: copy of `S-42` 108 passed and 8 skipped with `--repeat-each=2` (4 tests need a second release), tier T after a monthly replay 57 passed and 1 skipped, copy of `S-42` with an invented older release 58 passed.
- `S-42` built again from raw in a scratch directory: `content_hash` `cc6e01ce63bbe38a…`, equal to the published one. SHA-256 of `analytic.duckdb`, `analytic_M.duckdb`, `app_state.sqlite` and the five files in `data/tmp/whatif` unchanged.
- Rejected rows of `S-42` (Synthetic, calibrated): 43,383,014.29 UAH in 6,275 rows; 728 rows in another currency and 275 without a usable amount are counted only. An independent sum over the payloads gives the same figures per rule.
- Release Diff with 12 archives on tier S: median 285.1 ms, p95 295.3 ms, target 500 ms (`experiments/results/api_latency_S-42-92bad0d5_releases12.md`).
- Independent review: no critical finding, 3 high ones, all fixed: a verdict that spoke for all metrics, a percentage of a share in the report, a wrong sentence about the interval.

Open:
- The demo shows one release until different data are published; `tests/make_release_pair.py` makes an invented pair on a copy.
- One of 22 runs of a reviewer's scratch script (archive 12 times, compare) ended with a native crash without a trace; it was not reproduced. The archive is written before the live file is replaced, so such a crash would stop a publication and leave the live data as they were.
- `_align`, `_fetch` and two other private helpers are imported across modules.

## Post-Phase 7 features before Phase 8 (ADR-0020)
Status: F1 stage 1 is merged into `main` (PR #3, merge commit `ab1a9dd`, 2026-12-23 22:48 UTC; CI on `main` green, run 51456834593). F2 is merged with the human's "ok" (PR #4, merge commit `4f29518`, 2026-12-24; CI green, run 51556005025). The third sprint (M11, decision robustness, F3) is merged into `main` (PR #5, merge commit `8a51511`).

Decided (2026-12-24): F1 stage 1 (PIT audits for cost rules and fleet, no ETL change), then F2 (change drivers). F1 stage 2 is not done. F3 is approved; F4 is split: decision robustness now, the solver after E4 (ADR-0020, amendment); F5 and F6 after Phase 8 (changed by ADR-0021: built in the fourth sprint). Plan: `docs/POST_PHASE7_FEATURE_ROADMAP.md`.

Third sprint, done:
- **M11 and false "stale".** `data_version` names the content (start of `content_hash`), so publishing the same data again keeps scenarios current (ADR-0017, amendment). An open tab moves to one version, says so, and the Explain drawer says when it explains newer data. No migration of `app_state.sqlite`: a scenario saved earlier stays current while its exact file is live and is shown as older after any later publication, even of the same data (`docs/known_limitations.md`, "Behaviours to know").
- **Decision robustness.** `/whatif/simulate` has a `robustness` block and What-If a panel "Does the rate change hold up?": every break-even elasticity of a rate change, solved exactly (no grid), against the 95 % interval. No solver, no ground truth. Where the interval contains 0 the page gives the break-even and no amount.
- On `S-42-92bad0d5` (Synthetic, calibrated), price +10 % per class: ECON does not pay off (break-even -1.05, estimate -1.51, -2.96M UAH); COMP and VAN are undecided; PREM pays off with the break-even at the edge of its interval (-1.01); SUV is not measured (interval -0.40 to 0.28, break-even -1.02).
- **F3, factor bridge.** `GET /decomposition/bridge` and "Over time" on KPI Tree: up to 36 months against the month before (with chained sums) or the same month last year (no sum). Every step has the values and the explain keys of `/decomposition` of the same pair (tested on both profiles). Median 126.7 ms, p95 130.8 ms for 35 steps of profit on tier S (`experiments/results/history/api_latency_S-42-92bad0d5_20261224T100442Z.md`).
- Evidence: `make check` with pytest 626 passed, Vitest 304 passed (22 files); `pnpm build` succeeded (main bundle 595 kB gzipped); Playwright with axe 36 tests, 108 of 108 with `--repeat-each=3` on a copy of `S-42`, 36 of 36 on tier T. SHA-256 of `analytic.duckdb` and `app_state.sqlite` unchanged; `content_hash` `cc6e01ce63bbe38a…`.
- The first CI run (51562824319) failed on two new browser tests that assumed tier S data; tier T has six months and no measured elasticity. The tests no longer depend on the tier.
- `make data` ignores `KPITREE_DATA_DIR`: it wrote `T-1-c60531c1` again into `data/raw` and `data/ground_truth` (raw rows compared with an older copy: equal). Written up in `docs/known_limitations.md`: the generator takes `--out`, `make data` does not pass it.
- Open: one of the `make screens` runs failed on one test right after a source edit; its output was not kept, so the cause is unknown. Nine repeats and the 108 tests above passed.
- Closed for the cards in the fourth sprint (ADR-0021, decision D): the total of a scenario includes classes whose reaction is not measured; the panel said so, the cards above did not. The API now names these classes in `unmeasured`.
- Open: a link with the lever key `"*"` moves the numbers but leaves the sliders of the single classes at 0 (older behaviour; the page never writes such a link).

F1 stage 1, done:
- `/audit/pit` and the PIT Audit page serve three audits declared in the profile: tariffs (unchanged figures), cost rules (profit, by component) and fleet (what moved between segments). No ETL, table or `content_hash` change.
- On `S-42-92bad0d5` (Synthetic, calibrated), whole history: today's cost rules give a profit of 92,690,662.15 UAH against 180,792,994 UAH point-in-time; today's fleet keys move 32,465,200.46 UAH of booking value between segments, with equal totals.
- Evidence: `make check` with pytest 556 passed, Vitest 268 passed (18 files); `pnpm build` succeeded; Playwright with axe 31 passed on database copies; SHA-256 of `analytic.duckdb` and `app_state.sqlite` unchanged.

F2 change drivers, done:
- `GET /decomposition` has a `drivers` block: factors by the size of their total effect, and per dimension the three largest values, the net of the others, and rises against falls. It is computed from the finished decomposition (`metrics/drivers.py`), with no new query, YAML key or table.
- "What changed" panel on KPI Tree (filter by a value, compare with the same month last year, open What-If with the filters, Excel through "Show as table") and a two-line version on Overview. The wording says "accounting split, not a proof of cause".
- Every number has an `explain_key`; the hotel profile is covered by API and browser tests.
- E1 stores `localisation`: the rank of each planted value inside its planted factor, without filters (`S-42-92bad0d5`, Synthetic, calibrated; one run, one seed). First or among the planted places for G1, G6 and SUV of G4; ECON of G4 is 5 of 5 found against 2 of 5 planted. Nothing was tuned. **Corrected on 2026-12-24:** the ranks first given for G2 (1 of 9) and G3 (5 of 9) measured the size of the branch, not detection, because Capacity and Utilization are one value for the whole selection (A-053). E1 now reports both as not located; their effect sizes are not affected.
- Evidence: `make check` with pytest 571 passed, Vitest 277 passed (19 files); `pnpm build` succeeded; Playwright with axe 32 tests, 96 of 96 with `--repeat-each=3` on database copies. One earlier run lost a browser worker to a Windows access violation (0xC0000005); it did not repeat. SHA-256 of `analytic.duckdb` and `app_state.sqlite` unchanged; `content_hash` `cc6e01ce63bbe38a…`.
- Ideas for the next step, no code: `docs/POST_SPRINT_SENIOR_IDEAS.md`. It corrects the 48.33M UAH of roadmap F6: 4.95M of it is on rows in other currencies (R05).
- Deviation from the roadmap: the headline text of `/overview` is unchanged; the summary on Overview reads the `drivers` of `/decomposition`.

## Audit fixes, second round (branch `fix/audit-medium`)
Status: merged into `main` with the human's "ok" (PR #2, merge commit `baf4ef0`, 2026-12-23); CI was green in all three jobs.

Done:
- Fixed with regression tests seen failing before: M2, M3, M14, M15, M16, M17, M18 (section 13 of `docs/audits/phase7_full_system_audit.md`).
- The remaining 12 MEDIUM and 26 LOW findings are accepted: `docs/known_limitations.md`. Two LOW findings are closed (negative `price_total`, old screenshots).
- `whatif_check.py` repeated on six databases: only determinism hashes and timings changed. `S-42`: sha256 `934a075dd00abee1…`; simulate median 35.3 ms, p95 37.7 ms; fit median 35.5 ms.
- E6 repeated on the hotel file (same SHA-256): same results, H10 rejects 0 rows. The file and everything derived from it were deleted again.
- Screenshots 1 to 8 (`make screens`, copy of the demo run) and the hotel screenshots taken again; three of the six hotel images did not change.

Evidence: `make check` with pytest 543 passed, Vitest 262 passed (18 files); `pnpm build` succeeded; Playwright with axe 29 passed. SHA-256 of all 11 local databases unchanged.

Next: F1 and F2 of the post-Phase 7 roadmap, then Phase 8 (ADR-0020).

## Phase 7: Should pages and universality test (branch `phase/7-should`)
Status: gate accepted by the human (2026-12-23) after the system audit and its fixes, merged into `main`. CI is green in all three jobs (run 51377063989).

Done:
- Scenario Comparison (up to three saved scenarios against the baseline, P5-median-P95, levers and risks, Excel) and Data Lineage & Schema (pipeline graph, Impact Mode, column schema, read-only profile).
- Second profile `hotel_bookings` on real bookings (revenue only) through a generic flat-file adapter; currency, wording, axis formats, DQ rules, lineage and experiments come from the profile (ADR-0019). `engine/` unchanged.
- E6 (`make e6`, `experiments/e6_hotel_bookings.py`); findings and the line count of the generalisation in `docs/audits/phase7_universality_summary.md`.
- Screenshots in `docs/screens/hotel_bookings/`, `docs/screens/7-*` and `8-*`. CI publishes the second profile from the test fixture and switches to it in the browser.
- Assumptions A-042..A-047.

Evidence (runs on this machine, after the raw data set was deleted):
- `make check`: pytest 468 passed, Vitest 251 passed (17 files), ruff, mypy (86 files), import-linter (6 kept), `tsc`, ESLint, Prettier.
- `pnpm build`: main bundle 1,796 kB, 585 kB gzipped.
- Playwright with axe: 25 passed (demo run `S-42-92bad0d5`, second profile from the fixture).
- E6: 222 decompositions, largest relative LMDI residual 6.7e-16; 717 of 119,390 rows quarantined.
- `data/gold/analytic.duckdb` and `app_state/app_state.sqlite`: SHA-256 unchanged over the phase.

Reviewer (one pass, no blocking finding), 8 findings: fixed with tests (Impact Mode claimed "nothing depends" while loading; report of stored scenarios named the current data version; first month of a flat file served as complete; `dq_warnings` edge missing; last scenario tick), fixed (room type read twice; booking date of KB §3.12 not derived), recorded as open (A-047: no KPI layer and no column dependencies in the lineage graph). The fixes were not re-reviewed.

Open:
- Closed: `.claude/rules/web.md` and `.claude/agents/frontend-engineer.md` said money is in ₴; both now follow the profile.
- `etl/pipeline.py` passes `table=` to `validate_batch`: a contract violation would raise `TypeError` instead of `ContractError` (found while writing the flat adapter, not changed).
- The Explain title of headline numbers is a node id.

### System audit and fixes (2026-12-23)
- Audit: `docs/audits/phase7_full_system_audit.md` (0 CRITICAL, 7 HIGH, 23 MEDIUM, 28 LOW).
- Fixed with regression tests: H1 to H7, M1, M5, M6, M7, and a negative `price_total` goes to quarantine (new rule R10). Table of fixes and tests: section 12 of the report. Assumptions A-048, A-049; A-039 corrected; ADR-0013, 0015, 0019 amended.
- The order of the error rules changed (R01 after the row-local rules). `content_hash` of a rebuilt `S-42-92bad0d5` is unchanged (`cc6e01ce63bbe38a…`).
- Evidence: `make check` with pytest 538 passed, Vitest 259 passed (18 files); `pnpm build` succeeded; Playwright with axe 26 passed (copy of the demo run, second profile from the fixture).
- Not repeated: E6 (raw file deleted), What-If experiments (their stored determinism hash covers the fan baseline, which H2 changed), `make screens`.
- Open: the other 19 MEDIUM and all 28 LOW findings.

Next: see the second round above.

## Linux CI fix (branch `fix/linux-ci`)
Status: fixed, accepted by the human (2026-12-23), merged into `main` through PR #1. CI is green in all three jobs (run 51323781092).

- Symptom: the `python` job failed in every run on `main` (`f83205e`, `e23101d`, `0ada634`) on one test, `tests/generator/test_golden_and_rules.py::test_golden_content_hashes`, and only for `expected_gold`. The `web` and `e2e` jobs passed on `0ada634`.
- Cause: `expected_gold` stored raw floats of the fluid model. Their last bits depend on the BLAS kernel of the CPU and on the math library, so the hash recorded on one Windows machine could not be met on a CI runner. Bookings, tariffs, fleet, defects and money were identical everywhere.
- Fix: expectations are stored with 6 decimals (ADR-0006, amendment; generator 1.0.1), the golden hash of this table is recorded again, and a new test adds last-bit noise and expects the same hash. With four OpenBLAS kernels the hashes are identical now; before, three of the four changed them.
- The demo run `S-42-92bad0d5` was not regenerated: its id, data and published database are unchanged.
- Also: the tooltip rule of the `frontend-engineer` agent follows A-040; `CLAUDE.md` says when `gh`, merge and push to `main` are allowed.

## Phase 6: Frontend, Must pages (branch `phase/6-frontend`)
Status: gate accepted by the human (2026-12-23), merged into `main`.

Done:
- Foundation: API types generated from `docs/openapi.json` (`make api-types`), design tokens, `<Num>` with Explain, `<Chart>` and `<ChartTooltip>`, sortable tables with CSV, filters in the URL, profile switcher (ADR-0018).
- Six pages on the unchanged Phase 5 API: Overview, KPI Tree & Decomposition, What-If Simulator, SCD2 PIT Audit, Data Quality & Quarantine, Methods Lab (live comparison, stored E1 and E3).
- `src/test/domainStrings.test.ts`: no label, id or value of the profile in a component.
- Playwright on all pages: page content, clean console, axe (WCAG 2.1 A and AA; the inside of ECharts and React Flow drawings excluded), no sideways scroll at 1280 px, keyboard, cross-highlight, links. `make e2e`, `make screens` (writes `docs/screens/`), CI job `e2e` on tier T, `pnpm build` in the CI web job.
- Assumptions A-035..A-038. Temporary files and caches moved to `.claude-tmp/` (rule in `CLAUDE.md`).

Evidence (runs on this machine):
- `make check`: ruff, format, actionlint, mypy (84 files), import-linter (6 kept), pytest 433 passed, `tsc`, ESLint, Prettier, Vitest 190 passed (13 files).
- `pnpm build`: one bundle of 1,744 kB, 570 kB gzipped.
- Playwright: 11 passed on `S-42-92bad0d5`; 11 passed on the production build with an isolated tier T database (seed 1). `--repeat-each=10`: 110 of 110; the save-dialog test alone: 60 of 60.
- `make api-types` gives no difference.

Reviewer findings (5 blocking) and how each was closed:
1. A typed "-5" became +5 %: the percent field now keeps its text while it is edited (unit and browser test).
2. Old data was dimmed while new data loaded, which failed AA contrast and made a browser test flaky (12 of 60 runs): it is marked "Updating…" instead.
3. Methods Lab dropped the sign of the residual (Laspeyres +212,327 UAH, Paasche -215,272 UAH): signed on screen and in the CSV.
4. A period picked on PIT Audit changed the comparison of the other pages to a year against a month: the audit has its own `audit_from` and `audit_to`.
5. What-If showed "P(Δ > 0) < 0.1%" without levers, and judged the old answer by the new levers: the answer now carries its request.
Minor, closed: a moved lever outside the filter is explained; relative changes, tree levels and PIT days open Explain; "Show as table" under the charts whose values were reachable by mouse only; profile switch clears the right parameters; PIT list without zero rows; broken `filters` on What-If is an error; trailing slash; drill-down restarts after a filter change; elasticity reading for a positive interval; tornado rank; neutral words on PIT; Explain and Data Health error states.
Left open: a link with P1 dates only is ignored by the pages that compare a pair (the period on screen is always the one requested).

Findings about the data, shown as they are:
- E1: 2 of 6 planted events are inside the 2 % target (preliminary, Phase 8).
- What-If: the SUV elasticity interval includes 0 (A-025), so a higher SUV rate looks free of volume loss; the page warns about it.
- PIT, last 12 months: today's tariffs overstate the past by 11.97M UAH (+2.4 %).

Not verified:
- CI on GitHub was not looked at during the phase. It had already run on `main` after Phase 4 (`f83205e`) and Phase 5 (`e23101d`) and failed both times; see "Linux CI fix" above. The `e2e` job ran for the first time after the merge (`0ada634`) and passed.
- The reviewer has not re-reviewed the fixes; they are covered by the tests above.
- Print output was not checked on paper or in PDF.
- The batch selector has one batch to offer on S-42.

Deviations: `docs/openapi.json` and the API are unchanged. Two files were written to `C:` early in the phase by pre-commit and npm; both were deleted and their caches redirected.

### Feedback round after the live review (2026-12-23, 8 points)
1. Zero-mode switch: arrow keys moved the focus without choosing (failing test in Chromium, Firefox and WebKit), and the switch disappeared when an answer failed. Native radio buttons now; the switch stays on an error; the standard mode leaves no parameter in the link. By mouse the reported "cannot return" was not reproduced (720 API calls, clicks at 8 widths). On S-42 both modes give the same bars, because no segment is zero in one period; the page now says so.
2. One accessible `<Select>` instead of native selects.
3. KPI tree: the black canvas was React Flow following the dark theme of the OS; it is pinned to the light one. New cards, weighted Bézier edges, lit path, refit on resize, zoom panel.
4. Branch names through `value_labels` (A-039); the database, links and API keep ids.
5. Tooltips: a heading and two to five figures (A-040), counted by a test on every chart.
6. Rules R01..R09 explain themselves on hover and focus; texts in `contracts/pipeline.py`.
7. Formatted `.xlsx` reports (A-041); `exceljs` is a chunk of its own (926 kB, 255 kB gzipped) loaded on the first click; the main bundle is 1,772 kB (572 kB gzipped).
8. `Probability Δ {label} > 0`.

Evidence: `make check` green (pytest 436, Vitest 224 in 15 files); Playwright 21 passed on `S-42-92bad0d5` in Chromium, Firefox and WebKit, and 21 passed on the production build with tier T. The e2e suite downloads and re-reads the workbook of every table that has a visible export button.

Reviewer: 13 findings (1 blocking), all closed. Blocking: an export during a refetch put the new filters on the old rows; export now waits, and the facts of a report come from the exported answer. Others: elasticity report claimed the filters of the page; levers rounded to whole percent; tornado report without the elasticity mode; data version from a cached query; inexact texts of R03, R06, R08 and R09; sign of a subtracted cost in the tree tooltip; formulas left in two hints; ids missing in the tornado report; three charts without a tooltip test. The fixes have tests or were checked by hand; they were not re-reviewed.

Next: Phase 7 (Should) after the human's "go".

## Phase 5: API (branch `phase/5-api`)
Status: gate accepted by the human (2026-12-23), merged into `main`.

Done:
- FastAPI app factory (`kpitree.api`), 14 operations under `/api/v1`: health, meta/schema, overview, decomposition, decomposition/compare, whatif/simulate, whatif/scenarios (GET, POST), audit/pit, quality/summary, quality/quarantine, lineage, lineage/explain/{key}, benchmarks. Could endpoints (`ingest/upload`, `batches`) are not built (A-033).
- New services in `metrics/`: `compare` (Methods Lab, 24 permutations), `overview`, `quality`, `lineage`, `benchmarks`, `meta`, PIT timeline in `audit`. New public engine function `factor_inputs`.
- `Num{value, explain_key}` on every indicator number; stateless Explain by recomputation; error model `{code, message, trace_id, details}` for every non-2xx; one read-only DuckDB connection per request; scenarios in `app_state.sqlite`.
- `docs/openapi.json` snapshot with a drift test; `experiments/api_latency.py` (wired into `make bench`); ADR-0017; assumptions A-026..A-034.

Evidence (runs on this machine):
- `make check`: ruff, format, actionlint, mypy (84 files), import-linter (6 kept), pytest 433 passed (65 in `tests/api`), web checks green. Not re-run in this phase: engine and metrics tests with other hypothesis seeds (no engine change except the new `factor_inputs`).
- Latency, real HTTP to uvicorn, 30 warm requests per endpoint (`experiments/results/history/`, files `api_latency_S-42-92bad0d5_20261222T220934Z.md` and `api_latency_M-42-f1f021f5_20261222T220955Z.md`):
  - S-42: decomposition median 25.7 ms, p95 30.3 ms; whatif/simulate median 57.4 ms, p95 59.5 ms; overview p95 32.3 ms; compare p95 44.3 ms; audit/pit p95 80.7 ms (the slowest).
  - M-42: decomposition median 32.5 ms, p95 36.6 ms; whatif/simulate median 110.5 ms, p95 117.1 ms; overview p95 38.7 ms; compare p95 52.2 ms; audit/pit median 199.6 ms, p95 232.7 ms (the slowest).
  - KB targets (decomposition < 500 ms, simulate < 300 ms) are met on both tiers. A cold What-If call on M took 249.6 ms in the first run because it fits the model.
- No endpoint writes `analytic.duckdb`: `tests/api/test_api_data_access.py` hashes the file before and after all endpoints, checks that a write on the API connection fails, that `os.replace` of a new file succeeds between requests on Windows and the next request sees the new version, and that a missing file is a 503 that recovers.

Reviewer findings (11, one blocking) and how each was closed (`tests/api/test_api_review_fixes.py`):
1. Blocking: Explain of a `bench:` key returned the value of another run (41 of the headlines) or a 500 for an index out of range. It now reads the headline of the run named in the key and answers 404 for an unknown index.
2. `elapsed_us` of Methods Lab was a `Num` that Explain could never reproduce; it is a plain measured field now.
3. A `filters` value over 2,048 encoded characters and `offset` above int32 were 500; both are 422.
4. A 500 had no CORS headers, so a browser showed a network error; the generic handler adds them for an allowed origin.
5. The headline text said "did not change" when the base total was 0; it now says the value rose or fell from 0.
6. `RunOut.payload` and `NoticeOut.context` (stored experiment files) have no keys: documented in ADR-0017, only headlines are `Num`.
7. One malformed result file or a strange file stem broke `/benchmarks`; such files and headlines are skipped.
8. The seed (63 bits) is a string, so JavaScript does not round it.
9. The data version is read before opening the file and checked after; a changed version reopens the connection.
10. A top-drop segment that left the market (no factor effects) is reported as Entry/Exit, not as a factor with +0.
11. `quarantine?batch_id=<unknown>` is 422, like `summary`.
Left as stated by the reviewer: What-If with fewer than 12 months of data was not tested (the demo data has 36).

Not verified:
- The browser side: `make api-types` and the UI are Phase 6; clients must URL-encode explain keys.
- Real-data profile (`hotel_bookings`): Phase 7; the profile switch exists but only `car_rental` has a database.

Human decisions at the gate (2026-12-23): A-027 (half-open periods) and A-028 (`filters` as one JSON parameter) are the final contract for Phase 6. A-029: `/audit/pit` stays tariffs only; the agreed naive methods for later are `dim_cost_rules` joined to the current (`is_current`) rule and `dim_fleet` attributed to the current `class_id`/`branch_id`.

Deviations: none from the plan. The three open questions of the plan were closed as proposed (A-026, A-029, A-033).

Next: Phase 6 (frontend foundation and the Must pages) after the human's "go".

## Phase 4: What-If (branch `phase/4-whatif`)
Status: gate accepted by the human (2026-12-22), merged into `main`.

Done:
- Engine (pure):
  - `elasticity.py`: KB §4.3 fixed-effects log-log fit, one slope per class. Cluster-robust covariance by segment (statsmodels on NumPy arrays), residual sigma, residual correlations, and the price range net of the fixed effects for the extrapolation flag. Option `time_effects="group_period"` (class × month), used only for the sensitivity check.
  - `whatif.py`: demand with elasticity and a demand lever; cap `max(u_cap, U0)` applied the same way to baseline and scenario; cost split `(c · R + m · Rev + o)(1+k) + r · A · (1+k)` with `c` excluding maintenance; 1,000 draws (multivariate normal elasticities, mean-one log-normal noise on the capped expectation, common random numbers); seed from a SHA-256 of the levers; quantiles, intervals (50/90/95 %) and `P(Δ > 0)`.
- Metrics layer:
  - Profile `whatif:` section, Pydantic-validated: levers with kind, `by`, range and `affects`; `u_cap`; elasticity spec; cost fields optional for a revenue-only profile.
  - SQL generators `segment_series_query` and `monthly_rate_query` (PIT rate per day, averaged per month).
  - `metrics/whatif.py`: baseline = last 12 complete months, horizon = the same months next year; levers `{id: {value | "*": fraction}}`; monthly fan; tornado ±10 % with revenue and profit, ranked; extrapolation checks; notices; `ModelCache` per data version.
- `experiments/whatif_check.py` (also in `make experiments`): elasticity recovery, sensitivity with class × month effects, residual correlations, baseline vs gold, determinism, latency.
- ADR-0016; assumptions A-020..A-025.

Evidence (runs on this machine):
- `make check`: ruff, format, actionlint, mypy (58 files), import-linter (6 kept), pytest 363 passed, web checks green. Engine and metrics tests also pass with hypothesis seeds 1, 7 and 123 (139 each).
- Gate on the demo run `S-42-92bad0d5` (`experiments/results/whatif_S-42-92bad0d5.md`): the true elasticity is inside the 95 % CI for 4 of 5 classes.
  - COMP −1.292 [−1.551, −1.033] (true −1.10); ECON −1.508 [−1.846, −1.170] (−1.30); PREM −0.645 [−1.011, −0.278] (−0.70); VAN −0.791 [−1.147, −0.434] (−0.80).
  - SUV −0.061 [−0.401, +0.279] against a true −0.90: out, +4.84 SE. Cause: G4 (SUV demand ×1.20, ECON ×0.95 from month 17) follows G1 (SUV +8 %, month 14), and the month effects are shared by all classes (ADR-0016, A-025).
- Robustness, truth covered out of 5:
  - KB model: S-1 4, S-2 4, S-3 3 (SUV, PREM out), S-4 4, M-42 3 (SUV, ECON out).
  - Class × month effects: S-42 4, S-1 2, S-2 3, S-3 5, S-4 3, M-42 5.
  - The SUV estimate is from −0.061 to +0.168 on all six runs.
- Determinism: SUV +8 % run twice gives sha256 `b0c0124ea1e27f55…` both times; a 0.1 pp lever change changes the seed; two filter selections get different seeds (test).
- Baseline without levers equals gold on every run (S-42: revenue 492,841,962.50 = 492,841,962.50; profit 32,250,626.81 = 32,250,626.81).
- Latency, fit cached, 30 requests over 6 scenarios:
  - S-42 (45 segments): simulate median 36.8 ms, p95 41.9 ms; fit median 36.1 ms.
  - M-42 (125 segments): simulate median 88.0 ms, p95 96.9 ms; fit 118.4 ms.
  - KB target < 300 ms.
- Demo SUV +8 % on S-42: Δ revenue median 11,297,039 UAH, 95 % CI [7,363,391; 15,661,577]; Δ profit median 10,288,598, P(Δ profit > 0) 1.000. Optimistic because the SUV elasticity is biased to 0. SUV +18 % is flagged as extrapolation (SUV range −9.5 % to +10.7 %).
- Residual correlation (independence check for the noise): lag 1 within a segment −0.009 to +0.134; between segments −0.021 to −0.008.

Reviewer findings (6, one blocking) and how each was closed:
1. Blocking: the noise was applied before the cap, so a fleet-only scenario gained revenue in the Monte Carlo although its point estimate was 0. The noise now multiplies the capped expectation. Fleet-only gives revenue Δ = 0 in every draw, and the MC baseline mean equals the history; three new tests fail on the old engine and pass now.
2. The cap test could not fail: it now checks that a month above `u_cap` keeps its history level and cannot grow; the ADR's reason for rejecting a pure `u_cap` cap was corrected.
3. The seed ignored the filter selection: the selected segments are now part of the hash (test).
4. Lever keys removed by the filters were silent: notice `lever_outside_filter` (test).
5. ADR wording on the bias: SUV is near 0 or positive on every run, and ECON is biased away from 0 on five of six runs. Corrected.
6. Numbers without a source run (residual correlations, tariff probe, raw price span, profit match): now in the results files or removed from the docs.
Found by our own runs before the review: the raw `ln P` span (inflation drift included) flagged SUV +18 % as fine, so the range is now net of the fixed effects. A first class × month probe reported rank deficiency, but the cause was duplicated dummies in the probe; with a full-rank design it works (sensitivity table).

Deviations and findings:
- The gate (≥ 4 of 5) holds on the demo run S-42 and on S-1, S-2, S-4. It fails on S-3 and M-42 (3 of 5).
- Human decision (A-025):
  - The gate is judged on S-42. S-3 and M-42 are documented as a limitation: the G1 + G4 bias, and the smaller SEs on M.
  - One model (KB §4.3) for every tier.
  - KB model vs class × month effects is compared by holdout WAPE in Phase 8 (E4).
- Clustered SEs with 9 segments per class are too small. On synthetic panels the coverage is below 95 % (the test bounds it at 0.82).
- The What-If uses the KB's hard cap, not the generator's Erlang-B (ADR-0016, ADR-0011).

Not verified:
- E4 (WAPE backtest) not run (Phase 8). Scenario storage (SQLite) and the endpoint come in Phase 5.
- Robustness databases (`data/tmp/whatif/`) are local; the results files record their run ids.
- CI status on GitHub not checked (`gh` is not installed here); this branch is not pushed.

Next: Phase 5 (API), started by the human. E4 (Phase 8) must include the KB vs class × month WAPE comparison.

## Phase 3: Metrics + Engine (branch `phase/3-engine`)
Status: implemented, reviewed, gate green locally (2026-12-22). Awaiting the human's "go" for Phase 4.

Done:
- Engine (pure, float64): `lmdi.py` LMDI-I with `entry_exit` and `delta` (1e-10, rescaled so the residual is exact), generalised log mean for same-sign negatives, stable near `a = b` and for far-apart values; `baselines.py` Laspeyres, Paasche, sequential substitution, exact Shapley (subset formula), 24-order spread; `factors.py` factors as ratios of segment/total measures with a symbolic telescoping check, undefined ratios (zero segment denominator) taken from the other period; `composite.py` profit as signed sum of non-negative component LMDIs (no log of profit; `demand_mix` and `fleet_mix` separate); `audit.py` PIT vs naive.
- Metrics layer: `metrics/registry.yaml`, `profiles/car_rental.yaml`; Pydantic models (`extra=forbid`), `Catalog` cross-check and allow-list; SQL generator (quoted allow-listed identifiers, bound values, `render()` for Explain); whole months from `gold_kpi_agg`, other ranges from `gold_kpi_daily`; coverage check; decomposition service with `period_length_mismatch` notice; PIT tariff audit service.
- Every DuckDB connection goes through `common.db.connect` (test `tests/test_db_connections.py`).
- KB updated by the human (A = in-service vehicle-days; `gold_kpi_daily` official). ADR-0015; assumptions A-017..A-019 (A-014, A-016 closed).
- `make experiments` runs E3 and preliminary E1.

Evidence (runs on this machine):
- `make check`: ruff, format, actionlint, mypy (55 files), import-linter (6 kept), pytest 302 passed, web checks green. Engine and metrics tests also pass with hypothesis seeds 1, 7 and 123.
- E3 (`experiments/results/history/e3_methods_20261222T140647Z.json`, 10,000 seeded scenarios, 1,977 with zeros, 84 s): largest relative residual LMDI 1.51e-15 (both modes), Shapley 2.96e-13, sequential 6.48e-14, Laspeyres 1.19e+03, Paasche 7.88e+03; largest 24-order spread LMDI 2.49e-15, Shapley 5.91e-13, sequential 7.88e+03; median time per call LMDI 51 us, delta 72 us, Shapley 104 us, others 23 us; with zeros LMDI `entry_exit` leaves a median 77.9% of the change to entry/exit, the other methods 0%.
- E1 preliminary on `S-42-92bad0d5` (`experiments/results/e1_events_S-42-92bad0d5.md`): KB error `|found - planted| / |dV|` G1 1.20%, G2 38.47%, G3 11.23%, G4 1.73%, G6 14.81%, G7 28.77%; relative to the planted effect 2.99%, 7.74%, 13.83%, 21.81%, 7.57%, 1.78%; sign right for all six. Target 1-2% met for G1 and G4 by the KB ratio (A-018). DQ recall and precision 1.0000 (7,278/7,278).
- Tier-T gold: residual within 1e-9 of scale and under 0.005 UAH for revenue, variable costs, fixed costs and profit in both modes; whole months give the same sums from the monthly and the daily table.
- Decomposition latency on tier S (median of 30, 45 segments): revenue month 3.5 ms, profit month 5.4 ms, profit quarter 5.5 ms, profit daily range 6.5 ms (KB §5 target < 500 ms).

Reviewer findings (3, none blocking) and how each was closed:
1. Delta mode attributed part of an entering segment's revenue to price (P_i = 0 became delta): undefined ratios take the other period's value; test reproduces the reviewer's case (old code: 42,651 to price, new: 0).
2. ADR-0015 quoted an unreproducible trial figure: replaced by the reason.
3. E3 residual hid how much LMDI leaves to entry/exit: share now reported.
Found by our own tests before the review: log mean lost digits for far-apart values (5.8e8 vs 1), and overflowed on subnormal inputs; delta-mode residual up to 4e-8 of scale before rescaling.

Deviations and findings:
- Laspeyres and Paasche are order-free single-factor substitutions with a residual; the path-dependent method is sequential substitution (A-017, wording in KB §4.2 for the human).
- E1 normalisation by |dV| is large when factors offset the event (A-018, question for the human). Part of the G2 gap is realised maintenance vs expected maintenance (A-016).
- PIT audit covers tariffs; fleet and cost-rule audits come with the endpoint (A-019).

Not verified:
- E1 on tier M (final E1 is Phase 8); E2 numbers not produced yet (audit code exists).
- CI has still never run (no remote).

Next: wait for the human's "go" for Phase 4.

## Phase 2: ETL + DQ (branch `phase/2-etl`)
Status: implemented, reviewed, gate green locally (2026-12-22). Awaiting the human's "go" for Phase 3.

Done:
- Contracts: `kpitree.contracts.pipeline` declares bronze (raw columns + `_batch_id`, `_ingested_at`, `_source_file`, `_row_hash`), silver, gold and DQ tables, derived from the generator contracts; DQ catalog R01-R09 with severities and the order error rules apply in. `TableSpec.volatile` keeps wall-clock columns out of content hashes. The data dictionary covers the pipeline tables. Generator schema hash unchanged; the content hasher moved to `kpitree.common.hashing` (golden T hashes unchanged).
- Pandera (polars) schemas derived from the Arrow contracts (`kpitree.quality.contracts`) validate every raw batch and silver bookings; a violation fails the batch (A-006 closed).
- Bronze (`etl/bronze.py`): one batch per run, watermarks `extract_seq` / `snapshot_date` / `event_id`, `_row_hash` for keyless tables, cutoff date for replay; ledger committed after a successful publish, uncommitted batch files removed and re-appended.
- SCD2 (`etl/sql/scd2.sql`): tariffs and cost rules from daily snapshots, fleet from events, invariant checks.
- DQ gate (`quality/sql/rules.sql`, `quality/gate.py`): R07, R01, R02, R05, R04, R06, R03 in order on the rows left by earlier rules, against derived SCD2 (never ground truth); quarantine with raw JSON payload, row batch and detecting batch; R08 warning band (A-012); R09 alerts on gold; per-batch Health Score.
- Silver bookings, `vehicle_days` (local-day proration, exact cents by largest remainder, DST days of 23/25 h), gold `dim_date/class/branch`, `fact_bookings` with PIT tariff, `gold_kpi_daily`, `gold_kpi_agg` (complete months), `dq_alerts`, `etl_meta`. L path (views, no `vehicle_days`) per ADR-0009.
- `analytic.next.duckdb` built, checked (integrity queries, views dropped, read-only row-count validation), published with retry (ADR-0014). Batch history in `app_state.sqlite`.
- `kpitree-etl run|verify`, `make etl TIER= SEED= STEP=quarter` (full rebuild, quarterly replay, verify), CI step for tier T through the CLI.
- Tests: 216 Python tests in `make check` (41 ETL tests: rule pass/fail pairs R01-R09, R04 valid_to boundary, R06 rental past removal and wrong segment, SCD2 and proration properties with hypothesis, month-end and DST splits, negative price, tier-T pipeline: ground truth, rebuild equality, noop re-run, 3-batch replay equals one batch, both gold paths equal, cutoff and as-of, publish retry and give-up, failed publish then recovery, contract violation commits nothing).
- ADR-0013 (incremental bronze, global DQ rebuild), ADR-0014 (publish on Windows); assumptions A-011..A-016.

Evidence (runs on this machine):
- Tier T `T-1-c60531c1`, `make etl TIER=T SEED=1 STEP=month` (7 batches): E1-E6 pass; DQ recall 1.0000 (77/77), precision 1.0000 (77/77); silver = `bookings_clean` (2,539 rows, hash `abc542807eef`, equals the golden hash); SCD2 45/30/66 versions equal truth; R08 11/11; revenue 14,048,417.53 both ways.
- Tier S `S-42-92bad0d5`, single batch: 3.0 s, peak working set 0.87 GiB. DQ recall and precision 1.0000 (7,278/7,278; R01 1,455, R02 728, R03 1,819, R04 728, R05 728, R06 728, R07 1,092); silver = clean (242,571 rows); SCD2 431/180/1,229 versions equal truth; R08 1,255/1,255; prorated revenue 1,404,801,157.92 = completed revenue (difference 0.00); `vehicle_days` 1,166,868 rows; gold 1,620 cells, revenue +0.40% and utilisation 0.6504 vs 0.6500 against `expected_gold`; 320 R09 alerts, 178 of them on the 230 expected negative-margin cells. Health Score 0.9709 (3% defects are injected, so it is below the 98% SLA line by design).
- Idempotency on S: two `--mode full` runs and one `--mode incremental` (noop, 0 new rows) give the same overall content hash `cc6e01ce63bbe38a`; batch log `superseded`, `succeeded`, `noop`.
- Replay on S (`make etl TIER=S SEED=42`, 13 batches): 30 s; all checks pass; `gold_kpi_agg` hash `7df455902b66b80f` equals the single-batch run.
- ADR-0009 equivalence: gold and DQ tables (10) identical with and without materialized `vehicle_days` on S and on M.
- Tier M `M-42-f1f021f5`: 120.6 s, peak working set 4.51 GiB (above the 4 GB DuckDB limit, which covers only DuckDB's buffers); 5,979,712 silver bookings, 29,329,299 vehicle-days; all checks pass, DQ recall and precision 1.0000 (179,391/179,391).
- `make check`: ruff, format, actionlint, mypy (46 files), import-linter (6 kept), pytest 216 passed, web checks green.

Reviewer findings (8, none blocking) and how each was closed:
1. As-of claimed the cutoff's eve although its bookings arrive in the next extract: as-of is now also bounded by the last extract date minus one day; test compares January after a cutoff with a full run.
2. Ledger written before publish, so a failed run left a batch without a history row: the batch is committed after publish; test fails a publish under a held reader and redoes the batch.
3. R06 checked only the pickup: completed rentals must stay in one fleet version in the booked segment, so such rows are quarantined instead of failing the run; tests added.
4. Negative price broke the cent split (truncating `//`, `%`): split the absolute value and restore the sign; test added.
5. R03 pairwise chains: recorded in A-015, no code change (generator cannot produce it).
6. Silver swap and ledger append not crash-safe: silver is swapped via `.old`, the ledger is rewritten atomically, detection history falls back to `.old`.
7. KB §4.1 says A = fleet x calendar days, gold uses in-service days: A-016, question for the human.
8. Missing `valid_to` boundary test for R04: added.
One defect found by our own tests before the review: parallel float sums made gold hashes differ between rebuilds; float measures are now summed as `DECIMAL(38, 12)`.

Deviations and findings:
- `gold_kpi_daily` added next to `gold_kpi_agg` (A-014).
- The machine time zone (Europe/Kiev) leaks into Arrow timestamp types unless the connection sets `TimeZone = 'UTC'`; every connection does (ADR-0014). The API must use `kpitree.common.db.connect`.
- DuckDB 2.0 refuses new statements while a result is unfetched, and views cannot take bound parameters: helpers `fetch_one`/`scalar`, relation API for Parquet views, `register` for in-process tables.
- Phase 1 entry below lists 7,277 defects at tier S; the ground truth and `defects.parquet` have 7,278.

Not verified:
- Tier L not run (E5, Phase 8). M peak memory 4.51 GiB suggests L needs the view path and a smaller `memory_limit`.
- CI has still never run (no remote).
- `batches` history is per machine (`app_state.sqlite`); no UI reads it yet.

Next: wait for the human's "go" for Phase 3 (Metrics + Engine).

## Phase 1: Contracts and Generator (branch `phase/1-generator`)
Status: implemented, reviewed, gate green locally (2026-12-22). Awaiting the human's "go" for Phase 2.

Done:
- `kpitree.contracts`: one Arrow `TableSpec` per table (7 raw, 6 ground-truth), `schema_hash`, `SCHEMA_VERSION`; `docs/data_dictionary.md` is generated from it (`kpitree-gen describe`, in-sync test).
- `kpitree.generator`: config (strict Pydantic, tier files T/S/M/L over `base.yaml`, calibration provenance), named RNG streams, Kyiv clock, world (fleet events, SCD2 tariffs/costs), fluid model (Erlang-B blocking, bisection for the demand scale, per-class margin solve, G6 depth search), day-by-day vectorised simulation, defect injection R01-R07 (appended rows), streaming Parquet writer with row-group-independent content hash, manifests, `verify` (V1-V11), `calibrate`, CLI `kpitree-gen` (`generate [--verify]`, `verify`, `describe`, `fluid`, `calibrate`). `make data TIER=.. SEED=..` generates and verifies.
- Tests: 123 passed (contracts, config, clock/RNG, tier-T pipeline incl. verify, determinism, golden hashes, ordered rule checker, Erlang-B vs exact recurrence with hypothesis, calibration, contracts do no I/O).
- Assumptions A-002..A-010 in `docs/assumptions.md`; ADR-0011 and ADR-0012.

Reviewer findings (12, none blocking) and how each was closed:
1. `verify` used the default tier config: the run now stores `config.json`; `verify` rebuilds thresholds from it and refuses a run whose hash differs from the run id.
2. `ground_truth.json` was not hashed and held wall-clock time: it is deterministic now, and it and `config.json` are covered by the manifest (ADR-0012). Same seed, same hashes: tested on T, checked on S.
3. V9 read the truth tables for G1 and G7: it now checks `expected_gold` for G1-G4, G6, G7 (G2 and G6 also check utilisation against control segments; G1 compares gold with the tariff step).
4. Missing tests: golden T hashes, ordered reference checker for all seven rules (each defect row fires exactly its own rule first, clean rows fire none), hypothesis over seeds for the structural checks, decimal and rounding tests, calibration tests with synthetic inputs.
5. Defect copies: price halving removed, rows with price overrides are never copied, forcing of `cancelled` documented (A-009).
6. `KyivClock` covered too short a range: it now spans the tariff pre-history and rentals that end after the window.
7. Zero-length fleet versions (same-instant events): one fleet event per vehicle and day; V4 rejects empty versions.
8. Row groups: files carry row groups of the configured size; the manifest has per-file row counts, V10 checks them.
9. Event dates: G3 and G6 use `to_exclusive`; G2 starts on the real first day of its month.
10. A-004 extended to V5 and V6.
11. Calibration: seasonality per observed day and smoothed; DuckDB errors become `ConfigError`; Cornell/Getaround gaps documented (A-010).
12. ADR-0011 (Erlang-B), ADR-0012 (content hash), A-008, A-009, A-010.
One change made for a measured reason: the Erlang offered load uses whole-day holding time (a vehicle starts again on its return day).

Evidence (runs on this machine, seed in the run id):
- Tier T, seeds 1-8: V1-V11 pass for every seed; completed 2075-2114 vs target 2000 (+3.8% to +5.7%, tolerance 10%), utilisation 0.665-0.694 (target 0.65, tolerance 0.05).
- Tier S, seed 42 (`S-42-92bad0d5`): completed 206,549 vs 200,000 (+3.3%, tolerance 5%), utilisation 0.650 (tolerance 0.03), 242,571 clean rows, 7,277 defects (3.00%), V1-V11 pass. Two runs give identical content hashes (raw `cc40e226...`, truth `bf0eb79e...`); another seed differs (test on T, hashes on S).
- Tier M, seed 42 (`M-42-f1f021f5`): 10.6 s, 0.51 GiB peak working set, 5,113,728 completed (+2.3%), utilisation 0.643, 5,979,712 clean rows, V1-V11 pass. Tier L not run (not required).
- V9 at S: G1 tariff x1.104 (gold x1.095), G2 fleet 137 to 256, G3 relative utilisation x0.77, G4 SUV share 0.223 to 0.251, G6 5 negative-margin segment-months with relative utilisation x1.28, G7 variable-cost share 0.088 to 0.128.
- `make check`: ruff, format, actionlint, mypy (29 files), import-linter (6 kept), pytest (123), web checks: green.

Deviations and findings:
- Pandera schemas deferred to Phase 2 (A-006); Arrow schemas plus V1 cover Phase 1.
- Erlang-B instead of the prompt's `U_cap` (ADR-0011). Tier T keeps a 4-6% upward bias (A-008) and uses 57 vehicles.
- DuckDB views over the partitioned bookings need `hive_partitioning=false`.

Not verified:
- All calibrated parameters are `assumed`; `calibrate` ran only on synthetic stand-in files (none are available here).
- Tier L was not generated. The reviewer did not re-review the fixes; they are covered by tests and by the runs above.
- CI has still never run.

Next: wait for the human's "go" for Phase 2 (ETL).

## Phase 0: Bootstrap (branch `phase/0-bootstrap`)
Status: gate passed locally (2026-12-22). CI itself has not run yet (no remote), see "Not verified".

Done:
- Read CLAUDE.md, KB, master prompt, generator prompt.
- Toolchain: uv 0.14.0, pnpm 12.30.1, GNU Make 4.4.1, Python 3.12.10, Node v26.15.1. `docker` is still missing (needed before Phase 9). Git identity configured.
- `git init -b main`; `.gitignore`, `.gitattributes`, `.editorconfig`, `.env.example`, `docs/assumptions.md`.
- ADR-0001..0008 from the master prompt, plus ADR-0009 (no `vehicle_days` at tier L).
- `pyproject.toml` (ruff, mypy strict, pytest, two import-linter contracts), `uv.lock`, `src/kpitree/` skeleton with all eight subpackages, `common/{errors,logging,settings}.py`, `tests/test_common.py`.
- `Makefile`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`, `Dockerfile` and `docker-compose.yml` skeletons.
- `web/` scaffold: Vite 8, React 19, TypeScript 5.9 strict (`noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`), Tailwind 4, shadcn/ui config (`components.json`, `cn`, `Button`), TanStack Query, ESLint (typescript-eslint strictTypeChecked) + Prettier, Vitest + Testing Library, Playwright with one smoke test.

Fixed while bringing the gate up:
- Ruff linted `.claude/hooks/*.py`: rewrote `try/except/pass` as `contextlib.suppress`, flattened a nested `if`, wrapped long lines, allowed `T20` for the hooks (they report to the harness via stderr).
- `import-linter` refused the `forbidden` contract without `include_external_packages = true`.
- TypeScript 7.1.2 (latest) violates the peer range of `typescript-eslint` (`<6.1`) and `openapi-typescript` (`^5`): pinned `typescript@5.9.3`. Revisit when both support TS 6+.
- CI web job pinned pnpm 9 / Node 22 against a pnpm 12 lockfile: now reads `packageManager` from `web/package.json` (`pnpm@12.30.1`) and uses Node 24.

Reviewer findings (10) and how each was closed:
- CI: `hashFiles` in a job-level `if` is invalid. `actionlint` rejected the old workflow (exit 1) and accepts the fixed one. The condition is removed. `actionlint` is a dev dependency (`uv run actionlint`), part of `make lint` and CI. CI also runs `format:check`.
- `contracts` could not hold Arrow/Pandera schemas under the old forbidden list. ADR-0010 lets it import `pyarrow` and `pandera`; `engine` stays fully pure. Probes: pyarrow/pandera pass in `contracts` and fail in `engine`; duckdb/polars fail in `contracts`.
- ADR-0003 direction rules are now enforced: `api` imports no `etl`/`quality`/`generator`; `metrics`/`engine` import no producers; producers import no `engine`/`metrics`/`api`. Each rule was probed with a violating import (6 contracts, 6 kept; probes removed).
- Stop hook moved to `.claude/hooks/stop_check.py`: honours `stop_hook_active` (blocks once, never loops) and prints the tail of the failure. Tested.
- `Dockerfile`: no unlocked fallback (`--frozen` only), uv pinned to 0.14.0 via pip, non-root user. Compose notes that `kpitree.api.main` arrives in Phase 5.
- Guard hook: case-insensitive on all paths. Also covers `MultiEdit`, `NotebookEdit` (`notebook_path`) and Bash commands that write to the knowledge base, `web/src/api/generated` or `.env`. The Bash check looks at redirects and at write commands (rm, mv, cp, tee, sed -i, ...) per simple command and ignores heredoc bodies; the first version matched mere mentions and blocked a commit message, which is why it was narrowed. It does not follow `cd`, and `data/` is excluded there (generator and ETL write it), so it is a safety net, not a sandbox. 54 tests in `tests/test_hooks.py`.
- `.gitignore`: `/data/` and `/app_state/` anchored to the repo root.
- Prettier: files fixed, `format:check` added to `web-check` and CI.
- `make setup` runs `pre-commit install` when `.git` exists.

Gate results (this machine, from a run):
- `make setup && make check` after the fixes: ruff, ruff format, actionlint, mypy (12 files), import-linter (6 kept, 0 broken), pytest (57 passed), `tsc --noEmit`, ESLint, Prettier check, Vitest (3 passed in 2 files): all green. `uv lock --check` and `pnpm install --frozen-lockfile` are clean.
- `pnpm build` succeeds; Playwright smoke (`pnpm --dir web test:e2e`, Chromium) passes.
- `actionlint` passes on `ci.yml` (jobs `python`, `web`).

Not verified:
- The GitHub Actions workflow has never run (no remote yet); `pnpm/action-setup@v4` with pnpm 12 is untested.
- The reviewer has not re-reviewed the fixes; they were verified by tests, probes and `actionlint` instead.
- Docker files are skeletons, untested (no docker here).
- The hook matchers in `.claude/settings.json` changed this session. The new guard already applied after the change; the Stop hook is covered by tests only.
- ADR-0010 relies on a test that `kpitree.contracts` does no file I/O once schemas exist; add it in Phase 1.
- CI does not run Playwright yet; add it with the first real pages (Phase 6).

Next:
- Merge `phase/0-bootstrap` to `main`.
- Phase 1 (Contracts + Generator): enter plan mode, present plan, wait for approval.

Blockers: none for Phase 1. `docker` before Phase 9.

Assumptions: A-001 (see `docs/assumptions.md`).
