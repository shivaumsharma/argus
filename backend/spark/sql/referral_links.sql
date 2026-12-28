-- Spark version of referral_links in sql/features/01_account_state.sql:
-- referral links between two known accounts.

SELECT
    MIN(e.event_id) AS referral_id,
    e.referrer_id,
    e.user_id AS referred_id,
    MIN(e.event_ts) AS referral_ts
FROM events e
LEFT SEMI JOIN account_state referrer ON referrer.user_id = e.referrer_id
LEFT SEMI JOIN account_state referred ON referred.user_id = e.user_id
WHERE e.event_type = 'referral' AND e.referrer_id <> e.user_id
GROUP BY e.referrer_id, e.user_id
