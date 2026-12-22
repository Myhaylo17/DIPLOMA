---
name: verify-data
description: Verify generated data and ETL results against ground truth and print a compact evidence table
argument-hint: <tier T|S|M> [seed]
disable-model-invocation: true
---

Verify the data pipeline for tier $ARGUMENTS (default seed 42 if none is given).

1. Run `make data` for the tier and `kpitree-gen verify`; capture every V1-V11 result with numbers.
2. If the ETL exists, run `make etl` and check against the ground truth: silver bookings equal `bookings_clean`; DQ recall and precision per rule against `defects.parquet`; derived SCD2 equals `*_versions_true.parquet`; revenue reconciliation difference; re-run idempotency (content hashes unchanged).
3. Print one table: check, expected, measured, pass/fail. Quote real values only.
4. If anything fails, list the likely cause and the file to look at. Do not change code in this step.
