-- Rows and value held back by each error rule, over all batches (ADR-0022 F1). Values are bound.
-- The payload fields are JSON paths bound as parameters; {quantity} is built from the profile only.

-- name: blast_by_rule
WITH rejected AS (
  SELECT rule_code, CASE WHEN json_valid(raw_payload) THEN raw_payload END AS payload
  FROM quarantine_records
), typed AS (
  SELECT rule_code, {quantity} AS quantity,
         TRY_CAST(json_extract_string(payload, CAST($amount_path AS VARCHAR)) AS DECIMAL(18, 2))
           AS amount,
         CAST($currency_path AS VARCHAR) IS NULL OR coalesce(
           json_extract_string(payload, CAST($currency_path AS VARCHAR)) = $currency, FALSE
         ) AS same_currency,
         CAST($counted_path AS VARCHAR) IS NULL OR coalesce(
           list_contains(
             CAST($counted_values AS VARCHAR[]),
             trim(json_extract_string(payload, CAST($counted_path AS VARCHAR)))
           ), FALSE
         ) AS counted
  FROM rejected
), bucketed AS (
  SELECT *, CASE WHEN NOT same_currency THEN 'other_currency'
                 WHEN amount >= 0 AND quantity >= 0 THEN 'valued'
                 ELSE 'no_amount' END AS bucket
  FROM typed
)
SELECT rule_code,
       count(*) AS rows,
       count(*) FILTER (WHERE counted) AS rows_counted,
       count(*) FILTER (WHERE counted AND bucket = 'valued') AS rows_valued,
       sum(amount * quantity) FILTER (WHERE bucket = 'valued') AS carried,
       sum(amount * quantity) FILTER (WHERE counted AND bucket = 'valued') AS phantom
FROM bucketed
GROUP BY rule_code
ORDER BY rule_code;
