-- Silver bookings: bronze rows that passed every error rule, with the PIT tariff (KB §3.10).

-- name: accepted
-- PIT join on booking_date (valid_from inclusive, valid_to exclusive). R04 guarantees a match.
CREATE OR REPLACE TEMP TABLE dq_accepted AS
SELECT c.*,
       CAST(timezone($tz, c.start_ts) AS DATE) AS pickup_date,
       CAST(greatest(1, round((epoch_us(c.end_ts) - epoch_us(c.start_ts)) / 86400000000.0))
            AS INTEGER) AS billing_days,
       t.version AS tariff_version,
       t.price_per_day AS tariff_price_per_day
FROM dq_candidates c
JOIN dim_tariffs t
  ON t.class_id = c.class_id AND t.branch_id = c.branch_id
 AND c.booking_date >= t.valid_from AND c.booking_date < t.valid_to;

-- name: silver_bookings
-- Silver tables are TEMP: they go to silver Parquet, not into analytic.duckdb.
CREATE OR REPLACE TEMP TABLE silver_bookings AS
SELECT a.extract_seq, a.extract_ts, a.booking_id, a.vehicle_id, a.class_id, a.branch_id,
       a.booking_ts, a.start_ts, a.end_ts, a.status, a.cancelled_ts, a.price_total, a.currency,
       a.booking_date, a.pickup_date, a.billing_days,
       w.rule_code AS dq_warning,
       a._batch_id
FROM dq_accepted a
LEFT JOIN dq_warnings w USING (extract_seq);

-- name: fact_bookings
CREATE OR REPLACE TABLE fact_bookings AS
SELECT s.*, a.tariff_version, a.tariff_price_per_day
FROM silver_bookings s JOIN dq_accepted a USING (extract_seq);

-- name: silver_maintenance
CREATE OR REPLACE TEMP TABLE silver_maintenance AS
SELECT DISTINCT vehicle_id, start_ts, end_ts FROM bronze_maintenance;

-- name: gold_dims
CREATE OR REPLACE TABLE dim_class AS
SELECT DISTINCT class_id, class_name FROM bronze_dim_class;
CREATE OR REPLACE TABLE dim_branch AS
SELECT DISTINCT branch_id, branch_name, city, branch_type, price_factor, demand_factor
FROM bronze_dim_branch;

-- name: dims_conflicts
-- A dimension key with two different rows means a malformed source.
SELECT 'dim_class' AS tbl, count(*) - count(DISTINCT class_id) AS n FROM dim_class
UNION ALL
SELECT 'dim_branch', count(*) - count(DISTINCT branch_id) FROM dim_branch;
