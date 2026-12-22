-- SCD Type 2 from source snapshots and events (ADR-0004, KB §3.9).
-- Versions are contiguous and non-overlapping per key: valid_from inclusive, valid_to exclusive,
-- the last version open-ended (9999-12-31) and is_current. A missing snapshot day keeps the
-- previous version (a source outage is not a price change).

-- name: dim_tariffs
CREATE OR REPLACE TABLE dim_tariffs AS
WITH snap AS (
  SELECT DISTINCT snapshot_date, class_id, branch_id, price_per_day
  FROM bronze_tariff_snapshots
), marked AS (
  SELECT *,
         lag(price_per_day) OVER (PARTITION BY class_id, branch_id ORDER BY snapshot_date) AS prev
  FROM snap
), starts AS (
  SELECT class_id, branch_id, snapshot_date AS valid_from, price_per_day
  FROM marked
  WHERE prev IS NULL OR prev <> price_per_day
)
SELECT class_id,
       branch_id,
       CAST(row_number() OVER k AS INTEGER) AS version,
       price_per_day,
       valid_from,
       coalesce(lead(valid_from) OVER k, DATE '9999-12-31') AS valid_to,
       lead(valid_from) OVER k IS NULL AS is_current
FROM starts
WINDOW k AS (PARTITION BY class_id, branch_id ORDER BY valid_from);

-- name: dim_cost_rules
CREATE OR REPLACE TABLE dim_cost_rules AS
WITH snap AS (
  SELECT DISTINCT snapshot_date, class_id, branch_id,
         dpu_per_day, fixed_daily_overhead, variable_cost_per_rental, maintenance_pct
  FROM bronze_cost_rule_snapshots
), marked AS (
  SELECT *,
         lag(struct_pack(dpu_per_day, fixed_daily_overhead, variable_cost_per_rental,
                         maintenance_pct))
           OVER (PARTITION BY class_id, branch_id ORDER BY snapshot_date) AS prev
  FROM snap
), starts AS (
  SELECT class_id, branch_id, snapshot_date AS valid_from,
         dpu_per_day, fixed_daily_overhead, variable_cost_per_rental, maintenance_pct
  FROM marked
  WHERE prev IS NULL
     OR prev IS DISTINCT FROM struct_pack(dpu_per_day, fixed_daily_overhead,
                                          variable_cost_per_rental, maintenance_pct)
)
SELECT class_id,
       branch_id,
       CAST(row_number() OVER k AS INTEGER) AS version,
       dpu_per_day,
       fixed_daily_overhead,
       variable_cost_per_rental,
       maintenance_pct,
       valid_from,
       coalesce(lead(valid_from) OVER k, DATE '9999-12-31') AS valid_to,
       lead(valid_from) OVER k IS NULL AS is_current
FROM starts
WINDOW k AS (PARTITION BY class_id, branch_id ORDER BY valid_from);

-- name: dim_fleet
-- One version per event that leaves the vehicle in the fleet (added, transferred,
-- reclassified); the next event of the vehicle (including removed) closes it.
CREATE OR REPLACE TABLE dim_fleet AS
WITH ev AS (
  SELECT *,
         lead(event_ts) OVER (PARTITION BY vehicle_id ORDER BY event_ts, event_id) AS next_ts
  FROM bronze_fleet_events
), veh AS (
  SELECT vehicle_id,
         CAST(timezone($tz, min(event_ts)) AS DATE) AS added_on,
         CAST(timezone($tz, max(event_ts) FILTER (WHERE event_type = 'removed')) AS DATE)
           AS removed_on
  FROM bronze_fleet_events
  GROUP BY vehicle_id
)
SELECT ev.vehicle_id,
       CAST(row_number() OVER (PARTITION BY ev.vehicle_id ORDER BY event_ts, event_id)
            AS INTEGER) AS version,
       class_id,
       branch_id,
       added_on,
       removed_on,
       event_ts AS valid_from,
       coalesce(next_ts, TIMESTAMPTZ '9999-12-31 00:00:00+00') AS valid_to,
       next_ts IS NULL AS is_current
FROM ev JOIN veh USING (vehicle_id)
WHERE event_type <> 'removed';

-- name: conflicting_snapshots
-- Two different rows for the same key and day: the source is malformed.
SELECT 'tariff' AS source, count(*) AS n FROM (
  SELECT snapshot_date, class_id, branch_id FROM bronze_tariff_snapshots
  GROUP BY ALL HAVING count(DISTINCT price_per_day) > 1)
UNION ALL
SELECT 'cost', count(*) FROM (
  SELECT snapshot_date, class_id, branch_id FROM bronze_cost_rule_snapshots
  GROUP BY ALL HAVING count(DISTINCT struct_pack(dpu_per_day, fixed_daily_overhead,
                                                 variable_cost_per_rental, maintenance_pct)) > 1);

-- name: scd2_violations
-- Invariants of every SCD2 table: contiguous, non-overlapping, exactly one current version,
-- versions numbered 1..n. Returns one row per (table, problem) with the number of keys.
WITH t AS (
  SELECT 'dim_tariffs' AS tbl, class_id || '/' || branch_id AS k, version, is_current,
         CAST(valid_from AS TIMESTAMP) AS vf, CAST(valid_to AS TIMESTAMP) AS vt
  FROM dim_tariffs
  UNION ALL
  SELECT 'dim_cost_rules', class_id || '/' || branch_id, version, is_current,
         CAST(valid_from AS TIMESTAMP), CAST(valid_to AS TIMESTAMP)
  FROM dim_cost_rules
), seq AS (
  SELECT *, lead(vf) OVER (PARTITION BY tbl, k ORDER BY version) AS next_vf,
         row_number() OVER (PARTITION BY tbl, k ORDER BY version) AS rn
  FROM t
)
SELECT tbl, 'gap_or_overlap' AS problem, count(*) AS n FROM seq
WHERE next_vf IS NOT NULL AND next_vf <> vt GROUP BY tbl
UNION ALL
SELECT tbl, 'empty_version', count(*) FROM seq WHERE vt <= vf GROUP BY tbl
UNION ALL
SELECT tbl, 'not_one_current', count(*) FROM (
  SELECT tbl, k FROM seq GROUP BY tbl, k
  HAVING count(*) FILTER (WHERE is_current) <> 1
     OR bool_or(is_current AND next_vf IS NOT NULL)) GROUP BY tbl
UNION ALL
SELECT tbl, 'bad_numbering', count(*) FROM seq WHERE version <> rn GROUP BY tbl;

-- name: fleet_violations
-- dim_fleet: versions of a vehicle never overlap and are non-empty.
WITH seq AS (
  SELECT *, lead(valid_from) OVER (PARTITION BY vehicle_id ORDER BY version) AS next_vf
  FROM dim_fleet
)
SELECT 'dim_fleet' AS tbl, 'overlap' AS problem, count(*) AS n FROM seq
WHERE next_vf IS NOT NULL AND next_vf < valid_to
UNION ALL
SELECT 'dim_fleet', 'empty_version', count(*) FROM seq WHERE valid_to <= valid_from;
