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
| `lost_demand` | `double` | no | Expected requests lost to the capacity cap. |
| `revenue` | `decimal128(12, 2)` | no | Expected recognized revenue (prorated by day). |
| `variable_costs` | `decimal128(12, 2)` | no | Per-rental cost plus maintenance share of revenue. |
| `fixed_costs` | `decimal128(12, 2)` | no | (dpu + overhead) x available vehicle-days. |
| `profit` | `decimal128(12, 2)` | no | revenue - variable_costs - fixed_costs (may be negative). |
