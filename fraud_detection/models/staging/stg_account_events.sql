-- =============================================================
-- STAGING: stg_account_events
-- Źródło:  fraud_detection.account_events
-- Cel:     Czyszczenie zdarzeń na kontach. Nie usuwa rekordów,
--          błędne oznacza flagą _is_valid.
-- =============================================================


{{ config(materialized = 'table') }}


with source as (
    SELECT * FROM {{source('fraud_detection', 'account_events')}}

),


cleaned as (
    SELECT
        TRIM(event_id)                      as event_id,
        TRIM(account_id)                    as account_id,
        event_ts,
        TRIM(UPPER(channel))           as channel,
        TRIM(UPPER(action))            as action,
        otp_status,
        caller_phone_match,
        NULLIF(destination_address, 'N/A')  as destination_address,
        
        ip_address,
        ip_country,
        device_id,
        device_model,
        scenario,
        uploaded_at
    FROM source
),

validated AS (
    SELECT
        *,
        CASE
            WHEN action = 'RUSH_CARD' AND destination_address IS NULL THEN FALSE
            ELSE TRUE
        END AS _is_valid,
        CASE
            WHEN action = 'RUSH_CARD' AND destination_address IS NULL
                THEN 'RUSH_CARD_MISSING_DESTINATION'
        END AS _validation_reason
    FROM cleaned
)

SELECT * FROM validated



