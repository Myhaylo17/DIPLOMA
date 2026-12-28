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
- Measured on 2026-12-28 (Windows, synthetic rows, commit `84881c4`, runs `ingest_load_20261228T123656Z` and `ingest_load_15m_20261228T124239Z`):

  | Rows | Format | ETL, s | Peak worker, MiB | Peak API, MiB | Database, MiB | `/health` median / p95 / max, ms |
  |---|---|---|---|---|---|---|
  | 200,000 | .csv | 2.1 | 237 | 270 | 1.5 | 23 / 35 / 36 |
  | 2,000,000 | .parquet | 8.8 | 1045 | 277 | 1.5 | 26 / 39 / 45 |
  | 2,000,000 | .csv.gz | 8.6 | 938 | 276 | 1.5 | 24 / 36 / 57 |
  | 5,000,000 | .parquet | 21.3 | 1207 | 279 | 1.8 | 25 / 43 / 63 |
  | 5,000,000 | .csv.gz | 20.9 | 1209 | 286 | 1.8 | 25 / 41 / 46 |
  | 15,000,000 | .csv | 68.3 | 1246 | 252 | 3.0 | 27 / 44 / 54 |
  | 15,000,000 | .csv.gz | 68.2 | 1249 | 257 | 3.0 | 27 / 47 / 78 |
  | 15,000,000 | .parquet | 70.1 | 1239 | 260 | 3.0 | 27 / 47 / 59 |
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
