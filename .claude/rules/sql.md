---
paths:
  - "**/*.sql"
  - "src/kpitree/metrics/**"
  - "metrics/**"
  - "profiles/**"
---

- Values are always bound parameters; identifiers come only from the validated allow-list built from profile YAML.
- Every generated query can be rendered to text for the Explain drawer, with parameters shown separately.
- Point-in-time joins use `booking_date >= valid_from AND booking_date < valid_to`.
- Avoid `list()`, `string_agg()` and `PIVOT` on raw rows; read `gold_kpi_agg` for UI and LMDI.
- Profile and registry files are validated by Pydantic at startup; unknown keys are errors.
