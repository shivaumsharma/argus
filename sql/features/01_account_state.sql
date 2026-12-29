-- One row per account with the facts every later feature needs.
-- Rebuilt from raw events, so the order events arrive in does not matter.

CREATE OR REPLACE TABLE account_state AS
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
    LEFT JOIN session_times s USING (user_id)
    GROUP BY a.user_id
),
orders AS (
    SELECT user_id, LIST(order_value ORDER BY event_id) AS order_values
    FROM events
    WHERE event_type = 'order_placed'
    GROUP BY user_id
)
SELECT
    a.user_id,
    a.device_id,
    p.payment_id,
    -- first three octets; anything that is not a dotted quad has no subnet
    NULLIF(REGEXP_EXTRACT(a.ip_address, '^([^.]*\.[^.]*\.[^.]*)\.[^.]*$', 1), '') AS ip_subnet,
    t.signup_ts,
    t.claim_ts,
    t.sessions_after_first_week,
    t.sessions_after_claim,
    COALESCE(o.order_values, []) AS order_values
FROM accounts a
JOIN activity t USING (user_id)
LEFT JOIN payments p USING (user_id)
LEFT JOIN orders o USING (user_id)
ORDER BY a.user_id;

-- Referral links between two known accounts.
CREATE OR REPLACE TABLE referral_links AS
SELECT
    MIN(e.event_id) AS referral_id,
    e.referrer_id,
    e.user_id AS referred_id,
    MIN(e.event_ts) AS referral_ts
FROM events e
JOIN account_state referrer ON referrer.user_id = e.referrer_id
JOIN account_state referred ON referred.user_id = e.user_id
WHERE e.event_type = 'referral' AND e.referrer_id <> e.user_id
GROUP BY e.referrer_id, e.user_id
ORDER BY referral_id;
