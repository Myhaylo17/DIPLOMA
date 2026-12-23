# Known limitations

Findings of the Phase 7 system audit (`docs/audits/phase7_full_system_audit.md`) that stay as they are. Accepted by the human on 2026-12-23. None of them changes a published number, a formula or a stored experiment on the demo data (`S-42-92bad0d5`).

Of 23 `MEDIUM` findings 11 are fixed and 12 are listed here. Of 28 `LOW` findings 2 are fixed (a negative `price_total` goes to quarantine; the screenshots are current) and 26 are listed here.

## MEDIUM

| ID | Limitation | When it shows |
|---|---|---|
| M4 | Days without rows are missing from a sparkline, so "vs the day before" can mean an earlier day | Never on the demo data (45 segments × 1,096 days, no gap); on the hotel profile with a narrow filter |
| M8 | With only `KPITREE_PROFILE=hotel_bookings` set, `/health` labels the car data "Real data" and the main endpoints answer 500 | Only when the default profile is changed without its database |
| M9 | Lone surrogates and JSON nested 5,000 levels deep give 500 instead of 422 | Hand-crafted requests only |
| M10 | Two ETL runs at the same time share one temporary file; one of them fails | Only when `make etl` is started twice |
| M11 | A tab that was open while a database was published mixes two data versions until it is reloaded | Reload the page after an ETL run |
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

## Found while fixing
- The KPI tree fades the nodes outside the highlighted branch while the pointer rests on a factor (45 % opacity). This is the effect of M16, but it lasts only as long as the pointer stays.
