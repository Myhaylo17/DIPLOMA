-- Data quality queries over the DQ tables of analytic.duckdb (KB §3.11). Values are bound.

-- name: batches
SELECT batch_id, rows_in, rows_ok, rows_warned, rows_quarantined, health_score
FROM dq_batch_summary
ORDER BY batch_id;

-- name: quarantine_by_rule
SELECT rule_code, count(*) AS rows
FROM quarantine_records
WHERE CAST($batch_id AS VARCHAR) IS NULL OR batch_id = $batch_id
GROUP BY rule_code
ORDER BY rule_code;

-- name: warnings_by_rule
SELECT rule_code, count(*) AS rows
FROM dq_warnings
WHERE CAST($batch_id AS VARCHAR) IS NULL OR batch_id = $batch_id
GROUP BY rule_code
ORDER BY rule_code;

-- name: alerts
SELECT (SELECT count(*) FROM dq_alerts) AS alerts,
       (SELECT count(*) FROM gold_kpi_agg) AS cells;

-- name: quarantine_count
SELECT count(*)
FROM quarantine_records
WHERE (CAST($batch_id AS VARCHAR) IS NULL OR batch_id = $batch_id)
  AND (CAST($rule_code AS VARCHAR) IS NULL OR rule_code = $rule_code);

-- name: quarantine_page
SELECT batch_id, detected_batch_id, source_table, extract_seq, booking_id, rule_code, rule_name,
       severity, reason, raw_payload, detected_at
FROM quarantine_records
WHERE (CAST($batch_id AS VARCHAR) IS NULL OR batch_id = $batch_id)
  AND (CAST($rule_code AS VARCHAR) IS NULL OR rule_code = $rule_code)
ORDER BY extract_seq, source_table, booking_id
LIMIT $limit OFFSET $offset;
