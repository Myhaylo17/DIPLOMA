-- DQ gate for bookings (KB §3.11). Each error rule selects (extract_seq, reason) from
-- dq_candidates: the bronze rows not yet rejected by an earlier rule in ERROR_RULE_ORDER.
-- The gate removes the hits from dq_candidates before the next rule runs.
-- Point-in-time lookups use the SCD2 tables derived by the ETL, never the ground truth.

-- name: candidates
CREATE OR REPLACE TEMP TABLE dq_candidates AS
SELECT *,
       CAST(timezone($tz, booking_ts) AS DATE) AS booking_date
FROM bronze_bookings;

-- name: r07
-- Mandatory fields that the raw contract allows to be null.
SELECT extract_seq,
       'null in: ' || concat_ws(', ',
         CASE WHEN vehicle_id IS NULL THEN 'vehicle_id' END,
         CASE WHEN start_ts IS NULL THEN 'start_ts' END,
         CASE WHEN end_ts IS NULL THEN 'end_ts' END,
         CASE WHEN price_total IS NULL THEN 'price_total' END) AS reason
FROM dq_candidates
WHERE vehicle_id IS NULL OR start_ts IS NULL OR end_ts IS NULL OR price_total IS NULL;

-- name: r10
-- An amount below zero. Zero is allowed: a free rental is possible.
SELECT extract_seq,
       'price_total ' || price_total || ' is negative' AS reason
FROM dq_candidates
WHERE price_total < 0;

-- name: r01
-- A later copy of a booking_id; the row with the lowest extract_seq is kept. It runs after the
-- row-local rules, so the first copy is the first valid one.
SELECT extract_seq,
       'booking_id ' || booking_id || ' first seen at extract_seq ' || first_seq AS reason
FROM (
  SELECT extract_seq, booking_id,
         min(extract_seq) OVER (PARTITION BY booking_id) AS first_seq
  FROM dq_candidates
)
WHERE extract_seq > first_seq;

-- name: r02
SELECT extract_seq,
       'end_ts ' || end_ts || ' <= start_ts ' || start_ts AS reason
FROM dq_candidates
WHERE end_ts <= start_ts;

-- name: r05
SELECT extract_seq,
       'currency ' || coalesce(currency, 'NULL') || ' is not ' || $currency AS reason
FROM dq_candidates
WHERE currency IS DISTINCT FROM $currency;

-- name: r04
-- No tariff version of the booked segment is valid on booking_date (PIT join).
SELECT c.extract_seq,
       'no tariff for ' || c.class_id || '/' || c.branch_id || ' on ' || c.booking_date AS reason
FROM dq_candidates c
WHERE NOT EXISTS (
  SELECT 1 FROM dim_tariffs t
  WHERE t.class_id = c.class_id AND t.branch_id = c.branch_id
    AND c.booking_date >= t.valid_from AND c.booking_date < t.valid_to
);

-- name: r06
-- The vehicle must be in the fleet at pickup. A completed rental must also stay inside that one
-- fleet version (no removal or transfer before end_ts) and be booked in the vehicle's segment,
-- so that every rented hour has a fleet row to belong to. Cancelled and no-show rows occupy
-- nothing (A-004), so for them the pickup time is enough.
SELECT c.extract_seq,
       CASE WHEN NOT EXISTS (
              SELECT 1 FROM dim_fleet f
              WHERE f.vehicle_id = c.vehicle_id
                AND c.start_ts >= f.valid_from AND c.start_ts < f.valid_to)
            THEN 'vehicle ' || c.vehicle_id || ' not in the fleet at ' || c.start_ts
            ELSE 'rental of vehicle ' || c.vehicle_id || ' leaves its fleet version before '
                 || c.end_ts || ' or is booked outside its segment'
       END AS reason
FROM dq_candidates c
WHERE NOT EXISTS (
  SELECT 1 FROM dim_fleet f
  WHERE f.vehicle_id = c.vehicle_id
    AND c.start_ts >= f.valid_from AND c.start_ts < f.valid_to
    AND (c.status <> 'completed'
         OR (c.end_ts <= f.valid_to
             AND f.class_id = c.class_id AND f.branch_id = c.branch_id))
);

-- name: r03
-- Completed rentals of the same vehicle overlap: the later-booked one is rejected
-- (tie on booking_ts: the higher booking_id). Cancelled and no-show rows occupy nothing (A-004).
SELECT c.extract_seq,
       'overlaps booking ' || min(o.booking_id) || ' on vehicle ' || c.vehicle_id AS reason
FROM dq_candidates c
JOIN dq_candidates o
  ON o.vehicle_id = c.vehicle_id
 AND o.booking_id <> c.booking_id
 AND o.start_ts < c.end_ts
 AND o.end_ts > c.start_ts
WHERE c.status = 'completed' AND o.status = 'completed'
  AND (o.booking_ts < c.booking_ts
       OR (o.booking_ts = c.booking_ts AND o.booking_id < c.booking_id))
GROUP BY c.extract_seq, c.vehicle_id;

-- name: r08
-- Warning: price_total outside [tariff x days x (1 - max_discount) - tol,
-- tariff x days x (1 + max_markup) + tol]. Runs on accepted rows; the row stays in silver.
SELECT extract_seq,
       booking_id,
       _batch_id AS batch_id,
       'price ' || price_total || ' vs tariff ' || tariff_price_per_day || ' x '
         || billing_days || ' days = ' || expected AS reason,
       expected AS expected_amount,
       price_total AS actual_amount,
       CAST(price_total AS DOUBLE) / CAST(expected AS DOUBLE) - 1 AS deviation
FROM (
  SELECT b.*, CAST(b.tariff_price_per_day * b.billing_days AS DECIMAL(12, 2)) AS expected
  FROM dq_accepted b
)
WHERE price_total < expected * (1 - $max_discount) - $tolerance
   OR price_total > expected * (1 + $max_markup) + $tolerance;
