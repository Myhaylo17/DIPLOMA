# Known limitations

Findings of the Phase 7 system audit (`docs/audits/phase7_full_system_audit.md`) that stay as they are. Accepted by the human on 2026-12-23. None of them changes a published number, a formula or a stored experiment on the demo data (`S-42-92bad0d5`).

Of 23 `MEDIUM` findings 12 are fixed (M11 on 2026-12-24, ADR-0017) and 11 are listed here. Of 28 `LOW` findings 2 are fixed (a negative `price_total` goes to quarantine; the screenshots are current) and 26 are listed here.

## MEDIUM

| ID | Limitation | When it shows |
|---|---|---|
| M4 | Days without rows are missing from a sparkline, so "vs the day before" can mean an earlier day | Never on the demo data (45 segments × 1,096 days, no gap); on the hotel profile with a narrow filter |
| M8 | With only `KPITREE_PROFILE=hotel_bookings` set, `/health` labels the car data "Real data" and the main endpoints answer 500 | Only when the default profile is changed without its database |
| M9 | Lone surrogates and JSON nested 5,000 levels deep give 500 instead of 422 | Hand-crafted requests only |
| M10 | Two ETL runs at the same time share one temporary file; one of them fails | Only when `make etl` is started twice |
| M12 | After a switch of the profile, `meta` and `health` are requested more often than needed | No visible effect |
| M13 | An unreadable 200 answer in the Explain drawer shows the developer screen of the router | Only with a broken proxy or server |
| M19 | An empty file, UTF-16 or cp1251 stops the flat loader with a raw DuckDB message; one absurd number of nights stops the load | Other CSV files; the load fails, nothing is published |
| M20 | A source column with a name the loader uses itself (`units`, `date`, `revenue`) collides with it | Other CSV files; fails loudly. "A YAML file and no code" (ADR-0019) holds only for files without such names |
| M21 | The incomplete first month can be reached through a daily range without a notice | Hotel profile, July 2015 |
| M22 | With less than 12 months of data, What-If treats the missing months as zero without a notice | Tier T only; tiers S and M have 36 months |
| M23 | A filter on a dimension that is not text fails | No profile has one |

## LOW

**Metrics (3)**
- A NULL and the text `"None"` in a dimension would merge into one segment.
- The headline text of the API ignores A-037 ("rose by 35940.0 %"); the page shows its own text.
- Some latency and carry-over figures in the Phase 7 summary and in A-043 have no stored run.

**API (6)**
- One corrupt scenario row hides the whole list; errors of the state file are a generic 500; saved scenarios have no limit and cannot be deleted.
- 409 and 500 are missing in OpenAPI.
- Publishing gives up under constant load without a pause; the old file stays valid.
- There is no check of the `Host` header (the application is local only).
- `GET /whatif/scenarios` is not gated by capability, and scenario names accept control characters.
- "Run the ETL" is the wrong advice for an unpublished hotel profile, which needs `make e6`.

**ETL (3)**
- A failed full rebuild loses the batch history.
- Fractional nights and odd lead times are not checked.
- Raw files are not compared with the hashes of their manifest.

**State of the frontend (6)**
- A scenario can be saved while the old answer is still on screen.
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

**Live data (2)**
- The published demo was built as one batch, while `make etl TIER=S` makes 13: the KPI tables are the same, the content hash, the seed of What-If and the list of batches are not.
- About 550 MB of local leftovers lie in `data/tmp/whatif` and `.claude-tmp`. The databases in `data/tmp/whatif` are the inputs of the stored What-If results.

## Behaviours to know (fourth sprint)

**`make data` ignores `KPITREE_DATA_DIR`.** The generator is a separate command (`kpitree-gen generate`). Its `--out` option, the data root, defaults to the relative path `data`, and `make data` does not pass it. So the run always goes to `data/raw/<run_id>` and `data/ground_truth/<run_id>` under the directory where `make` runs, which is the repository. `KPITREE_DATA_DIR` is read only by the ETL and the API (`Settings.data_dir`). If it points elsewhere, `make etl` looks for the raw data there and does not find the run that `make data` wrote. With `--force`, as `make data` uses it, an existing run with the same id is deleted and written again. What to do: leave `KPITREE_DATA_DIR` unset, or call the generator yourself with the same root, for example `uv run kpitree-gen generate --tier S --seed 42 --out <root> --force --verify`.

**A scenario saved before 2026-12-24 is current only while its exact file is live.** Such a scenario (the demo's `test`) carries the version of the file (time and size), not of its content (ADR-0017, amendment). It is current while that very file is live. The next publication makes it "older", even when the data are equal, because its content hash was never stored and the API cannot prove that the data are the same. This happens once, and the scenario stays "older" from then on. Nothing is migrated. "Run again on current data" on Scenario Comparison saves a fresh copy under a new name (the old name plus ` (run N)`) with the content version. The old scenario stays, because scenarios cannot be deleted (A-030). Scenarios saved after 2026-12-24 keep their status through a publication of the same data.

**Release Diff sees only what was archived.** History starts with the first publication of different data after 2026-12-24; until then the page shows one release, as on the demo. An archive holds the monthly table only, so days, bookings and tariffs are not compared. The 12 newest archives per database are kept. An archive that lacks a column the profile reads today is reported as incompatible. Publishing another tier or seed over the same file makes the old one a release of a different run, and the page says so in a notice.

**A publication needs a short pause between requests.** On Windows the live file cannot be replaced while a request has it open. `publish` retries for 10 seconds (40 times 0.25 s). Two clients that ask without any pause for all of that time make the ETL fail with `PublishError`; the live data stay as they were, and the next run succeeds. This is older than Release Diff, but a Release Diff request holds the file longer than most. With a pause of 100 ms between requests the publication went through.

**The value of rejected rows is not lost revenue.** It is what the source wrote on them. Rows in another currency and rows without a usable amount are counted, not summed.

## Behaviours to know (visual analytics suite, ADR-0022)

**The blast amount is phantom, and an upper bound for the rows it values.** A quarantined row is stored under the first rule it failed; later rules are not run again. On the synthetic data the planted rows of R02 and R04 to R07 are cancelled bookings, so those rules show rows and a phantom amount of 0.

**"Safe" in the operating zone covers price changes only.** Capacity, demand and cost levers have no observed range, so no cell is ever marked as outside the data because of them. The page says so next to the count. A lever that changes the price of a group with an unmeasured reaction (SUV on `S-42`) leaves no safe cell.

**Localized and systemic are conventions (A-050).** The limits were not derived from the data. The rounding tolerance was measured on tiers S and T only.

**The scenario backtest tests the method.** The data are synthetic, the model has no trend and holds the cost rates of the base period. On `S-42` the profit forecast for 2025 is far too high for that reason; nothing was tuned.

## Found while fixing
- The KPI tree fades the nodes outside the highlighted branch while the pointer rests on a factor (45 % opacity). This is the effect of M16, but it lasts only as long as the pointer stays.
