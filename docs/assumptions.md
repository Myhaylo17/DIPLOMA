# Assumptions

Format: id, question, decision, reason, date. Add a row when a requirement is ambiguous and you take the smallest reasonable interpretation.

## A-001: meaning of `dpu_per_day`
- Question: the KB does not define `dpu_per_day`.
- Decision: depreciation per available vehicle-day (not per rented day).
- Reason: smallest interpretation consistent with `fixed_daily_overhead` being per available vehicle-day and with the margin decomposition in KB §4.1.
- Date: 2026-12-22
- Status: open, confirm with the supervisor.
