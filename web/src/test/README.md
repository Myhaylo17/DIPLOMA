# Test fixtures

`fixtures/*.json` are responses of the real API on the demo run (see `run_id` in
`fixtures/health.json`), recorded with a dimension filter to keep them small:

```
mkdir -p .claude-tmp/fixtures/gold
cp data/gold/analytic.duckdb .claude-tmp/fixtures/gold/
uv run python tests/make_release_pair.py .claude-tmp/fixtures/gold/analytic.duckdb
KPITREE_ANALYTIC_DB=.claude-tmp/fixtures/gold/analytic.duckdb \
  KPITREE_APP_STATE_DB=.claude-tmp/fixtures/app_state.sqlite uv run kpitree-api
node web/scripts/record-fixtures.mjs
```

The older release of `release_diff.json` is invented by `tests/make_release_pair.py`; the live side
is the demo run.

Do not edit them by hand. Record them again when `docs/openapi.json` changes.

The answers of the data ingest (`ingest.ts`) are written by hand and checked against the generated
types: a recorded job would show only one of its states.
