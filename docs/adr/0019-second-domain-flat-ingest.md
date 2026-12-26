# ADR-0019: A second domain: flat booking file, and presentation taken from the profile

- Status: accepted
- Date: 2026-12-23
- Relates to: ADR-0003, ADR-0007, ADR-0017, ADR-0018

## Context
KB §1.1 claims that another domain needs only a profile, and E6 (KB §4.4) tests the claim on real bookings. The pipeline up to Phase 6 reads the seven extracts of the car-rental generator, and some of what the application shows was fixed in code: the currency, the words of the pilot domain in a few texts, the quality rules and the lineage graph, the axes of the Overview matrix.

A real booking file has one row per stay: arrival date in three columns, nights, a price per night, a cancellation flag. It has no booking id, no capacity, no tariff history and no costs.

## Decision
- **One generic adapter, described by the profile.** `ingest: {kind: flat_bookings, ...}` in the profile names the source table, the columns of the arrival date, the columns whose sum is the number of units, the unit price, the lead time (silver derives the booking date from it, KB §3.12), the cancellation flag, the source column of every dimension, and the quality rules (`field op value`, or "identical to an earlier row"; since the Phase 7 audit also "event date outside a range"). The cancellation flag lists the texts for cancelled and for kept; any other text is unknown and left to a rule (A-049). The CSV dialect is stated, not guessed: quotes as in RFC 4180 and the `delimiter` of the profile, a comma by default (audit M18). `contracts/ingest.py` validates it and derives the table specifications; `etl/flat.py` with `etl/sql/flat.sql` runs raw → bronze → DQ gate → silver → gold. Column names from the profile pass the identifier check before they are quoted into SQL (ADR-0007).
- **Separate published files.** The profile is loaded into `analytic_<profile>.duckdb` next to the default database (ADR-0017). A run refuses to replace a file that holds another data set. The published file has the gold and DQ tables only; bronze and silver are Parquet.
- **Presentation in the profile.** `currency`, `labels` (measures and factors reworded for the domain), `matrix_axes` formats and `capability_notes` (why a page is missing) are profile data, served by `/api/v1/meta/schema`. React and the `.xlsx` export read them from there.
- **Capabilities.** `scd2_audit`, `whatif` and the capacity factor are off for this profile (KB §3.12). The API answers 422 `capability_disabled`; the application shows the reason and links to the pages that work.
- **Experiments follow the profile.** A stored run that names a profile is shown for that profile only.

## Amendment (2026-12-26): headers of the source file (M20)
- **Problem.** Headers had to be lower-case snake_case, and a column named like one of the loader's own (`units`, `date`, `revenue`) collided with it.
- **Mapping.** `ingest.column_mapping: {<name>: "<header as in the file>"}` names a column explicitly; a BOM and spaces around the header do not matter. The name is then used by the rest of `ingest` and by `quality`. A name that nothing uses, two names for one header and an internal name are refused at profile load. A mapped name never falls back to a similar header.
- **Normalization** of every other header: lower case, each run of characters outside `a-z0-9` becomes one `_`, none at the ends, `col_` before a leading digit.
- **Internal names.** `INTERNAL_NAMES` in `contracts/ingest.py` is built from the table contracts: the derived fields and every column the loader adds next to source columns or segments. Such a name always means the loader's column; the source column is called `<name>_src`. A rule on `units` tests the sum of the unit columns, a rule on `units_src` the column of the file. The profile is refused when it uses an internal name for a source column or a segment. A rule on a derived field logs a warning when the file has an unread column of that name.
- **Working names** in `flat.sql` start with an underscore, which no source column or segment can. A test loads a file whose headers are all the words of `flat.sql`.
- **Errors.** Two headers for one column the profile reads stop the load and are both named; a missing column lists the real headers and points to `column_mapping`. A column the profile does not read never stops a load: without a usable name of its own it is `_column_<position>` in the raw payload.
- **No text of a header reaches SQL.** The file is read with the resolved names. Detection by DuckDB is now off entirely: it failed on a BOM before a quoted header with a delimiter and took `#` for a comment, which dropped rows silently.
- **Every row is counted twice.** Without detection DuckDB ends the file silently at a quote that nothing closes. The rows are therefore counted with Python's `csv` as well, and a difference stops the load (found in the review of this change). The file is read twice.
- `hotel_bookings` did not change: same `ingest` section, same `content_hash` on the test fixture (golden test); the real file is no longer on the computer of this change.

## Consequences
- Positive: another file of the same shape needs a YAML file and no code, whatever its headers are (amendment above). `engine/` did not change.
- Negative: the adapter covers one shape (a row per stay). Another shape, such as order lines, needs an adapter of its own.
- Negative: every run rebuilds everything; there is no incremental load for flat files.
- Negative: the measure keeps its registry id `rented_days`, visible in the profile YAML; only its label and name are reworded.
- Without a booking id a repeated row cannot be told from a second identical booking, so it is counted, not removed (A-044).

## Rejected alternatives
- A hotel-specific ETL module: domain code, the opposite of what E6 is meant to show.
- Mapping the file onto the car-rental contracts: needs invented vehicles, tariffs and costs.
- A general mapping language for any source: far more than two domains justify.
