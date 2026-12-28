# ADR-0026: Data ingest through the UI and isolated workspaces

- Status: accepted; limits, memory of the child and kept files changed by ADR-0027; uploads have an owner since ADR-0028
- Date: 2026-12-28
- Relates to: ADR-0003, ADR-0008, ADR-0014, ADR-0017, ADR-0019, ADR-0024
- Changes: A-033 (the Could endpoint `ingest/upload` is now approved by the human)

## Context
KB §5 and §6.4 list an upload page as Could. On 2026-12-28 the human asked for it: a user uploads a CSV, Parquet or flat JSON file, maps its columns, runs it through the pipeline and switches the whole application to the result. The published demo database must not change, and the application has to fit a small hosted machine.

ADR-0019 already has a pipeline for one flat file that a profile describes, and `?profile=` already reaches every endpoint, explain key, cache, saved scenario and link.

## Decision
- **A workspace is a profile.** Its id (`ws_` and 12 hex digits, made by the server) is the value of `?profile=`. There is no second parameter and no header, so a request cannot name a data set and a workspace that disagree. Without the parameter the base data set answers. An unknown or deleted id is 404 `unknown_profile`: answering with the base data instead would show figures under a wrong name.
- **Files.** `data/workspaces/<id>/` holds the uploaded file, the generated `profile.yaml`, bronze, silver and `analytic.duckdb`. The registry and the jobs are tables of `app_state.sqlite`. Names given by a user never become a path.
- **The same pipeline.** `run_flat` loads the file. `FlatIngest` got optional settings (one date column with a stated format, decimal comma, a total per row instead of a unit price, no cancellation flag, no spreading over days). Profiles without them behave as before.
- **A child process per file.** `api` may not import `etl` (ADR-0003), and a hostile file must not take the API down. Inspection and pipeline run as `python -m kpitree.etl.worker` and report in JSON lines. An `asyncio.Lock` lets one child run at a time; jobs wait in a queue. DuckDB of the child gets 256 MB and two threads.
- **Publication.** The database is built as `analytic.duckdb.tmp`, checked, and put in place with `os.replace`.
- **Nothing is guessed silently.** If nearly all dates fit several formats, or the numbers fit both a decimal point and a decimal comma (`1.250`), the user has to choose; one odd row does not decide. A status word that is not known sends the row to quarantine. The job reports accepted rows that lie outside the complete months, and values that were rounded to two decimals.
- **Column names.** Headers with characters that only make sense in an attack are refused. Independently of that, no header text reaches SQL (ADR-0019, amendment): identifiers are normalized names, values are bound.
- **What-If** is on when the elasticity can be fitted on the uploaded data, otherwise the page says why it is off. A notice says that prices in observed data move together with demand (KB §3.12 keeps What-If off for the hotel data for that reason). Estimate, scenarios and backtest are tried once before the workspace is shown.
- **Standard errors of uploads.** The model of the base data has cluster-robust errors by segment (KB §4.3). They need many segments per group. With one segment column every group is one segment: in 150 simulated panels per case their 95 % interval held the true value in 0 to 64 % of cases. The profile of an upload therefore asks for `standard_errors: serial`: the classical variance, widened for the lag-1 correlation of the residuals and the price. In the same simulation it held the true value in 85 to 95 % (lowest with two groups, 12 months and strongly correlated noise). The base profiles are unchanged.
- **Labels.** Uploads carry the data label "Uploaded data": the application cannot know whether they are real.

## Consequences
- Positive: all pages work on a workspace without a change of their own; deleting one is deleting a directory and its rows.
- Negative: a second Python process costs memory and about the start time of the interpreter per file.
- Memory: 256 MB is the limit of DuckDB, not of the process. A CSV of 19.4 MB with 750,000 rows took a peak of 464 MiB in the child (362 MiB with `KPITREE_INGEST_MEMORY_LIMIT=128MB`, 6.5 instead of 5.5 s; Windows, 2026-12-28). The API process comes on top, so a host needs about 1 GB.
- Negative: one instance only. The lock and the queue live in one process; two instances on one data directory are not supported.
- Negative: on a host without a persistent disk the uploads are gone after a restart.
- There is no login (KB: local application). Everyone who can reach a hosted copy sees and can delete every upload.
- Quantities are whole numbers; negative amounts (refunds) go to quarantine, because the factor model needs values that are not negative.

## Rejected alternatives
- `X-Workspace-Id` header or a `workspace` parameter next to `profile`: two sources of truth, and a header is lost in a shared link.
- ETL inside the API process: breaks ADR-0003, and the memory of DuckDB and Arrow would stay with the server.
- One database with a workspace column: a query without its filter would mix data sets, and the base file would have to be writable.
- A mapping language with formulas: more than the task needs (ADR-0019).
