# ADR-0013: Incremental bronze, DQ and silver rebuilt from all of bronze

- Status: accepted
- Date: 2026-12-22
- Relates to: ADR-0001, ADR-0004, ADR-0006

## Context
KB §3.10 asks for idempotent re-runs (`_row_hash` + watermark) and KB §3.9 for a `batches` table with one row per ETL run. Rule R03 (overlap of two rentals of one vehicle) rejects the later-booked row, and R01 the later copy. Extracts arrive by pickup day, so a row of a later batch can have been booked before a row that an earlier batch already accepted. A gate that judged each batch once and froze the result would then keep the wrong row.

## Decision
- Bronze is append-only and incremental. Each run appends one batch with the rows past each table's watermark (`extract_seq`, `snapshot_date`, `event_id`; `_row_hash` for tables without an ordered key), optionally limited by a cutoff date. A batch is committed to `bronze/<run>/batches.jsonl` (rewritten atomically) only after its run has published; files of an uncommitted batch (crash, failed check, failed publish) are deleted before the next run, which appends the same rows again under the same id.
- SCD2, the DQ gate, silver and gold are rebuilt from all committed bronze on every run, deterministically. A row's rejection is attributed to its bronze batch (`batch_id`) and to the run that first rejected it (`detected_batch_id`, kept across runs).
- `batch_id` is `B0001, B0002, ...` per run id; `_ingested_at` and `detected_at` are wall-clock values and are excluded from content hashes (`TableSpec.volatile`).
- Float measures in gold are summed as `DECIMAL(38, 12)`: a parallel sum of doubles depends on row order and broke rebuild equality (measured on tier T before the fix).

**Amended 2026-12-23 (Phase 7 audit, H5):** the row-local rules run before R01, so "the later copy" is judged among valid rows only. A corrected resend of a defective row is accepted (A-048).

## Consequences
- Positive: re-running with no new rows is a no-op with identical hashes; replaying the extract in batches gives the same silver, gold and quarantine as one batch (tested on T, apart from batch-id columns).
- Negative: every run costs a full rebuild of silver and gold (tier S: about 3 s per run, 27 s for a 13-batch quarterly replay). Health of an old batch can change when a later batch arrives; `dq_batch_summary` shows the current judgement, `app_state.sqlite` the numbers at run time.

## Rejected alternatives
- Judge each batch once against accepted silver: wrong for R03 and R01 across batches (see context).
- Delta Lake / MERGE-based upserts: machinery ADR-0001 rejected; the rebuild is cheap at the tiers we run.
