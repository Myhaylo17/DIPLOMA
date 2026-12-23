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

## Consequences
- Positive: another file of the same shape needs a YAML file and no code, unless one of its columns has a name the loader uses itself, such as `units`, `date` or `revenue` (known limitation M20). `engine/` did not change.
- Negative: the adapter covers one shape (a row per stay). Another shape, such as order lines, needs an adapter of its own.
- Negative: every run rebuilds everything; there is no incremental load for flat files.
- Negative: the measure keeps its registry id `rented_days`, visible in the profile YAML; only its label and name are reworded.
- Without a booking id a repeated row cannot be told from a second identical booking, so it is counted, not removed (A-044).

## Rejected alternatives
- A hotel-specific ETL module: domain code, the opposite of what E6 is meant to show.
- Mapping the file onto the car-rental contracts: needs invented vehicles, tariffs and costs.
- A general mapping language for any source: far more than two domains justify.
