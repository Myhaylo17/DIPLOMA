# Known limitations

Findings of the Phase 7 system audit (`docs/audits/phase7_full_system_audit.md`) that stay as they are. Accepted by the human on 2026-12-23. None of them changes a published number, a formula or a stored experiment on the demo data (`S-42-92bad0d5`).

The findings of the second audit (`docs/audits/full_system_audit_post_expansion.md`, 2026-12-24) that stay are in the section "Post-expansion audit" below.

Of 23 `MEDIUM` findings 14 are fixed (M11 on 2026-12-24, ADR-0017; M9 and M20 on 2026-12-26) and 9 are listed here. Of 28 `LOW` findings 2 are fixed (a negative `price_total` goes to quarantine; the screenshots are current) and 26 are listed here, one of them in part: scenarios can be deleted since 2026-12-26.

## MEDIUM

| ID | Limitation | When it shows |
|---|---|---|
| M4 | Days without rows are missing from a sparkline, so "vs the day before" can mean an earlier day | Never on the demo data (45 segments × 1,096 days, no gap); on the hotel profile with a narrow filter |
| M8 | With only `KPITREE_PROFILE=hotel_bookings` set, `/health` labels the car data "Real data" and the main endpoints answer 500 | Only when the default profile is changed without its database |
| M10 | Two ETL runs at the same time share one temporary file; one of them fails | Only when `make etl` is started twice |
| M12 | After a switch of the profile, `meta` and `health` are requested more often than needed | No visible effect |
| M13 | An unreadable 200 answer in the Explain drawer shows the developer screen of the router | Only with a broken proxy or server |
| M19 | One absurd number of nights stops the load of a flat file. An empty file and one that is not UTF-8 stop it with a clear message since 2026-12-26 | Other CSV files; the load fails, nothing is published |
| M21 | The incomplete first month can be reached through a daily range without a notice | Hotel profile, July 2015 |
| M22 | With less than 12 months of data, What-If treats the missing months as zero without a notice | Tier T only; tiers S and M have 36 months |
| M23 | A filter on a dimension that is not text fails | No profile has one |

## LOW

**Metrics (3)**
- A NULL and the text `"None"` in a dimension would merge into one segment.
- The headline text of the API ignores A-037 ("rose by 35940.0 %"); the page shows its own text.
- Some latency and carry-over figures in the Phase 7 summary and in A-043 have no stored run.

**API (6)**
- One corrupt scenario row hides the whole list; errors of the state file are a generic 500.
- 500 is missing in OpenAPI.
- Publishing gives up under constant load without a pause; the old file stays valid.
- There is no check of the `Host` header (nothing is deployed yet; the proxy has to do it).
- `GET /whatif/scenarios` is not gated by capability, and names saved before 2026-12-26 may hold control characters.
- "Run the ETL" is the wrong advice for an unpublished hotel profile, which needs `make e6`.

**ETL (3)**
- A failed full rebuild loses the batch history.
- Fractional nights and odd lead times are not checked.
- Raw files are not compared with the hashes of their manifest.

**State of the frontend (6)**
- Closed on 2026-12-27 (ADR-0025): a scenario could be saved while the old answer was still on screen.
- Duplicate ids in `compare` are not removed.
- An incomplete period in a link is ignored without a message.
- The currency of a workbook is wrong if the profile changes during the export.
- `Retry-After` is not used.
- There is no warning when compared scenarios come from different data versions.

**Display (6)**
- Axis ticks repeat on narrow ranges.
- Compact counts lose decimals ("12K, +88").
- The lineage workbook does not name its profile and version.
- The test for domain words misses general rental wording such as "rate" and "booking date".
- `P(Δ > 0)` is exported as 100 % where the screen says "> 99.9%".
- Long scenario names push columns out of view.
- At a width of 375 px the value labels of the tornado overlap the names of the levers. The table under the chart has the same figures.

**Live data (2)**
- The published demo was built as one batch, while `make etl TIER=S` makes 13: the KPI tables are the same, the content hash, the seed of What-If and the list of batches are not.
- About 550 MB of local leftovers lie in `data/tmp/whatif` and `.claude-tmp`. The databases in `data/tmp/whatif` are the inputs of the stored What-If results.

## Post-expansion audit (2026-12-24)

IDs are those of `docs/audits/full_system_audit_post_expansion.md`. None changes a published number. Approved by the human for this list on 2026-12-24, except the last group.

**Model (2, `MEDIUM` in the audit; the page now says both)**
- A1-03: below the utilization cap a smaller fleet loses no demand, so cutting it looks like pure profit (ADR-0016). Fleet -30 % on `S-42` (Synthetic, calibrated) gives +82.86M UAH on a profit of 32.25M UAH. Read it as an upper limit.
- A1-05: the intervals are too narrow. In the backtest of 2025 on `S-42` the 90 % interval holds 3 of 12 months for revenue and 4 of 12 for profit; about 11 are expected. It covers the elasticity and monthly noise, not a change of the market. E4 repeats it on six data sets: 32 of 72 months for revenue and 22 of 72 for profit, 64.8 expected (`experiments/results/e4_summary.md`). The cause was not studied further.

**Math (1)**
- A1-08, closed on 2026-12-26: the tornado still ranks a price lever by its point estimate when the reaction of that group is not measured (SUV on `S-42`), but the API marks the bar (`unmeasured`, `notice`) and the page mutes it. A scenario saved before that has no marks, which does not mean that everything was measured.

**API (8)**
- A2-01: 405 answers have no `Allow` header.
- A2-02: a valid DuckDB file without the gold tables gives 500 on most endpoints while `/health` says `ok`.
- A2-05: explain keys are accepted in several spellings. No key issued by the API gives a wrong number.
- A2-06: a corrupt scenario file stays locked on Windows until the API restarts.
- A2-08: three kinds of errors raised by the server itself (uvicorn) are outside the error model of ADR-0017.
- A2-10: mixed error codes for unknown ids, a double `Vary` header, loose types (`"0.1"`, `"yes"`), scenario names equal except for their Unicode form.
- A7-14: access log lines carry no `trace_id`.

**ETL (5)**
- A3-01: rows below the watermark are dropped silently if a source breaks its order.
- A3-02: reversed or overlapping maintenance windows are not checked (none in `S-42`).
- A3-03: blank lines before a CSV header turn the header into a data row.
- A3-04: a NULL payload in quarantine gives 500 on `/quality/quarantine` (only for a file that breaks its contract).
- A3-07: a stray `.next.duckdb` of an archive is never removed.

**Frontend and accessibility (8)**
- A4-03, closed on 2026-12-27 (ADR-0025): a double Enter sent two save requests. Now one is sent, and the button waits for the answer of the levers on screen.
- A4-04: unknown scenario ids in a link silently show the newest scenario.
- A5-05: the hint of an option ("BR01") is not part of its accessible name.
- A5-06: axe reports `aria-hidden-focus` while a list is open; the focus is in fact contained.
- A5-07, closed on 2026-12-27: the filter bar is a region named "Filters".
- A5-08: the four sparklines of Overview have no values for a screen reader.
- A5-09, closed on 2026-12-27: the smallest text in the lineage graph is 12.3 px at a width of 1440 px (it was 8.6). At 1280 px it is 10.5 and at 375 px 10.2; there a part of the graph is reached by moving it.
- A5-10: in print the table under Blast Radius is empty and the profile definition is cut.

**Performance (2)**
- A6-02, closed on 2026-12-26 (ADR-0024): each model is fitted once per data version. The first request after a start or a publication still pays for it.
- A6-04: the API finishes the computation of an aborted request.

**Suggested for this branch, not done (4).** The audit listed them as "if time allows".
- A2-03, closed on 2026-12-27 (ADR-0025): the page writes the title in words. The API still answers with the raw one.
- A4-01, closed on 2026-12-27: Revenue/Profit on What-If and Backtest and the zoom of the treemap are in the URL.
- A4-05: a broken `levers` value in a link is dropped without a message.
- A8-03: a contract violation in the ETL raises `TypeError` instead of `ContractError`; the load stops either way.

Left for Phase 9: A7-03 with A8-05 (the Docker image does not start), A7-11 (CI pins), A8-07 (README). Backlog without a deadline: A2-09, A3-08, A6-01, A6-03, A7-04 to A7-09, A7-12, A7-15, A8-06, A8-08 to A8-10.

## Behaviours to know (fourth sprint)

**`make data` ignores `KPITREE_DATA_DIR`.** The generator is a separate command (`kpitree-gen generate`). Its `--out` option, the data root, defaults to the relative path `data`, and `make data` does not pass it. So the run always goes to `data/raw/<run_id>` and `data/ground_truth/<run_id>` under the directory where `make` runs, which is the repository. `KPITREE_DATA_DIR` is read only by the ETL and the API (`Settings.data_dir`). If it points elsewhere, `make etl` looks for the raw data there and does not find the run that `make data` wrote. With `--force`, as `make data` uses it, an existing run with the same id is deleted and written again. What to do: leave `KPITREE_DATA_DIR` unset, or call the generator yourself with the same root, for example `uv run kpitree-gen generate --tier S --seed 42 --out <root> --force --verify`.

**A scenario saved before 2026-12-24 is current only while its exact file is live.** Such a scenario (the demo's `test`) carries the version of the file (time and size), not of its content (ADR-0017, amendment). It is current while that very file is live. The next publication makes it "older", even when the data are equal, because its content hash was never stored and the API cannot prove that the data are the same. This happens once, and the scenario stays "older" from then on. Nothing is migrated. "Run again on current data" on Scenario Comparison saves a fresh copy under a new name (the old name plus ` (run N)`) with the content version. The old scenario stays until you delete it (A-030). Scenarios saved after 2026-12-24 keep their status through a publication of the same data.

**Release Diff sees only what was archived.** History starts with the first publication of different data after 2026-12-24; until then the page shows one release, as on the demo. An archive holds the monthly table only, so days, bookings and tariffs are not compared. The 12 newest archives per database are kept. An archive that lacks a column the profile reads today is reported as incompatible. Publishing another tier or seed over the same file makes the old one a release of a different run, and the page says so in a notice.

**A publication needs a short pause between requests.** On Windows the live file cannot be replaced while a request has it open. `publish` retries for 10 seconds (40 times 0.25 s). Two clients that ask without any pause for all of that time make the ETL fail with `PublishError`; the live data stay as they were, and the next run succeeds. This is older than Release Diff, but a Release Diff request holds the file longer than most. With a pause of 100 ms between requests the publication went through.

**The value of rejected rows is not lost revenue.** It is what the source wrote on them. Rows in another currency and rows without a usable amount are counted, not summed.

## Behaviours to know (visual analytics suite, ADR-0022)

**The blast amount is phantom, and an upper bound for the rows it values.** A quarantined row is stored under the first rule it failed; later rules are not run again. On the synthetic data the planted rows of R02 and R04 to R07 are cancelled bookings, so those rules show rows and a phantom amount of 0.

**"No loss" in the operating zone is a point estimate and checks price changes only.** Close to the break-even line a loss is almost as likely as a gain. Capacity, demand and cost levers have no observed range, so no cell is ever marked as outside the data because of them. The page says so next to the count. A lever that changes the price of a group with an unmeasured reaction (SUV on `S-42`) leaves no counted cell.

**Capacity and Utilization have no place (A-053).** Both are one value for the whole selection, so the application does not say in which branch or class they changed. Filter by a value to see it there. Since 2026-12-26 the concentration view shows next to it how the measures behind these factors changed per value (`shared_factor_breakdown`). That is the change of a measure, not a split of the effect, and between months of different length it includes the difference in days.

**Localized and systemic are conventions (A-050).** The limits were not derived from the data. The rounding tolerance was measured on tiers S and T only.

**The scenario backtest tests the method.** The data are synthetic, the model has no trend and holds the cost rates of the base period. On `S-42` the profit forecast for 2025 is 43 % too high; nothing was tuned. Two errors of opposite sign hide each other there: the frozen cost rates (-32.80M UAH) and a volume that is forecast too low (+21.69M UAH). With the cost rates of 2025 taken as known the forecast is 58 % too low instead, and the WAPE stays the same (71.1 % against 71.9 %, `experiments/results/e4_backtest_S-42-92bad0d5.md`). So the frozen rates alone do not explain the poor profit forecast.

## Behaviours to know (Phase 8, experiments)

**E1 misses the target of 1 to 2 % for most events, also on tier M.** By the ratio of the KB 2 of 6 events are inside on `S-42` and 1 of 6 on `M-42`; the sign is right for all of them. The ratio divides by the change of the whole metric, which is small when other factors offset the event (G2 on tier M: 4.9 % of the effect, 152 % of the change). Relative to the planted effect the error falls on tier M for five events and rises for G4 (21.8 % to 26.8 %). With 25 times the bookings noise alone would fall about five times; the errors fall 1.2 to 2.9 times, so part of the gap is systematic. For G2 a part is known (A-018, realised against expected maintenance); the rest was not studied. One run per tier.

**The profit forecast of What-If misses the KB target.** WAPE 65 to 94 % on six data sets against a target of 15 %; revenue is inside it (2.8 to 4.9 %, worst class 9.9 %). The revenue target is easy, though: repeating last year without any model gives 3.8 to 5.3 %, so the model gains 0.5 to 1.5 points. For profit the same comparison gives 90 to 121 %. Use the profit figures of What-If to compare scenarios on the same base, not as a forecast of profit.

**Tier L works, but not every page is fast there.** On `L-42` (61.6M raw bookings, Synthetic, calibrated; `experiments/results/e5_scale_L-42-a4634ac0.md`) three endpoints miss their target of 500 ms at p95: the factor bridge (742 ms), the scenario backtest (1,100 ms) and the blast radius (530 ms). The PIT audit takes 1,523 ms and has no target. Tiers S and M meet all targets. L was measured with one ETL run.

**4 GB is the limit of DuckDB, not of the process.** The ETL used up to 4.6 GiB of RAM on tier L and had up to 31.4 GiB of temporary files on disk at one time. The API grew to 849 MiB at its peak on L; over ten rounds of requests the memory did not keep growing.

**E5 has no run on the large real file.** KB §4.4 names Evo (4.9 GB) for it; its licence was never confirmed, so it was not downloaded.

**The computer of the measurements may have a memory fault.** On 2026-12-25 one query on unchanged files of tier L gave different answers in repeated runs; one value differed from the file in exactly one bit. With the wrong hash of 2026-12-24 and the native crashes (0xC0000005) this points to the RAM, which runs at 6000 MT/s with a rated base speed of 4800. No memory test was made. The stored results are protected by checks: every tier passed all checks against the ground truth, repeated ETL runs of S and M gave one content hash, and a second run of E1 to E4 gave the same numbers. The times could change if the memory has to be set to a lower speed. On 2026-12-27 a browser test failed once on `requibe_to_indexed_object`: the file of axe-core on disk has `require`, one bit away, and the repeated run passed.

## Found while fixing
- The KPI tree marks the branch of the factor under the pointer. Since 2026-12-27 the other nodes lose their shadow and take the colour of the canvas; their text keeps its contrast.

## Behaviours to know (goal seek, source headers and saved scenarios, 2026-12-26)

**Goal seek answers for revenue only, and its answer is a point estimate.** The value it finds gives the wanted change at the estimated elasticity, without an interval. E4 found 32 of 72 months of revenue inside the 90 % interval where 64.8 are expected, so the simulator's interval after "Apply to sliders" is too narrow as well (A1-05). Profit is refused, because its forecast misses by 65 to 94 % (WAPE, E4). A price whose reaction is not measured is refused, also with the elasticity switched off. The capacity lever inherits A1-03: demand does not react to capacity.

**The first request after a publication is slower.** Fitted models and the totals of the rejected rows are kept in memory per data version (ADR-0024). A start of the API or a new release empties them.

**A deleted scenario is gone.** There is no undo and no archive. The page asks before it deletes.

**Text in a flat file is read as it is.** Since 2026-12-26 the loader states every option of the CSV reader and lets DuckDB detect nothing (ADR-0019, amendment). Before, a row that starts with `#` could be taken for a comment and left out. A file with a quote that nothing closes is refused, because the loader compares its row count with a second reader. The test fixture gives the same `content_hash` as before; E6 was repeated with the new reader on the real hotel file on 2026-12-30, with the same results.

## Behaviours to know (Precision Studio, 2026-12-27)

**The seen range of a price slider appears after the lever has moved.** `/whatif/simulate` returns the observed range for moved price levers only, so a slider at 0 shows the tick of the baseline and no range.

**A copied Explain title depends on the page.** The name of a group, month or lever comes from the answer the number was clicked in. If the page no longer has that answer, the title says "group 1" in place of the name.

## Behaviours to know (data ingest, 2026-12-28)

**Uploads are for one machine.** Each belongs to the account that sent it, but whoever runs the server can read its files. On a host without a persistent disk they are gone after a restart, and so are the accounts. Only one instance may use a data directory.

**1 GB is the limit of DuckDB, not of the process.** The child process that loads a file needed up to 1249 MiB, and with the API up to 1505 MiB (15 million rows, Windows, ADR-0027). On the Linux machines of the CI it was up to 1368 and 1757 MiB, with 5 million rows. A smaller host needs a lower `DUCKDB_MEMORY_LIMIT` and lower limits for a file; these combinations were not measured.

**A month that a file does not cover is in no total.** A month counts only from its first to its last day, and quarantined rows count as covered. Every page of the data set names the months that are left out, with their dates and rows; a row with a zero value on the missing day completes the month (ADR-0030). A workspace built before 2026-12-30 may still lack a month that only a quarantined row covers; uploading the file again brings it back.

**One file at a time.** While a file is being loaded, the check of another upload waits; a job may take up to 600 seconds. With 5 unused uploads the next one is refused, unless the oldest has lain for more than two minutes; it is removed then, and whoever still wanted it has to upload the file again.

**A large upload starts again when the connection breaks.** There is no upload in parts, and the wizard shows that a file is on its way but not how much of it has arrived.

**The rows of an upload are not kept.** A workspace holds the results and the quarantined rows. Another mapping needs the file again.

**Text in Parquet and JSON files is read with a decimal point.** The question about the decimal separator is asked for CSV only. A text column with `1.250` for 1,250 in such a file is read as one and a quarter.

**What-If on an upload is a rough estimate.** Prices in observed data often follow demand, which the estimate cannot remove, and with few segments the intervals can still be somewhat narrow (ADR-0026). The page says so.

**A damaged Parquet file is not always noticed.** Page checksums are verified, but many programs, DuckDB among them, do not write them. A changed byte can then look like another value.

**What an upload cannot hold.** Fractional quantities, refunds as negative amounts, more than 50 values in a segment, nested JSON and spreadsheets are refused or quarantined with a message.

## Behaviours to know (accounts, 2026-12-28)

**Google, Facebook and real mail were not tried.** Tests replace the providers and Resend with stand-ins that follow their documentation; SMTP is tested over a real encrypted connection to a mail server of the test. A real sign-in needs credentials of the host. `scripts/check_auth_config.py --send-test-email` tries the mail with them.

**Saved scenarios on a built-in data set are shared.** Whoever opens the application sees them and can delete them, with or without an account. A data set holds 50 of them; then one has to be deleted first. Scenarios on an own workspace are as private as the workspace.

**Facebook always gets an account of its own.** Facebook does not document that an address is verified, so it is not joined with the account of the same address. The two do not share data sets.

**Somebody can use up the codes of an address.** Five codes an hour are sent to one address, for all purposes together and whoever asks for them. Its owner may have to wait, or sign in with a provider. Whoever asks can also try five numbers per code, 600 a day, which finds the right one with a chance of about 0.06 % a day. Behind a proxy that `FORWARDED_ALLOW_IPS` does not name, all visitors together have five codes an hour.

**Somebody can block an address in new browsers.** Ten wrong passwords block the password for 15 minutes, and five requests an hour use up the codes. Whoever keeps doing both keeps the owner out, except with Google and in a browser where the owner has signed in with the password within 180 days.

**A Workspace address that gets a new holder.** Google vouches for it, so the new holder joins the account of the one before, and the old password still works until it is replaced over "Forgot password?".

**Passwords are not compared with lists of leaked ones.** Only about forty very common ones are refused. A lookup would be a request to another service.

**A mail for a new password can get lost without a word.** The page says "if there is an account", whether the mail left or not; a failure is only in the log of the server.

**Accounts are free, so the limits per person slow down somebody who means harm, and do not stop them.** Four accounts can take all 20 places for uploads, and whoever has many networks can ask for many codes. There is no limit of codes for the whole server.

**Workspaces from before the accounts are not shown.** They have no owner. Their files stay in `data/workspaces/` until somebody deletes them there.

**Safari needs `AUTH_COOKIE_SECURE=false` on `http://localhost`.** It does not keep secure cookies there; Chrome and Firefox do. This was not tried.

**There is no page for the account.** An account cannot be deleted or joined with another one in the application. A password is changed over "Forgot password?" only. Signing out ends the session of this browser only.
