# ADR-0027: Uploads of up to 2 GB and 15 million rows

- Status: accepted
- Date: 2026-12-28
- Relates to: ADR-0003, ADR-0008, ADR-0019, ADR-0026
- Changes in ADR-0026: the limits, the memory of the child, what stays on disk

## Context
ADR-0026 accepts 25 MB and one million rows. The human asked for 2 GB and 15 million rows on the same machine, with limits a host can set, `.csv.gz`, and proof by load tests. The pipeline of ADR-0026 leaves every layer in the published database and as Parquet, although the application reads only a few small tables of the result.

## Decision
- **Limits.** `INGEST_MAX_MB`, `INGEST_MAX_ROWS`, `DUCKDB_MEMORY_LIMIT`, `DUCKDB_THREADS` and `INGEST_TIMEOUT_SEC` have no prefix, as asked for; the `KPITREE_INGEST_…` names work too and win, because the API hands its limits to the child through them. The API's own DuckDB keeps `KPITREE_DUCKDB_…`. `GET /ingest/limits` returns the limits and formats; `GET /workspaces` no longer does.
- **Receiving.** The body is written to disk in pieces of 2 MiB. When it passes the limit the answer is 413 and the file is deleted. Closing the connection at once would reset it, and browsers then show no answer. So the answer goes out first, what still arrives is thrown away for at most 30 s (3 s without a byte), and then the connection is closed.
- **`.csv.gz`** is unpacked by the child as a stream with its own limit (`INGEST_MAX_UNPACKED_MB`), so a small file cannot fill the disk.
- **A database for the work.** The child builds all layers in `tmp/<name>.work.duckdb` with `preserve_insertion_order = false` and spills to the same directory. Then it copies the tables the application reads into a new file, which is published with `os.replace`. A workspace gets no bronze or silver Parquet. `raw/` and `tmp/` are removed after publication, so a workspace is `profile.yaml` and `analytic.duckdb`.
- **SQL.** Copies of a row are found by grouping hashes instead of a window over all rows, and the source row is kept as JSON only for rows in quarantine. The content hash of a file does not change by this.
- **The child has a lower priority** than the API, so pages stay quick while a file is loaded.
- **The wizard** recommends `.csv.gz` or `.parquet` above two million rows, because the upload is several times smaller.

## Consequences
- Load tests (`make load`, `make load-heavy`) run on a real server and measure memory, time and `/health` from outside. CI runs `make load` on Linux. Results: `experiments/results/history/ingest_load*.md`.
- Measured on 2026-12-28 (Windows, synthetic rows, commit `d7786e1`, runs `ingest_load_20261228T120130Z` and `ingest_load_15m_20261228T120712Z`):

  | Rows | Format | ETL, s | Peak worker, MiB | Peak API, MiB | `/health` median / p95 / max, ms |
  |---|---|---|---|---|---|
  | 200,000 | .csv | 2.2 | 242 | 272 | 22 / 31 / 32 |
  | 2,000,000 | .parquet | 8.9 | 911 | 274 | 24 / 35 / 46 |
  | 2,000,000 | .csv.gz | 8.7 | 913 | 278 | 26 / 41 / 48 |
  | 5,000,000 | .parquet | 21.3 | 1206 | 280 | 25 / 40 / 67 |
  | 5,000,000 | .csv.gz | 21.0 | 1206 | 282 | 24 / 44 / 50 |
  | 15,000,000 | .csv | 69.2 | 1244 | 255 | 26 / 45 / 57 |
  | 15,000,000 | .csv.gz | 67.0 | 1248 | 257 | 27 / 47 / 60 |
  | 15,000,000 | .parquet | 71.0 | 1237 | 261 | 25 / 47 / 56 |
- The memory limit is that of DuckDB. Python and Arrow come on top, so a host needs about 2 GB for the defaults, or lower limits.
- Disk: while a CSV is loaded, the file and the work database exist together. A packed file is also unpacked first. What DuckDB spills comes on top.
- One child at a time, as before: the inspection of a second upload waits behind a running build, up to `INGEST_TIMEOUT_SEC`.
- The rows of an accepted file cannot be read again from a workspace: another mapping needs another upload.
- `GET /workspaces` lost its field `ingest`. The web application is its only client.

## Rejected alternatives
- A separate queue service (Celery, Redis): one machine and one job at a time do not need it.
- Resumable uploads in parts: useful over the internet, but a protocol of its own; the upload can be repeated.
- `VACUUM` or `CHECKPOINT` after dropping tables: DuckDB keeps the freed blocks in the file.
- Pandas or Polars in the child: a second engine with its own memory next to DuckDB.
