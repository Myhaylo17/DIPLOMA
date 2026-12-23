---
paths:
  - "web/src/**/*.ts"
  - "web/src/**/*.tsx"
---

- No domain strings (class, branch, metric names) in components: read them from `/api/v1/meta/schema`.
- API types come only from `web/src/api/generated/`; never edit that folder.
- Charts go through the typed `<Chart>` wrapper (tree-shaken ECharts imports); tooltips through `<ChartTooltip>`: a short heading and two to five aligned figures (A-040). No permanent line about source or trust; a warning appears only when the residual is not zero. Formulas, SQL and lineage belong to the Explain drawer.
- Every data view has loading, empty and error states.
- Money, percent and date formatting only through the shared `format` module; the currency comes from the profile metadata (`/api/v1/meta/schema`), never hardcoded.
- Positive/negative values need a non-colour cue (arrow or sign) as well as colour.
