# ADR-0026: Data ingest through the UI and isolated workspaces

- Status: accepted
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
- **A child process per file.** `api` may not import `etl` (ADR-0003), and a hostile file must not take the API down. Inspection and pipeline run as `python -m kpitree.etl...` and report in JSON lines. An `asyncio.Lock` lets one child run at a time; jobs wait in a queue. DuckDB of the child gets 256 MB and two threads.
- **Publication.** The database is built as `analytic.duckdb.tmp`, checked, and put in place with `os.replace`.
- **Nothing is guessed silently.** If a date column fits several formats, the user has to choose one. A status word that is not known sends the row to quarantine.
- **Column names.** Headers with characters that only make sense in an attack are refused. Independently of that, no header text reaches SQL (ADR-0019, amendment): identifiers are normalized names, values are bound.
- **What-If** is on when the elasticity can be fitted on the uploaded data, otherwise the page says why it is off. A notice says that prices in observed data move together with demand (KB §3.12 keeps What-If off for the hotel data for that reason).
- **Labels.** Uploads carry the data label "Uploaded data": the application cannot know whether they are real.

## Consequences
- Positive: all pages work on a workspace without a change of their own; deleting one is deleting a directory and its rows.
- Negative: a second Python process costs memory and about the start time of the interpreter per file.
- Negative: one instance only. The lock and the queue live in one process; two instances on one data directory are not supported.
- Negative: on a host without a persistent disk the uploads are gone after a restart.
- There is no login (KB: local application). Everyone who can reach a hosted copy sees and can delete every upload.
- Quantities are whole numbers; negative amounts (refunds) go to quarantine, because the factor model needs values that are not negative.

## Rejected alternatives
- `X-Workspace-Id` header or a `workspace` parameter next to `profile`: two sources of truth, and a header is lost in a shared link.
- ETL inside the API process: breaks ADR-0003, and the memory of DuckDB and Arrow would stay with the server.
- One database with a workspace column: a query without its filter would mix data sets, and the base file would have to be writable.
- A mapping language with formulas: more than the task needs (ADR-0019).
