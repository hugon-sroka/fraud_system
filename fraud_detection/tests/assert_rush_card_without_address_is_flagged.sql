-- RUSH CARD without address must have _is_valid = FALSE
-- test return rows, which break this rule. 0 rows = PASS

SELECT event_id
FROM {{ ref('stg_account_events') }}
WHERE action = 'RUSH_CARD'
    and destination_address IS NULL
    and _is_valid = TRUE