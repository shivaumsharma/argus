-- Spark version of sql/features/02_account_features.sql: shared device, shared payment,
-- signup burst (the *_7d columns) and referral chain features for every account.

WITH
keyed AS (
    -- Accounts with no device would all land in one huge partition, so each gets its own key.
    SELECT
        user_id, signup_ts, claim_ts, device_id, payment_id, ip_subnet,
        IF(device_id IS NULL, user_id, NULL)  AS no_device,
        IF(payment_id IS NULL, user_id, NULL) AS no_payment,
        IF(ip_subnet IS NULL, user_id, NULL)  AS no_subnet
    FROM account_state
),
sharing AS (
    SELECT
        user_id,
        signup_ts,
        claim_ts,

        -- shared device
        IF(device_id IS NULL, 0, COUNT(*) OVER (PARTITION BY device_id, no_device)) AS device_accounts,
        IF(device_id IS NULL, 0, COUNT(*) OVER device_week)                         AS device_accounts_7d,
        IF(device_id IS NULL, NULL, ROW_NUMBER() OVER device_order)                 AS device_signup_rank,
        IF(device_id IS NULL, NULL,
           TIMESTAMPDIFF(MICROSECOND, LAG(signup_ts) OVER device_order, signup_ts) / 1000000D / 3600D
        ) AS hours_since_device_signup,

        -- shared payment method
        IF(payment_id IS NULL, 0, COUNT(*) OVER (PARTITION BY payment_id, no_payment)) AS payment_accounts,
        IF(payment_id IS NULL, 0, COUNT(*) OVER payment_week)                          AS payment_accounts_7d,
        IF(payment_id IS NULL, NULL, ROW_NUMBER() OVER payment_order)                  AS payment_signup_rank,

        -- shared network
        IF(ip_subnet IS NULL, 0, COUNT(*) OVER subnet_week) AS subnet_accounts_7d
    FROM keyed
    WINDOW
        device_order  AS (PARTITION BY device_id, no_device   ORDER BY signup_ts, user_id),
        payment_order AS (PARTITION BY payment_id, no_payment ORDER BY signup_ts, user_id),
        device_week   AS (PARTITION BY device_id, no_device   ORDER BY signup_ts
                          RANGE BETWEEN INTERVAL 7 DAY PRECEDING AND CURRENT ROW),
        payment_week  AS (PARTITION BY payment_id, no_payment ORDER BY signup_ts
                          RANGE BETWEEN INTERVAL 7 DAY PRECEDING AND CURRENT ROW),
        subnet_week   AS (PARTITION BY ip_subnet, no_subnet   ORDER BY signup_ts
                          RANGE BETWEEN INTERVAL 7 DAY PRECEDING AND CURRENT ROW)
),
-- referral_chain comes from build_referral_chain() in features.py
chain AS (
    SELECT user_id, ancestor AS chain_root, depth AS chain_depth
    FROM referral_chain
    WHERE finished
    UNION ALL
    SELECT s.user_id, s.user_id, 0   -- nobody referred this account
    FROM account_state s
    LEFT ANTI JOIN referral_chain c ON c.user_id = s.user_id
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
    TIMESTAMPDIFF(MICROSECOND, s.signup_ts, s.claim_ts) / 1000000D / 3600D AS claim_hours
FROM sharing s
LEFT JOIN chain_stats c ON c.user_id = s.user_id
LEFT JOIN made m ON m.user_id = s.user_id
