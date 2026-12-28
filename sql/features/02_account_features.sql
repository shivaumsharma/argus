-- Shared-device, shared-payment and referral-chain features for every account.
-- The *_7d columns only look back from each account's own signup, so they are
-- what the system would have known at that moment.

CREATE OR REPLACE TABLE account_features AS
WITH RECURSIVE
sharing AS (
    SELECT
        user_id,
        signup_ts,
        claim_ts,

        -- shared device
        IF(device_id IS NULL, 0, COUNT(*) OVER (PARTITION BY device_id)) AS device_accounts,
        IF(device_id IS NULL, 0, COUNT(*) OVER device_week)              AS device_accounts_7d,
        IF(device_id IS NULL, NULL, ROW_NUMBER() OVER device_order)      AS device_signup_rank,
        IF(device_id IS NULL, NULL,
           EPOCH(signup_ts - LAG(signup_ts) OVER device_order) / 3600.0) AS hours_since_device_signup,

        -- shared payment method
        IF(payment_id IS NULL, 0, COUNT(*) OVER (PARTITION BY payment_id)) AS payment_accounts,
        IF(payment_id IS NULL, 0, COUNT(*) OVER payment_week)              AS payment_accounts_7d,
        IF(payment_id IS NULL, NULL, ROW_NUMBER() OVER payment_order)      AS payment_signup_rank,

        -- shared network
        IF(ip_subnet IS NULL, 0, COUNT(*) OVER subnet_week) AS subnet_accounts_7d
    FROM account_state
    WINDOW
        device_order  AS (PARTITION BY device_id  ORDER BY signup_ts, user_id),
        payment_order AS (PARTITION BY payment_id ORDER BY signup_ts, user_id),
        device_week   AS (PARTITION BY device_id  ORDER BY signup_ts
                          RANGE BETWEEN INTERVAL 7 DAY PRECEDING AND CURRENT ROW),
        payment_week  AS (PARTITION BY payment_id ORDER BY signup_ts
                          RANGE BETWEEN INTERVAL 7 DAY PRECEDING AND CURRENT ROW),
        subnet_week   AS (PARTITION BY ip_subnet  ORDER BY signup_ts
                          RANGE BETWEEN INTERVAL 7 DAY PRECEDING AND CURRENT ROW)
),
-- the first referral wins, so each account has at most one parent
parent AS (
    SELECT referred_id, referrer_id
    FROM referral_links
    QUALIFY ROW_NUMBER() OVER (PARTITION BY referred_id ORDER BY referral_ts, referral_id) = 1
),
-- walk down from accounts nobody referred; a loop is never entered, so this always ends
chain AS (
    SELECT user_id, user_id AS chain_root, 0 AS chain_depth
    FROM account_state
    WHERE user_id NOT IN (SELECT referred_id FROM parent)
    UNION ALL
    SELECT p.referred_id, c.chain_root, c.chain_depth + 1
    FROM chain c
    JOIN parent p ON p.referrer_id = c.user_id
),
chain_stats AS (
    SELECT
        user_id,
        chain_root,
        chain_depth,
        COUNT(*)         OVER (PARTITION BY chain_root) AS chain_size,
        MAX(chain_depth) OVER (PARTITION BY chain_root) AS chain_max_depth
    FROM chain
),
made AS (
    SELECT referrer_id AS user_id, COUNT(*) AS referrals_made
    FROM referral_links
    GROUP BY referrer_id
)
SELECT
    s.user_id,
    s.signup_ts,
    s.device_accounts,
    s.device_accounts_7d,
    s.device_signup_rank,
    s.hours_since_device_signup,
    s.payment_accounts,
    s.payment_accounts_7d,
    s.payment_signup_rank,
    s.subnet_accounts_7d,
    c.chain_root                    AS referral_chain_root,
    c.chain_depth                   AS referral_chain_depth,
    c.chain_size                    AS referral_chain_size,
    c.chain_max_depth               AS referral_chain_max_depth,
    c.user_id IS NULL               AS in_referral_loop,
    COALESCE(m.referrals_made, 0)   AS referrals_made,
    EPOCH(s.claim_ts - s.signup_ts) / 3600.0 AS claim_hours
FROM sharing s
LEFT JOIN chain_stats c USING (user_id)
LEFT JOIN made m USING (user_id)
ORDER BY s.user_id;
