-- ETL of one flat booking file (profiles with an `ingest` section, ADR-0019).
-- {placeholders} are identifiers from the validated profile, quoted by ident(); every value is a
-- bound parameter. Working names start with an underscore: no source column and no segment can have
-- such a name (contracts/ingest.py), so they never collide.

-- name: src_rows
CREATE OR REPLACE TABLE src_rows AS
SELECT row_number() OVER () AS extract_seq,
       sha256(CAST(to_json(_source_row) AS VARCHAR)) AS _row_hash,
       _source_row.*
FROM src AS _source_row;

-- name: bronze
CREATE OR REPLACE TABLE {bronze} AS
SELECT extract_seq, {columns},
       $batch_id AS _batch_id,
       CAST($ingested_at AS TIMESTAMPTZ) AS _ingested_at,
       $source_file AS _source_file,
       _row_hash
FROM src_rows
ORDER BY extract_seq;

-- name: typed
CREATE OR REPLACE TABLE typed AS
SELECT extract_seq, {columns},
       {event_date} AS event_date,
       _units AS units,
       {unit_price} AS unit_price,
       _stated AS stated_value,
       {total} AS price_total,
       {cancelled} AS cancelled,  -- NULL: neither, for a rule to reject
       coalesce(extract_seq > _first, FALSE) AS _is_copy
FROM (SELECT *, {units} AS _units, {stated} AS _stated FROM src_rows)
LEFT JOIN (
    -- Only the rows that occur more than once: no sort of the whole file.
    SELECT _row_hash, min(extract_seq) AS _first FROM src_rows GROUP BY 1 HAVING count(*) > 1
) USING (_row_hash);

-- name: dq_hits
CREATE OR REPLACE TABLE dq_hits AS
SELECT extract_seq, _hit
FROM (SELECT extract_seq, {hit} AS _hit FROM typed)
WHERE _hit IS NOT NULL;

-- name: quarantine_records
CREATE OR REPLACE TABLE quarantine_records AS
SELECT $batch_id AS batch_id,
       $batch_id AS detected_batch_id,
       $source_table AS source_table,
       _t.extract_seq,
       _t.extract_seq AS booking_id,
       _h._hit.code AS rule_code,
       _h._hit.name AS rule_name,
       'error' AS severity,
       _h._hit.reason AS reason,
       CAST(to_json(struct_pack({payload})) AS VARCHAR) AS raw_payload,
       CAST($detected_at AS TIMESTAMPTZ) AS detected_at
FROM dq_hits AS _h
JOIN src_rows AS _t USING (extract_seq)
ORDER BY _t.extract_seq;

-- name: warning
SELECT extract_seq, {code} AS _rule_code, {reason} AS _reason
FROM typed ANTI JOIN dq_hits USING (extract_seq)
WHERE ({condition})

-- name: dq_warnings
CREATE OR REPLACE TABLE dq_warnings AS
SELECT $batch_id AS batch_id,
       $source_table AS source_table,
       extract_seq,
       extract_seq AS booking_id,
       _rule_code AS rule_code,
       'warning' AS severity,
       _reason AS reason
FROM ({union})
ORDER BY extract_seq, rule_code;

-- name: dq_warnings_empty
CREATE OR REPLACE TABLE dq_warnings (
    batch_id VARCHAR, source_table VARCHAR, extract_seq BIGINT, booking_id BIGINT,
    rule_code VARCHAR, severity VARCHAR, reason VARCHAR
);

-- name: dq_batch_summary
CREATE OR REPLACE TABLE dq_batch_summary AS
WITH n AS (
    SELECT (SELECT count(*) FROM typed) AS rows_in,
           (SELECT count(*) FROM quarantine_records) AS quarantined,
           (SELECT count(DISTINCT extract_seq) FROM dq_warnings) AS warned
)
SELECT $batch_id AS batch_id,
       CAST(rows_in AS BIGINT) AS rows_in,
       CAST(rows_in - quarantined AS BIGINT) AS rows_ok,
       CAST(warned AS BIGINT) AS rows_warned,
       CAST(quarantined AS BIGINT) AS rows_quarantined,
       CASE WHEN rows_in = 0 THEN NULL ELSE 1 - quarantined / rows_in END AS health_score
FROM n;

-- name: silver_bookings
CREATE OR REPLACE TABLE silver_bookings AS
SELECT extract_seq, {dims},
       event_date AS start_date,
       {booked} AS booked_date,
       units,
       unit_price,
       price_total,
       cancelled
FROM typed ANTI JOIN dq_hits USING (extract_seq)
ORDER BY extract_seq;

-- name: start_dates
SELECT min(start_date), max(start_date),
       bool_and(day(start_date) = 1) OR bool_and(start_date = last_day(start_date))
FROM silver_bookings;

-- name: covered_dates
-- Dates of all rows, also of the quarantined ones: a day whose only rows were rejected for their
-- amount is a day of the file. A rejected row may complete the first and the last month of the
-- accepted ones, and never adds a month.
SELECT min(event_date), max(event_date)
FROM typed
WHERE event_date >= date_trunc('month', CAST($first AS DATE))
  AND event_date <= last_day(CAST($last AS DATE))
  AND NOT ({implausible});

-- name: left_out_months
SELECT count(*), list(DISTINCT strftime(start_date, '%Y-%m') ORDER BY strftime(start_date, '%Y-%m'))
FROM silver_bookings
WHERE start_date < $start OR start_date >= $end;

-- name: rounded_rows
SELECT count(*)
FROM typed ANTI JOIN dq_hits USING (extract_seq)
WHERE price_total <> {exact};

-- name: gold_kpi_daily
CREATE OR REPLACE TABLE gold_kpi_daily AS
WITH stays AS (
    SELECT {dims}, start_date, unit_price, unnest(range(units)) AS _day_index
    FROM silver_bookings
    WHERE NOT cancelled
), nights AS (
    SELECT start_date + CAST(_day_index AS INTEGER) AS "date", {dims},
           count(*) AS units_sold,
           sum(unit_price) AS revenue
    FROM stays
    GROUP BY ALL
), starts AS (
    SELECT start_date AS "date", {dims},
           count(*) FILTER (WHERE NOT cancelled) AS bookings_count,
           count(*) FILTER (WHERE cancelled) AS cancelled_count
    FROM silver_bookings
    GROUP BY ALL
)
SELECT "date", {dims},
       CAST(coalesce(units_sold, 0) AS BIGINT) AS units_sold,
       CAST(coalesce(bookings_count, 0) AS BIGINT) AS bookings_count,
       CAST(coalesce(cancelled_count, 0) AS BIGINT) AS cancelled_count,
       CAST(coalesce(revenue, 0) AS DECIMAL(12, 2)) AS revenue
FROM nights
FULL JOIN starts USING ("date", {dims})
WHERE "date" <= $last
ORDER BY "date", {dims};

-- name: gold_kpi_daily_on_date
CREATE OR REPLACE TABLE gold_kpi_daily AS
SELECT start_date AS "date", {dims},
       CAST(coalesce(sum(units) FILTER (WHERE NOT cancelled), 0) AS BIGINT) AS units_sold,
       CAST(count(*) FILTER (WHERE NOT cancelled) AS BIGINT) AS bookings_count,
       CAST(count(*) FILTER (WHERE cancelled) AS BIGINT) AS cancelled_count,
       CAST(coalesce(sum(price_total) FILTER (WHERE NOT cancelled), 0) AS DECIMAL(12, 2))
         AS revenue
FROM silver_bookings
GROUP BY ALL
ORDER BY "date", {dims};

-- name: gold_kpi_agg
CREATE OR REPLACE TABLE gold_kpi_agg AS
SELECT CAST(date_trunc('month', "date") AS DATE) AS period, {dims},
       CAST(sum(units_sold) AS BIGINT) AS units_sold,
       CAST(sum(bookings_count) AS BIGINT) AS bookings_count,
       CAST(sum(cancelled_count) AS BIGINT) AS cancelled_count,
       CAST(sum(revenue) AS DECIMAL(12, 2)) AS revenue
FROM gold_kpi_daily
WHERE "date" >= $start AND "date" < $end
GROUP BY ALL
ORDER BY period, {dims};

-- name: dq_alerts
CREATE OR REPLACE TABLE dq_alerts AS SELECT * FROM dq_alerts_src;

-- name: publish_table
CREATE TABLE {published} AS {select};

-- name: etl_meta
CREATE OR REPLACE TABLE etl_meta AS SELECT key, value FROM etl_meta_src;

-- name: rows_by_rule
SELECT rule_code, count(*)
FROM (
    SELECT rule_code FROM quarantine_records
    UNION ALL
    SELECT rule_code FROM dq_warnings
)
GROUP BY rule_code
ORDER BY rule_code;
