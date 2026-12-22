---
paths:
  - "web/src/**/*.ts"
  - "web/src/**/*.tsx"
---

- No domain strings (class, branch, metric names) in components: read them from `/api/v1/meta/schema`.
- API types come only from `web/src/api/generated/`; never edit that folder.
- Charts go through the typed `<Chart>` wrapper (tree-shaken ECharts imports); tooltips through `<ChartTooltip>` and must answer: how much, where from, how far to trust.
- Every data view has loading, empty and error states.
- Money, percent and date formatting only through the shared `format` module; money in ₴.
- Positive/negative values need a non-colour cue (arrow or sign) as well as colour.
