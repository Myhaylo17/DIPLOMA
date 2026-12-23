# Test fixtures

`fixtures/*.json` are responses of the real API on the demo run (see `run_id` in
`fixtures/health.json`), recorded with a dimension filter to keep them small:

```
make run
node web/scripts/record-fixtures.mjs
```

Do not edit them by hand. Record them again when `docs/openapi.json` changes.
