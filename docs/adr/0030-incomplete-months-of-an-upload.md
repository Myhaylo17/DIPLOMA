# ADR-0030: Incomplete months of an uploaded file

- Status: accepted
- Date: 2026-12-30
- Relates to: ADR-0026, ADR-0019, assumption A-054
- Closes: audit finding BE-1

## Context
A month of an uploaded file counts only when the file covers it from the first to the last day. The covered days came from the accepted rows alone. So two rows with an unreadable amount on 1 January removed 60 good rows of January from every total, and a shop that is closed on 1 January and 31 December lost both months. The job said so once; the pages did not.

## Decision
- **Quarantined rows cover their day.** A row with a readable date shows that the file reaches that day, also when its amount is rejected. Only months that contain the first or the last accepted row are extended this way, so one mistyped date far outside cannot add a month.
- **An incomplete month stays out of the monthly tables.** The decomposition, the base year of What-If and the backtest compare sums of months. Three weeks against a whole month would be a false fall in volume, and LMDI would explain it exactly.
- **The data set names what is left out.** `data_span.left_out_months` in `GET /meta/schema` lists month, first and last accepted day and rows. Every page of the data set shows it, also on paper, and it cannot be dismissed.
- **The list is derived** from the published daily and monthly tables, not stored. Workspaces that were built before have it too.
- **The way out is in the data.** A row with a zero value on the missing day completes the month. The notice says so.

## Consequences
- Nothing changes for profiles that spread a value over days (`spread: daily`) or for the built-in data; the list is empty there. `content_hash` of `S-42` is the same.
- A workspace that was built before keeps the months it lost to quarantined rows until the file is uploaded again. The notice names them.
- A quarantined row can complete a month whose sum then lacks its amount. The quality page counts that row, as for any other day.

## Rejected alternatives
- Include incomplete months with a badge: every total, effect and simulation that touches one would need the badge, and the first one without it would be wrong.
- A switch per upload "keep incomplete months": the same problem, chosen by a person who cannot see the consequence yet.
- Scale the month up to its full length: invents revenue.
