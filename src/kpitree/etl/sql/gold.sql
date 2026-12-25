-- Proration and gold (KB §3.9, §3.10, §4.1), in batches of vehicles (ADR-0023). The statements
-- named *_body are SELECTs over the vehicles $lo to $hi; the ETL wraps each as a TEMP TABLE, adds
-- its sums to vehicle_day_sums and goes on with the next batch. All tiers use the same path.
-- Day boundaries are local midnights in Europe/Kyiv expressed in UTC; days last 23, 24 or 25 h.

-- name: dim_date
CREATE OR REPLACE TABLE dim_date AS
WITH d AS (
  SELECT CAST(r AS DATE) AS date
  FROM range(CAST($first AS DATE), CAST($last AS DATE) + 1, INTERVAL 1 DAY) t(r)
), b AS (
  SELECT date,
         timezone($tz, CAST(date AS TIMESTAMP)) AS day_start_utc,
         timezone($tz, CAST(date + 1 AS TIMESTAMP)) AS day_end_utc
  FROM d
)
SELECT date,
       CAST(date_trunc('month', date) AS DATE) AS period,
       CAST(year(date) AS INTEGER) AS year,
       CAST(quarter(date) AS INTEGER) AS quarter,
       CAST(month(date) AS INTEGER) AS month,
       CAST(isoyear(date) AS INTEGER) AS iso_year,
       CAST(week(date) AS INTEGER) AS iso_week,
       CAST(isodow(date) AS INTEGER) AS day_of_week,
       isodow(date) >= 6 AS is_weekend,
       day_start_utc,
       day_end_utc,
       (epoch_us(day_end_utc) - epoch_us(day_start_utc)) / 3600000000.0 AS day_hours
FROM b;

-- name: completed_rentals
-- Sorted by vehicle, so that a batch reads only its own part of the table.
CREATE OR REPLACE TEMP TABLE completed_rentals AS
SELECT booking_id, vehicle_id, class_id, branch_id, start_ts, end_ts, price_total
FROM silver_bookings
WHERE status = 'completed'
ORDER BY vehicle_id, booking_id;

-- name: vehicle_batches
-- Contiguous ranges of vehicle_id with about $target rows each: vehicle-days plus rental-days.
-- Vehicles are weighted because their time in the fleet differs. A vehicle is never split, so
-- no rental, fleet version or vehicle-day is either.
WITH w AS (
  SELECT vehicle_id,
         date_diff('day', valid_from,
                   least(valid_to, (SELECT max(day_end_utc) FROM dim_date))) + 1 AS n
  FROM dim_fleet
  UNION ALL
  SELECT vehicle_id, date_diff('day', start_ts, end_ts) + 1 FROM completed_rentals
), v AS (
  SELECT vehicle_id, sum(greatest(n, 1)) AS n FROM w GROUP BY vehicle_id
), c AS (
  SELECT vehicle_id, (sum(n) OVER (ORDER BY vehicle_id) - n) // $target AS batch FROM v
)
SELECT min(vehicle_id) AS lo, max(vehicle_id) AS hi FROM c GROUP BY batch ORDER BY lo;

-- name: fleet_days_body
-- Each fleet version cut at local day boundaries: [lo, hi) is the part of the day it covers.
SELECT f.vehicle_id, f.version AS fleet_version, f.class_id, f.branch_id,
       d.date, d.day_hours,
       greatest(f.valid_from, d.day_start_utc) AS lo,
       least(f.valid_to, d.day_end_utc) AS hi
FROM dim_fleet f
JOIN dim_date d ON d.day_start_utc < f.valid_to AND d.day_end_utc > f.valid_from
WHERE f.vehicle_id BETWEEN $lo AND $hi;

-- name: maint_days_body
SELECT fd.vehicle_id, fd.date, fd.fleet_version,
       sum(epoch_us(least(m.end_ts, fd.hi)) - epoch_us(greatest(m.start_ts, fd.lo))) AS maint_us
FROM fleet_days fd
JOIN silver_maintenance m
  ON m.vehicle_id = fd.vehicle_id AND m.start_ts < fd.hi AND m.end_ts > fd.lo
WHERE m.vehicle_id BETWEEN $lo AND $hi
GROUP BY ALL;

-- name: rental_pieces_body
-- Completed rentals cut at local day boundaries. Revenue is split in proportion to the
-- duration of each piece, in integer cents by largest remainder (ties: earlier day first), so
-- the pieces of a booking add up to its price_total exactly. A piece belongs to the fleet
-- version that covers its start; a piece outside the fleet keeps the booked segment and
-- fleet_version 0 (the integrity check counts these).
WITH p AS (
  SELECT b.booking_id, b.vehicle_id, b.class_id, b.branch_id, d.date,
         greatest(b.start_ts, d.day_start_utc) AS lo,
         least(b.end_ts, d.day_end_utc) AS hi,
         CAST(b.price_total * 100 AS HUGEINT) AS cents,
         epoch_us(b.end_ts) - epoch_us(b.start_ts) AS total_us,
         b.start_ts >= d.day_start_utc AND b.start_ts < d.day_end_utc AS is_pickup
  FROM completed_rentals b
  JOIN dim_date d ON d.day_start_utc < b.end_ts AND d.day_end_utc > b.start_ts
  WHERE b.vehicle_id BETWEEN $lo AND $hi
), a AS (
  -- Split the absolute amount and restore the sign: integer // and % truncate toward zero,
  -- which would break the remainder step for a negative price.
  SELECT *,
         (abs(cents) * (epoch_us(hi) - epoch_us(lo))) // total_us AS base,
         (abs(cents) * (epoch_us(hi) - epoch_us(lo))) % total_us AS rem,
         epoch_us(hi) - epoch_us(lo) AS us
  FROM p
), r AS (
  SELECT *,
         abs(cents) - sum(base) OVER (PARTITION BY booking_id) AS short,
         row_number() OVER (PARTITION BY booking_id ORDER BY rem DESC, date) AS rk
  FROM a
)
SELECT r.booking_id, r.vehicle_id, r.date, r.us, r.total_us, r.is_pickup,
       CAST(sign(r.cents) * (r.base + CASE WHEN r.rk <= r.short THEN 1 ELSE 0 END) AS BIGINT)
         AS revenue_cents,
       coalesce(fd.fleet_version, 0) AS fleet_version,
       coalesce(fd.class_id, r.class_id) AS class_id,
       coalesce(fd.branch_id, r.branch_id) AS branch_id,
       r.class_id AS booked_class_id,
       r.branch_id AS booked_branch_id
FROM r
LEFT JOIN fleet_days fd
  ON fd.vehicle_id = r.vehicle_id AND fd.date = r.date AND r.lo >= fd.lo AND r.lo < fd.hi;

-- name: vehicle_days_body
WITH fd AS (
  SELECT vehicle_id, date, fleet_version, class_id, branch_id, day_hours,
         sum(epoch_us(hi) - epoch_us(lo)) AS fleet_us
  FROM fleet_days GROUP BY ALL
), rent AS (
  SELECT vehicle_id, date, fleet_version, class_id, branch_id,
         sum(us) AS rent_us,
         count(*) FILTER (WHERE is_pickup) AS pickups,
         sum(revenue_cents) AS cents
  FROM rental_pieces GROUP BY ALL
), j AS (
  SELECT coalesce(fd.vehicle_id, rent.vehicle_id) AS vehicle_id,
         coalesce(fd.date, rent.date) AS date,
         coalesce(fd.fleet_version, rent.fleet_version) AS fleet_version,
         coalesce(fd.class_id, rent.class_id) AS class_id,
         coalesce(fd.branch_id, rent.branch_id) AS branch_id,
         coalesce(fd.fleet_us, 0) AS fleet_us,
         coalesce(m.maint_us, 0) AS maint_us,
         coalesce(rent.rent_us, 0) AS rent_us,
         coalesce(rent.pickups, 0) AS pickups,
         coalesce(rent.cents, 0) AS cents
  FROM fd
  FULL OUTER JOIN rent USING (vehicle_id, date, fleet_version)
  LEFT JOIN maint_days m
    ON m.vehicle_id = coalesce(fd.vehicle_id, rent.vehicle_id)
   AND m.date = coalesce(fd.date, rent.date)
   AND m.fleet_version = coalesce(fd.fleet_version, rent.fleet_version)
)
SELECT j.vehicle_id,
       j.date,
       CAST(j.fleet_version AS INTEGER) AS fleet_version,
       j.class_id,
       j.branch_id,
       d.day_hours,
       j.fleet_us / 3600000000.0 AS fleet_hours,
       j.maint_us / 3600000000.0 AS maintenance_hours,
       j.fleet_us > j.maint_us AS in_service,
       greatest(j.fleet_us - j.maint_us, 0) / 3600000000.0 / d.day_hours AS available_days,
       j.rent_us / 3600000000.0 AS rented_hours,
       j.rent_us / 3600000000.0 / d.day_hours AS rented_days,
       CAST(j.pickups AS INTEGER) AS pickups,
       CAST(CAST(j.cents AS DECIMAL(18, 0)) * CAST(0.01 AS DECIMAL(3, 2)) AS DECIMAL(12, 2))
         AS prorated_revenue
FROM j JOIN dim_date d USING (date);

-- name: vehicle_day_sums_body
-- Float measures are summed as DECIMAL(38, 12): a parallel sum of doubles depends on the order
-- of the rows, and gold must have the same content hash on every rebuild (ADR-0006). Decimal
-- sums are exact, so the split into batches cannot change them either.
SELECT date, class_id, branch_id,
       sum(CAST(fleet_hours / day_hours AS DECIMAL(38, 12))) AS fleet_count,
       sum(CAST(available_days AS DECIMAL(38, 12))) AS available_days,
       sum(CAST(rented_days AS DECIMAL(38, 12))) AS rented_days,
       sum(prorated_revenue) AS revenue
FROM vehicle_days_batch
GROUP BY ALL;

-- name: merge_day_sums_body
-- Folded after every batch, so the running sums stay as small as gold itself.
SELECT date, class_id, branch_id,
       sum(fleet_count) AS fleet_count,
       sum(available_days) AS available_days,
       sum(rented_days) AS rented_days,
       sum(revenue) AS revenue
FROM (SELECT * FROM vehicle_day_sums UNION ALL SELECT * FROM batch_day_sums)
GROUP BY ALL;

-- name: batch_checks_body
-- The part of the integrity checks that needs the rows of a batch.
SELECT (SELECT count(DISTINCT booking_id) FROM rental_pieces) AS prorated_bookings,
       (SELECT count(*) FROM (
          SELECT booking_id FROM rental_pieces
          GROUP BY booking_id HAVING sum(us) <> min(total_us))) AS not_fully_prorated,
       (SELECT count(*) FROM rental_pieces WHERE fleet_version = 0) AS outside_fleet,
       (SELECT count(*) FROM rental_pieces
        WHERE class_id <> booked_class_id OR branch_id <> booked_branch_id) AS other_segment,
       (SELECT count(*) FROM vehicle_days_batch
        WHERE rented_hours > fleet_hours + 1e-9) AS exceeds_fleet_hours;

-- name: gold_kpi_daily
-- Costs use the cost-rule version valid on the day the cost occurs (A-003): the per-rental
-- cost on the pickup day, maintenance % on the day the revenue falls, fixed costs per
-- available vehicle-day. Rounded to cents per cell.
CREATE OR REPLACE TABLE gold_kpi_daily AS
WITH vd AS (
  SELECT date, class_id, branch_id,
         CAST(fleet_count AS DOUBLE) AS fleet_count,
         CAST(available_days AS DOUBLE) AS available_days,
         CAST(rented_days AS DOUBLE) AS rented_days,
         revenue
  FROM vehicle_day_sums
  WHERE date >= $first AND date <= $as_of
), bk AS (
  SELECT pickup_date AS date, class_id, branch_id,
         count(*) FILTER (WHERE status = 'completed') AS bookings_count,
         count(*) FILTER (WHERE status <> 'completed') AS cancelled_count
  FROM silver_bookings
  WHERE pickup_date >= $first AND pickup_date <= $as_of
  GROUP BY ALL
), cells AS (
  SELECT date, class_id, branch_id FROM vd
  UNION
  SELECT date, class_id, branch_id FROM bk
), j AS (
  SELECT c.date, c.class_id, c.branch_id,
         coalesce(vd.fleet_count, 0) AS fleet_count,
         coalesce(vd.available_days, 0) AS available_days,
         coalesce(vd.rented_days, 0) AS rented_days,
         coalesce(bk.bookings_count, 0) AS bookings_count,
         coalesce(bk.cancelled_count, 0) AS cancelled_count,
         CAST(coalesce(vd.revenue, 0) AS DECIMAL(12, 2)) AS revenue,
         cr.dpu_per_day, cr.fixed_daily_overhead, cr.variable_cost_per_rental, cr.maintenance_pct
  FROM cells c
  LEFT JOIN vd USING (date, class_id, branch_id)
  LEFT JOIN bk USING (date, class_id, branch_id)
  LEFT JOIN dim_cost_rules cr
    ON cr.class_id = c.class_id AND cr.branch_id = c.branch_id
   AND c.date >= cr.valid_from AND c.date < cr.valid_to
), m AS (
  SELECT *,
         CAST(bookings_count * variable_cost_per_rental
              + round(revenue * maintenance_pct, 2) AS DECIMAL(12, 2)) AS variable_costs,
         CAST(round(CAST(available_days AS DECIMAL(18, 6))
                    * (dpu_per_day + fixed_daily_overhead), 2) AS DECIMAL(12, 2)) AS fixed_costs
  FROM j
)
SELECT date, class_id, branch_id, fleet_count, available_days, rented_days,
       CAST(bookings_count AS BIGINT) AS bookings_count,
       CAST(cancelled_count AS BIGINT) AS cancelled_count,
       revenue, variable_costs, fixed_costs,
       CAST(revenue - variable_costs - fixed_costs AS DECIMAL(12, 2)) AS profit
FROM m;

-- name: gold_kpi_agg
-- Complete months only: the first day of data is on or before the 1st and the as-of date on
-- or after the last day, so a period is never compared at partial length.
CREATE OR REPLACE TABLE gold_kpi_agg AS
SELECT CAST(date_trunc('month', date) AS DATE) AS period,
       class_id, branch_id,
       CAST(sum(CAST(fleet_count AS DECIMAL(38, 12))) AS DOUBLE)
         / day(last_day(min(date))) AS fleet_count,
       CAST(sum(CAST(available_days AS DECIMAL(38, 12))) AS DOUBLE) AS available_days,
       CAST(sum(CAST(rented_days AS DECIMAL(38, 12))) AS DOUBLE) AS rented_days,
       CAST(sum(bookings_count) AS BIGINT) AS bookings_count,
       CAST(sum(cancelled_count) AS BIGINT) AS cancelled_count,
       CAST(sum(revenue) AS DECIMAL(12, 2)) AS revenue,
       CAST(sum(variable_costs) AS DECIMAL(12, 2)) AS variable_costs,
       CAST(sum(fixed_costs) AS DECIMAL(12, 2)) AS fixed_costs,
       CAST(sum(profit) AS DECIMAL(12, 2)) AS profit
FROM gold_kpi_daily
WHERE date_trunc('month', date) >= CAST($first AS DATE)
  AND last_day(date) <= CAST($as_of AS DATE)
GROUP BY ALL;

-- name: dq_alerts
CREATE OR REPLACE TABLE dq_alerts AS
SELECT period, class_id, branch_id,
       'R09' AS rule_code, 'alert' AS severity,
       revenue, profit,
       CASE WHEN revenue = 0 THEN NULL
            ELSE CAST(profit AS DOUBLE) / CAST(revenue AS DOUBLE) END AS margin
FROM gold_kpi_agg
WHERE profit < 0;

-- name: integrity
-- Checks that must all be zero before the database is published. gold_batch_checks has one row
-- per batch of vehicles.
SELECT 'revenue_not_reconciled_cents' AS check_name,
       CAST(abs((SELECT coalesce(sum(revenue), 0) FROM vehicle_day_sums)
                - (SELECT coalesce(sum(price_total), 0) FROM silver_bookings
                   WHERE status = 'completed')) * 100 AS BIGINT) AS n
UNION ALL
SELECT 'bookings_not_fully_prorated', sum(not_fully_prorated) FROM gold_batch_checks
UNION ALL
SELECT 'completed_without_pieces',
       (SELECT count(*) FROM silver_bookings WHERE status = 'completed')
       - (SELECT sum(prorated_bookings) FROM gold_batch_checks)
UNION ALL
SELECT 'pieces_outside_fleet', sum(outside_fleet) FROM gold_batch_checks
UNION ALL
SELECT 'booked_segment_differs_from_fleet', sum(other_segment) FROM gold_batch_checks
UNION ALL
SELECT 'cells_without_cost_rule', count(*) FROM gold_kpi_daily WHERE variable_costs IS NULL
UNION ALL
SELECT 'rented_exceeds_fleet_hours', sum(exceeds_fleet_hours) FROM gold_batch_checks
UNION ALL
SELECT 'duplicate_silver_booking_id', count(*) - count(DISTINCT booking_id) FROM silver_bookings
UNION ALL
SELECT 'gold_daily_revenue_differs_cents',
       CAST(abs((SELECT coalesce(sum(revenue), 0) FROM gold_kpi_daily)
                - (SELECT coalesce(sum(revenue), 0) FROM vehicle_day_sums
                   WHERE date >= $first AND date <= $as_of)) * 100 AS BIGINT);
