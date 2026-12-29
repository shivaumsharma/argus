-- Spark version of sql/features/01_account_state.sql: one row per account.

WITH accounts AS (
    SELECT user_id, event_ts AS signup_date, device_id, ip_address
    FROM events
    WHERE event_type = 'account_signup'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY event_ts DESC, event_id DESC) = 1
),
payments AS (
    SELECT user_id, payment_id
    FROM events
    WHERE event_type = 'payment_added'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY event_ts DESC, event_id DESC) = 1
),
session_times AS (
    SELECT
        user_id,
        event_ts,
        MIN(event_ts) FILTER (WHERE action_type = 'signup')         OVER by_user AS first_signup_ts,
        MIN(event_ts) FILTER (WHERE action_type = 'referral_claim') OVER by_user AS claim_ts
    FROM events
    WHERE event_type = 'session'
    WINDOW by_user AS (PARTITION BY user_id)
),
activity AS (
    SELECT
        a.user_id,
        -- the signup session has the exact time; the account row only has the date
        COALESCE(ANY_VALUE(s.first_signup_ts), ANY_VALUE(a.signup_date)) AS signup_ts,
        ANY_VALUE(s.claim_ts) AS claim_ts,
        COUNT(*) FILTER (
            WHERE s.event_ts > COALESCE(s.first_signup_ts, a.signup_date) + INTERVAL 7 DAY
        ) AS sessions_after_first_week,
        COUNT(*) FILTER (WHERE s.event_ts > s.claim_ts + INTERVAL 3 DAY) AS sessions_after_claim
    FROM accounts a
    LEFT JOIN session_times s ON s.user_id = a.user_id
    GROUP BY a.user_id
),
orders AS (
    SELECT
        user_id,
        TRANSFORM(SORT_ARRAY(COLLECT_LIST(STRUCT(event_id, order_value))), o -> o.order_value) AS order_values
    FROM events
    WHERE event_type = 'order_placed'
    GROUP BY user_id
)
SELECT
    a.user_id,
    a.device_id,
    p.payment_id,
    -- first three octets; anything that is not a dotted quad has no subnet
    NULLIF(REGEXP_EXTRACT(a.ip_address, r'^([^.]*\.[^.]*\.[^.]*)\.[^.]*$', 1), '') AS ip_subnet,
    t.signup_ts,
    t.claim_ts,
    t.sessions_after_first_week,
    t.sessions_after_claim,
    COALESCE(o.order_values, CAST(ARRAY() AS ARRAY<DOUBLE>)) AS order_values
FROM accounts a
JOIN activity t ON t.user_id = a.user_id
LEFT JOIN payments p ON p.user_id = a.user_id
LEFT JOIN orders o ON o.user_id = a.user_id
