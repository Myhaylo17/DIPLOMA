# Data dictionary

Generated from `kpitree.contracts` by `kpitree-gen describe`; do not edit by hand.

Conventions: ids `int64`; codes `string`; money `decimal128(12,2)`; dates `date32`;
timestamps `timestamp[us, UTC]`. Business dates use `Europe/Kyiv`.

Schema version `1.0.0`, schema hash `01f721f5b9218940`.

## `bookings` (raw)

Grain: one row per booking version exported by the booking system. Natural key: `extract_seq`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `extract_seq` | `int64` | no | Monotone export watermark (gaps allowed). |
| `extract_ts` | `timestamp[us, tz=UTC]` | no | Export time (nightly batch after the pickup day). |
| `booking_id` | `int64` | no | Booking id; duplicates are defect R01. |
| `vehicle_id` | `int64` | yes | Vehicle; null is defect R07. |
| `class_id` | `string` | no | Vehicle class at pickup. |
| `branch_id` | `string` | no | Pickup branch. |
| `booking_ts` | `timestamp[us, tz=UTC]` | no | When the booking was made (UTC). |
| `start_ts` | `timestamp[us, tz=UTC]` | yes | Pickup time (UTC); null is defect R07. |
| `end_ts` | `timestamp[us, tz=UTC]` | yes | Return time (UTC); null is defect R07. |
| `status` | `string` | no | completed, cancelled or no_show. |
| `cancelled_ts` | `timestamp[us, tz=UTC]` | yes | Cancellation time; only for status=cancelled. |
| `price_total` | `decimal128(12, 2)` | yes | Booked amount in `currency`; null is defect R07. |
| `currency` | `string` | no | ISO code; anything but UAH is defect R05. |

## `tariff_snapshots` (raw)

Grain: one row per (day, class, branch): the full current tariff table. Natural key: `snapshot_date`, `class_id`, `branch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `snapshot_date` | `date32[day]` | no | Date of the daily full snapshot (Europe/Kyiv). |
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `price_per_day` | `decimal128(12, 2)` | no | Tariff valid on snapshot_date. |
| `currency` | `string` | no | ISO currency code. |

## `cost_rule_snapshots` (raw)

Grain: one row per (day, class, branch): the full current cost-rule table. Natural key: `snapshot_date`, `class_id`, `branch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `snapshot_date` | `date32[day]` | no | Date of the daily full snapshot (Europe/Kyiv). |
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `dpu_per_day` | `decimal128(12, 2)` | no | Depreciation per available vehicle-day (A-001). |
| `fixed_daily_overhead` | `decimal128(12, 2)` | no | Overhead per available vehicle-day. |
| `variable_cost_per_rental` | `decimal128(12, 2)` | no | Cost per rental (cleaning, admin). |
| `maintenance_pct` | `decimal128(7, 4)` | no | Maintenance as a share of rental revenue. |

## `fleet_events` (raw)

Grain: one row per fleet event. Natural key: `event_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `event_id` | `int64` | no | Event id, increasing in time. |
| `vehicle_id` | `int64` | no | Vehicle. |
| `event_ts` | `timestamp[us, tz=UTC]` | no | When the event took effect (UTC). |
| `event_type` | `string` | no | added, removed, transferred or reclassified. |
| `class_id` | `string` | no | Class after the event (last class for removed). |
| `branch_id` | `string` | no | Branch after the event (last branch for removed). |

## `maintenance` (raw)

Grain: one row per maintenance window. Natural key: `vehicle_id`, `start_ts`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `vehicle_id` | `int64` | no | Vehicle out of service. |
| `start_ts` | `timestamp[us, tz=UTC]` | no | Start of the window (UTC). |
| `end_ts` | `timestamp[us, tz=UTC]` | no | End of the window (UTC). |

## `dim_class` (raw)

Grain: one row per vehicle class. Natural key: `class_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `class_id` | `string` | no | Class code. |
| `class_name` | `string` | no | Display name. |

## `dim_branch` (raw)

Grain: one row per branch. Natural key: `branch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `branch_id` | `string` | no | Branch code. |
| `branch_name` | `string` | no | Display name. |
| `city` | `string` | no | City. |
| `branch_type` | `string` | no | airport, city_center, station or suburban. |
| `price_factor` | `double` | no | Tariff multiplier of the branch type (assumed). |
| `demand_factor` | `double` | no | Demand multiplier of the branch type (assumed). |

## `bookings_clean` (truth)

Grain: one row per clean booking (the raw schema, defect rows removed). Natural key: `booking_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `extract_seq` | `int64` | no | Monotone export watermark (gaps allowed). |
| `extract_ts` | `timestamp[us, tz=UTC]` | no | Export time (nightly batch after the pickup day). |
| `booking_id` | `int64` | no | Booking id; duplicates are defect R01. |
| `vehicle_id` | `int64` | yes | Vehicle; null is defect R07. |
| `class_id` | `string` | no | Vehicle class at pickup. |
| `branch_id` | `string` | no | Pickup branch. |
| `booking_ts` | `timestamp[us, tz=UTC]` | no | When the booking was made (UTC). |
| `start_ts` | `timestamp[us, tz=UTC]` | yes | Pickup time (UTC); null is defect R07. |
| `end_ts` | `timestamp[us, tz=UTC]` | yes | Return time (UTC); null is defect R07. |
| `status` | `string` | no | completed, cancelled or no_show. |
| `cancelled_ts` | `timestamp[us, tz=UTC]` | yes | Cancellation time; only for status=cancelled. |
| `price_total` | `decimal128(12, 2)` | yes | Booked amount in `currency`; null is defect R07. |
| `currency` | `string` | no | ISO code; anything but UAH is defect R05. |

## `tariff_versions_true` (truth)

Grain: one row per tariff version (SCD2) as planted. Natural key: `class_id`, `branch_id`, `version`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `version` | `int32` | no | 1-based version number within the segment. |
| `price_per_day` | `decimal128(12, 2)` | no | Tariff of this version. |
| `valid_from` | `date32[day]` | no | First day (inclusive). |
| `valid_to` | `date32[day]` | no | First day after the version (exclusive); 9999-12-31 if open. |
| `is_current` | `bool` | no | True for the last version. |

## `cost_versions_true` (truth)

Grain: one row per cost-rule version (SCD2) as planted. Natural key: `class_id`, `branch_id`, `version`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `version` | `int32` | no | 1-based version number within the segment. |
| `dpu_per_day` | `decimal128(12, 2)` | no | Depreciation per available vehicle-day. |
| `fixed_daily_overhead` | `decimal128(12, 2)` | no | Overhead per available vehicle-day. |
| `variable_cost_per_rental` | `decimal128(12, 2)` | no | Cost per rental. |
| `maintenance_pct` | `decimal128(7, 4)` | no | Maintenance share of revenue. |
| `valid_from` | `date32[day]` | no | First day (inclusive). |
| `valid_to` | `date32[day]` | no | First day after the version (exclusive); 9999-12-31 if open. |
| `is_current` | `bool` | no | True for the last version. |

## `fleet_versions_true` (truth)

Grain: one row per (vehicle, segment membership) interval (SCD2). Natural key: `vehicle_id`, `version`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `vehicle_id` | `int64` | no | Vehicle. |
| `version` | `int32` | no | 1-based version number within the vehicle. |
| `class_id` | `string` | no | Class during the interval. |
| `branch_id` | `string` | no | Branch during the interval. |
| `added_on` | `date32[day]` | no | Local date the vehicle joined the fleet. |
| `removed_on` | `date32[day]` | yes | Local date the vehicle left; null while in the fleet. |
| `valid_from` | `timestamp[us, tz=UTC]` | no | Interval start (UTC, inclusive). |
| `valid_to` | `timestamp[us, tz=UTC]` | no | Interval end (UTC, exclusive); 9999-12-31 if open. |
| `is_current` | `bool` | no | True for the last version. |

## `defects` (truth)

Grain: one row per injected defect row in the raw bookings extract. Natural key: `extract_seq`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `booking_id` | `int64` | no | booking_id of the defect row. |
| `extract_seq` | `int64` | no | extract_seq of the defect row. |
| `rule_code` | `string` | no | DQ rule the row must trip (R01..R07). |
| `description` | `string` | no | What was injected. |
| `source_booking_id` | `int64` | no | Clean booking the defect was derived from. |

## `expected_gold` (truth)

Grain: noise-free expectation per (month, class, branch) from fluid mode. Natural key: `period`, `class_id`, `branch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `period` | `date32[day]` | no | First day of the month (Europe/Kyiv). |
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `fleet_count` | `double` | no | Mean vehicles in the fleet during the month. |
| `available_days` | `double` | no | Expected in-service vehicle-days. |
| `rented_days` | `double` | no | Expected rented vehicle-days (prorated by day). |
| `requests` | `double` | no | Expected gross rental requests (pickup in month). |
| `bookings_count` | `double` | no | Expected completed bookings (pickup in month). |
| `cancelled_count` | `double` | no | Expected cancelled and no-show bookings. |
| `lost_demand` | `double` | no | Expected requests lost: no vehicle free. |
| `revenue` | `decimal128(12, 2)` | no | Expected recognized revenue (prorated by day). |
| `variable_costs` | `decimal128(12, 2)` | no | Per-rental cost plus maintenance share of revenue. |
| `fixed_costs` | `decimal128(12, 2)` | no | (dpu + overhead) x available vehicle-days. |
| `profit` | `decimal128(12, 2)` | no | revenue - variable_costs - fixed_costs (may be negative). |

# Pipeline tables

Pipeline schema version `1.1.0`, hash `394c652a91a25778`.

## DQ rules

Error rules are applied in the order R07, R10, R02, R05, R04, R06, R01, R03; a row is quarantined by the first rule it fails.

| Code | Name | Severity | Check |
|---|---|---|---|
| R01 | `duplicate_booking_id` | error | booking_id seen with a lower extract_seq among rows that pass every rule before it |
| R02 | `end_not_after_start` | error | end_ts <= start_ts |
| R03 | `vehicle_overlap` | error | overlaps an earlier-booked rental of the vehicle |
| R04 | `no_tariff_on_booking_date` | error | no tariff version on booking_date |
| R05 | `invalid_currency` | error | currency is not the single valid code |
| R06 | `vehicle_not_in_fleet` | error | vehicle not in the fleet at start_ts (completed: for the whole rental, in its segment) |
| R07 | `missing_mandatory_field` | error | a mandatory field is null |
| R08 | `price_off_tariff` | warning | price_total outside the tariff x days band |
| R09 | `negative_segment_margin` | alert | segment-month profit below zero |
| R10 | `negative_price` | error | price_total < 0 |

## `bronze_bookings` (bronze)

Grain: one row per booking version exported by the booking system, appended once per batch. Natural key: `extract_seq`. Not hashed: `_ingested_at`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `extract_seq` | `int64` | no | Monotone export watermark (gaps allowed). |
| `extract_ts` | `timestamp[us, tz=UTC]` | no | Export time (nightly batch after the pickup day). |
| `booking_id` | `int64` | no | Booking id; duplicates are defect R01. |
| `vehicle_id` | `int64` | yes | Vehicle; null is defect R07. |
| `class_id` | `string` | no | Vehicle class at pickup. |
| `branch_id` | `string` | no | Pickup branch. |
| `booking_ts` | `timestamp[us, tz=UTC]` | no | When the booking was made (UTC). |
| `start_ts` | `timestamp[us, tz=UTC]` | yes | Pickup time (UTC); null is defect R07. |
| `end_ts` | `timestamp[us, tz=UTC]` | yes | Return time (UTC); null is defect R07. |
| `status` | `string` | no | completed, cancelled or no_show. |
| `cancelled_ts` | `timestamp[us, tz=UTC]` | yes | Cancellation time; only for status=cancelled. |
| `price_total` | `decimal128(12, 2)` | yes | Booked amount in `currency`; null is defect R07. |
| `currency` | `string` | no | ISO code; anything but UAH is defect R05. |
| `_batch_id` | `string` | no | ETL batch that appended the row to bronze. |
| `_ingested_at` | `timestamp[us, tz=UTC]` | no | Wall-clock time of ingestion (not part of content hashes). |
| `_source_file` | `string` | no | Raw file the row came from, relative to the data dir. |
| `_row_hash` | `string` | no | SHA-256 of the source columns (idempotent appends). |

## `bronze_tariff_snapshots` (bronze)

Grain: one row per (day, class, branch): the full current tariff table, appended once per batch. Natural key: `snapshot_date`, `class_id`, `branch_id`. Not hashed: `_ingested_at`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `snapshot_date` | `date32[day]` | no | Date of the daily full snapshot (Europe/Kyiv). |
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `price_per_day` | `decimal128(12, 2)` | no | Tariff valid on snapshot_date. |
| `currency` | `string` | no | ISO currency code. |
| `_batch_id` | `string` | no | ETL batch that appended the row to bronze. |
| `_ingested_at` | `timestamp[us, tz=UTC]` | no | Wall-clock time of ingestion (not part of content hashes). |
| `_source_file` | `string` | no | Raw file the row came from, relative to the data dir. |
| `_row_hash` | `string` | no | SHA-256 of the source columns (idempotent appends). |

## `bronze_cost_rule_snapshots` (bronze)

Grain: one row per (day, class, branch): the full current cost-rule table, appended once per batch. Natural key: `snapshot_date`, `class_id`, `branch_id`. Not hashed: `_ingested_at`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `snapshot_date` | `date32[day]` | no | Date of the daily full snapshot (Europe/Kyiv). |
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `dpu_per_day` | `decimal128(12, 2)` | no | Depreciation per available vehicle-day (A-001). |
| `fixed_daily_overhead` | `decimal128(12, 2)` | no | Overhead per available vehicle-day. |
| `variable_cost_per_rental` | `decimal128(12, 2)` | no | Cost per rental (cleaning, admin). |
| `maintenance_pct` | `decimal128(7, 4)` | no | Maintenance as a share of rental revenue. |
| `_batch_id` | `string` | no | ETL batch that appended the row to bronze. |
| `_ingested_at` | `timestamp[us, tz=UTC]` | no | Wall-clock time of ingestion (not part of content hashes). |
| `_source_file` | `string` | no | Raw file the row came from, relative to the data dir. |
| `_row_hash` | `string` | no | SHA-256 of the source columns (idempotent appends). |

## `bronze_fleet_events` (bronze)

Grain: one row per fleet event, appended once per batch. Natural key: `event_id`. Not hashed: `_ingested_at`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `event_id` | `int64` | no | Event id, increasing in time. |
| `vehicle_id` | `int64` | no | Vehicle. |
| `event_ts` | `timestamp[us, tz=UTC]` | no | When the event took effect (UTC). |
| `event_type` | `string` | no | added, removed, transferred or reclassified. |
| `class_id` | `string` | no | Class after the event (last class for removed). |
| `branch_id` | `string` | no | Branch after the event (last branch for removed). |
| `_batch_id` | `string` | no | ETL batch that appended the row to bronze. |
| `_ingested_at` | `timestamp[us, tz=UTC]` | no | Wall-clock time of ingestion (not part of content hashes). |
| `_source_file` | `string` | no | Raw file the row came from, relative to the data dir. |
| `_row_hash` | `string` | no | SHA-256 of the source columns (idempotent appends). |

## `bronze_maintenance` (bronze)

Grain: one row per maintenance window, appended once per batch. Natural key: `vehicle_id`, `start_ts`. Not hashed: `_ingested_at`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `vehicle_id` | `int64` | no | Vehicle out of service. |
| `start_ts` | `timestamp[us, tz=UTC]` | no | Start of the window (UTC). |
| `end_ts` | `timestamp[us, tz=UTC]` | no | End of the window (UTC). |
| `_batch_id` | `string` | no | ETL batch that appended the row to bronze. |
| `_ingested_at` | `timestamp[us, tz=UTC]` | no | Wall-clock time of ingestion (not part of content hashes). |
| `_source_file` | `string` | no | Raw file the row came from, relative to the data dir. |
| `_row_hash` | `string` | no | SHA-256 of the source columns (idempotent appends). |

## `bronze_dim_class` (bronze)

Grain: one row per vehicle class, appended once per batch. Natural key: `class_id`. Not hashed: `_ingested_at`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `class_id` | `string` | no | Class code. |
| `class_name` | `string` | no | Display name. |
| `_batch_id` | `string` | no | ETL batch that appended the row to bronze. |
| `_ingested_at` | `timestamp[us, tz=UTC]` | no | Wall-clock time of ingestion (not part of content hashes). |
| `_source_file` | `string` | no | Raw file the row came from, relative to the data dir. |
| `_row_hash` | `string` | no | SHA-256 of the source columns (idempotent appends). |

## `bronze_dim_branch` (bronze)

Grain: one row per branch, appended once per batch. Natural key: `branch_id`. Not hashed: `_ingested_at`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `branch_id` | `string` | no | Branch code. |
| `branch_name` | `string` | no | Display name. |
| `city` | `string` | no | City. |
| `branch_type` | `string` | no | airport, city_center, station or suburban. |
| `price_factor` | `double` | no | Tariff multiplier of the branch type (assumed). |
| `demand_factor` | `double` | no | Demand multiplier of the branch type (assumed). |
| `_batch_id` | `string` | no | ETL batch that appended the row to bronze. |
| `_ingested_at` | `timestamp[us, tz=UTC]` | no | Wall-clock time of ingestion (not part of content hashes). |
| `_source_file` | `string` | no | Raw file the row came from, relative to the data dir. |
| `_row_hash` | `string` | no | SHA-256 of the source columns (idempotent appends). |

## `silver_bookings` (silver)

Grain: one row per accepted booking (bronze minus quarantine). Natural key: `booking_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `extract_seq` | `int64` | no | Monotone export watermark (gaps allowed). |
| `extract_ts` | `timestamp[us, tz=UTC]` | no | Export time (nightly batch after the pickup day). |
| `booking_id` | `int64` | no | Booking id; duplicates are defect R01. |
| `vehicle_id` | `int64` | no | Vehicle; null is defect R07. |
| `class_id` | `string` | no | Vehicle class at pickup. |
| `branch_id` | `string` | no | Pickup branch. |
| `booking_ts` | `timestamp[us, tz=UTC]` | no | When the booking was made (UTC). |
| `start_ts` | `timestamp[us, tz=UTC]` | no | Pickup time (UTC); null is defect R07. |
| `end_ts` | `timestamp[us, tz=UTC]` | no | Return time (UTC); null is defect R07. |
| `status` | `string` | no | completed, cancelled or no_show. |
| `cancelled_ts` | `timestamp[us, tz=UTC]` | yes | Cancellation time; only for status=cancelled. |
| `price_total` | `decimal128(12, 2)` | no | Booked amount in `currency`; null is defect R07. |
| `currency` | `string` | no | ISO code; anything but UAH is defect R05. |
| `booking_date` | `date32[day]` | no | Local date (Europe/Kyiv) of booking_ts; PIT join key. |
| `pickup_date` | `date32[day]` | no | Local date (Europe/Kyiv) of start_ts. |
| `billing_days` | `int32` | no | Rental days billed: round((end - start) / 24 h). |
| `dq_warning` | `string` | yes | R08 if the price is outside the tariff band. |
| `_batch_id` | `string` | no | Bronze batch of the row. |

## `dim_tariffs` (silver)

Grain: one tariff version (SCD2, from snapshots). Natural key: `class_id`, `branch_id`, `version`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `version` | `int32` | no | 1-based version number within the segment. |
| `price_per_day` | `decimal128(12, 2)` | no | Tariff of this version. |
| `valid_from` | `date32[day]` | no | First day (inclusive). |
| `valid_to` | `date32[day]` | no | First day after the version (exclusive); 9999-12-31 if open. |
| `is_current` | `bool` | no | True for the last version. |

## `dim_cost_rules` (silver)

Grain: one cost-rule version (SCD2, snapshots). Natural key: `class_id`, `branch_id`, `version`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `version` | `int32` | no | 1-based version number within the segment. |
| `dpu_per_day` | `decimal128(12, 2)` | no | Depreciation per available vehicle-day. |
| `fixed_daily_overhead` | `decimal128(12, 2)` | no | Overhead per available vehicle-day. |
| `variable_cost_per_rental` | `decimal128(12, 2)` | no | Cost per rental. |
| `maintenance_pct` | `decimal128(7, 4)` | no | Maintenance share of revenue. |
| `valid_from` | `date32[day]` | no | First day (inclusive). |
| `valid_to` | `date32[day]` | no | First day after the version (exclusive); 9999-12-31 if open. |
| `is_current` | `bool` | no | True for the last version. |

## `dim_fleet` (silver)

Grain: one vehicle membership interval (SCD2, events). Natural key: `vehicle_id`, `version`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `vehicle_id` | `int64` | no | Vehicle. |
| `version` | `int32` | no | 1-based version number within the vehicle. |
| `class_id` | `string` | no | Class during the interval. |
| `branch_id` | `string` | no | Branch during the interval. |
| `added_on` | `date32[day]` | no | Local date the vehicle joined the fleet. |
| `removed_on` | `date32[day]` | yes | Local date the vehicle left; null while in the fleet. |
| `valid_from` | `timestamp[us, tz=UTC]` | no | Interval start (UTC, inclusive). |
| `valid_to` | `timestamp[us, tz=UTC]` | no | Interval end (UTC, exclusive); 9999-12-31 if open. |
| `is_current` | `bool` | no | True for the last version. |

## `silver_maintenance` (silver)

Grain: one maintenance window (deduplicated). Natural key: `vehicle_id`, `start_ts`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `vehicle_id` | `int64` | no | Vehicle out of service. |
| `start_ts` | `timestamp[us, tz=UTC]` | no | Start of the window (UTC). |
| `end_ts` | `timestamp[us, tz=UTC]` | no | End of the window (UTC). |

## `vehicle_days` (silver)

Grain: one row per vehicle x local day x fleet version the vehicle was in the fleet. Natural key: `vehicle_id`, `date`, `fleet_version`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `vehicle_id` | `int64` | no | Vehicle. |
| `date` | `date32[day]` | no | Local calendar day (Europe/Kyiv). |
| `fleet_version` | `int32` | no | dim_fleet version covering this part of the day. |
| `class_id` | `string` | no | Class of the fleet version. |
| `branch_id` | `string` | no | Branch of the fleet version. |
| `day_hours` | `double` | no | Length of the local day: 23, 24 or 25 (DST). |
| `fleet_hours` | `double` | no | Hours of the day in the fleet under this version. |
| `maintenance_hours` | `double` | no | Of those, hours in maintenance. |
| `in_service` | `bool` | no | fleet_hours > maintenance_hours. |
| `available_days` | `double` | no | (fleet - maintenance hours) / day_hours. |
| `rented_hours` | `double` | no | Hours occupied by completed rentals. |
| `rented_days` | `double` | no | rented_hours / day_hours. |
| `pickups` | `int32` | no | Completed rentals starting on this vehicle-day. |
| `prorated_revenue` | `decimal128(12, 2)` | no | Revenue of completed rentals falling on this day. |

## `dim_date` (gold)

Grain: one local calendar day. Natural key: `date`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `date` | `date32[day]` | no | Local calendar day (Europe/Kyiv). |
| `period` | `date32[day]` | no | First day of the month. |
| `year` | `int32` | no | Calendar year. |
| `quarter` | `int32` | no | Quarter 1-4. |
| `month` | `int32` | no | Month 1-12. |
| `iso_year` | `int32` | no | ISO-8601 week-numbering year. |
| `iso_week` | `int32` | no | ISO-8601 week 1-53. |
| `day_of_week` | `int32` | no | ISO day of week, 1 = Monday. |
| `is_weekend` | `bool` | no | Saturday or Sunday. |
| `day_start_utc` | `timestamp[us, tz=UTC]` | no | Local midnight in UTC (inclusive). |
| `day_end_utc` | `timestamp[us, tz=UTC]` | no | Next local midnight in UTC (exclusive). |
| `day_hours` | `double` | no | 23, 24 or 25. |

## `dim_class` (gold)

Grain: one vehicle class. Natural key: `class_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `class_id` | `string` | no | Class code. |
| `class_name` | `string` | no | Display name. |

## `dim_branch` (gold)

Grain: one branch. Natural key: `branch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `branch_id` | `string` | no | Branch code. |
| `branch_name` | `string` | no | Display name. |
| `city` | `string` | no | City. |
| `branch_type` | `string` | no | airport, city_center, station or suburban. |
| `price_factor` | `double` | no | Tariff multiplier of the branch type (assumed). |
| `demand_factor` | `double` | no | Demand multiplier of the branch type (assumed). |

## `fact_bookings` (gold)

Grain: one accepted booking with its point-in-time tariff. Natural key: `booking_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `extract_seq` | `int64` | no | Monotone export watermark (gaps allowed). |
| `extract_ts` | `timestamp[us, tz=UTC]` | no | Export time (nightly batch after the pickup day). |
| `booking_id` | `int64` | no | Booking id; duplicates are defect R01. |
| `vehicle_id` | `int64` | no | Vehicle; null is defect R07. |
| `class_id` | `string` | no | Vehicle class at pickup. |
| `branch_id` | `string` | no | Pickup branch. |
| `booking_ts` | `timestamp[us, tz=UTC]` | no | When the booking was made (UTC). |
| `start_ts` | `timestamp[us, tz=UTC]` | no | Pickup time (UTC); null is defect R07. |
| `end_ts` | `timestamp[us, tz=UTC]` | no | Return time (UTC); null is defect R07. |
| `status` | `string` | no | completed, cancelled or no_show. |
| `cancelled_ts` | `timestamp[us, tz=UTC]` | yes | Cancellation time; only for status=cancelled. |
| `price_total` | `decimal128(12, 2)` | no | Booked amount in `currency`; null is defect R07. |
| `currency` | `string` | no | ISO code; anything but UAH is defect R05. |
| `booking_date` | `date32[day]` | no | Local date (Europe/Kyiv) of booking_ts; PIT join key. |
| `pickup_date` | `date32[day]` | no | Local date (Europe/Kyiv) of start_ts. |
| `billing_days` | `int32` | no | Rental days billed: round((end - start) / 24 h). |
| `dq_warning` | `string` | yes | R08 if the price is outside the tariff band. |
| `_batch_id` | `string` | no | Bronze batch of the row. |
| `tariff_version` | `int32` | no | dim_tariffs version valid on booking_date (PIT). |
| `tariff_price_per_day` | `decimal128(12, 2)` | no | Price per day of that version. |

## `gold_kpi_daily` (gold)

Grain: one (local day, class, branch) with fleet or bookings. Natural key: `date`, `class_id`, `branch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `date` | `date32[day]` | no | Local calendar day. |
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `fleet_count` | `double` | no | Vehicles in the fleet (mean over the days). |
| `available_days` | `double` | no | In-service vehicle-days (A). |
| `rented_days` | `double` | no | Rented vehicle-days, prorated by day. |
| `bookings_count` | `int64` | no | Completed bookings with pickup in the period. |
| `cancelled_count` | `int64` | no | Cancelled and no-show bookings, pickup in period. |
| `revenue` | `decimal128(12, 2)` | no | Recognized revenue, prorated by day. |
| `variable_costs` | `decimal128(12, 2)` | no | Per-rental cost on pickup day + maintenance % x revenue. |
| `fixed_costs` | `decimal128(12, 2)` | no | (dpu + overhead) x available vehicle-days. |
| `profit` | `decimal128(12, 2)` | no | revenue - variable_costs - fixed_costs (may be negative). |

## `gold_kpi_agg` (gold)

Grain: one (month, class, branch); complete months up to the data as-of date only. Natural key: `period`, `class_id`, `branch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `period` | `date32[day]` | no | First day of the month (Europe/Kyiv). |
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `fleet_count` | `double` | no | Vehicles in the fleet (mean over the days). |
| `available_days` | `double` | no | In-service vehicle-days (A). |
| `rented_days` | `double` | no | Rented vehicle-days, prorated by day. |
| `bookings_count` | `int64` | no | Completed bookings with pickup in the period. |
| `cancelled_count` | `int64` | no | Cancelled and no-show bookings, pickup in period. |
| `revenue` | `decimal128(12, 2)` | no | Recognized revenue, prorated by day. |
| `variable_costs` | `decimal128(12, 2)` | no | Per-rental cost on pickup day + maintenance % x revenue. |
| `fixed_costs` | `decimal128(12, 2)` | no | (dpu + overhead) x available vehicle-days. |
| `profit` | `decimal128(12, 2)` | no | revenue - variable_costs - fixed_costs (may be negative). |

## `etl_meta` (gold)

Grain: one fact about the published data (run id, as-of date, content hashes). Natural key: `key`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `key` | `string` | no | Name of the fact. |
| `value` | `string` | no | Value (JSON for structured values). |

## `quarantine_records` (dq)

Grain: one rejected source row. Natural key: `source_table`, `extract_seq`. Not hashed: `detected_at`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `batch_id` | `string` | no | Bronze batch of the rejected row. |
| `detected_batch_id` | `string` | no | Batch whose DQ run rejected it first. |
| `source_table` | `string` | no | Raw table of the row. |
| `extract_seq` | `int64` | no | Watermark of the row. |
| `booking_id` | `int64` | no | booking_id of the row. |
| `rule_code` | `string` | no | First error rule the row failed. |
| `rule_name` | `string` | no | Machine name of the rule. |
| `severity` | `string` | no | Always error. |
| `reason` | `string` | no | Human-readable reason with the offending values. |
| `raw_payload` | `string` | no | The source row as JSON (UTC timestamps). |
| `detected_at` | `timestamp[us, tz=UTC]` | no | Wall-clock time of the DQ run (not hashed). |

## `dq_warnings` (dq)

Grain: one accepted row flagged by a warning rule. Natural key: `source_table`, `extract_seq`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `batch_id` | `string` | no | Bronze batch of the row. |
| `source_table` | `string` | no | Raw table of the row. |
| `extract_seq` | `int64` | no | Watermark of the row. |
| `booking_id` | `int64` | no | booking_id of the row. |
| `rule_code` | `string` | no | Warning rule (R08). |
| `severity` | `string` | no | Always warning. |
| `reason` | `string` | no | Human-readable reason. |
| `expected_amount` | `decimal128(12, 2)` | no | tariff_price_per_day x billing_days. |
| `actual_amount` | `decimal128(12, 2)` | no | price_total. |
| `deviation` | `double` | no | actual / expected - 1. |

## `dq_alerts` (dq)

Grain: one segment-month with negative profit (business fact, not a data error). Natural key: `period`, `class_id`, `branch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `period` | `date32[day]` | no | Month. |
| `class_id` | `string` | no | Vehicle class. |
| `branch_id` | `string` | no | Branch. |
| `rule_code` | `string` | no | Alert rule (R09). |
| `severity` | `string` | no | Always alert. |
| `revenue` | `decimal128(12, 2)` | no | Revenue of the segment-month. |
| `profit` | `decimal128(12, 2)` | no | Profit of the segment-month (< 0). |
| `margin` | `double` | yes | profit / revenue; null if revenue is 0. |

## `dq_batch_summary` (dq)

Grain: one bronze batch of bookings, as judged by the latest DQ run. Natural key: `batch_id`.

| Column | Type | Nullable | Description |
|---|---|---|---|
| `batch_id` | `string` | no | Batch. |
| `rows_in` | `int64` | no | Booking rows the batch appended to bronze. |
| `rows_ok` | `int64` | no | Of those, accepted into silver. |
| `rows_warned` | `int64` | no | Of the accepted, flagged by a warning rule. |
| `rows_quarantined` | `int64` | no | Of those, quarantined. |
| `health_score` | `double` | yes | 1 - quarantined / rows_in; null if rows_in = 0. |
