-- One row per referred account, pointing at the account that referred it. The first referral
-- wins. finished means the pointer already reached an account that nobody referred.

WITH parent AS (
    SELECT referred_id, referrer_id
    FROM referral_links
    QUALIFY ROW_NUMBER() OVER (PARTITION BY referred_id ORDER BY referral_ts, referral_id) = 1
)
SELECT
    p.referred_id            AS user_id,
    p.referrer_id            AS ancestor,
    CAST(1 AS BIGINT)        AS depth,
    up.referred_id IS NULL   AS finished
FROM parent p
LEFT JOIN parent up ON up.referred_id = p.referrer_id
