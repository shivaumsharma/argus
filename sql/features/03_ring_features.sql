-- Features for each group in ring_input(ring_id, user_id).
-- Same definitions as backend/pipeline/features.py; tests check they agree
-- on every group in the frozen dataset. Rounding happens in Python.

WITH members AS (
    SELECT DISTINCT r.ring_id, s.*
    FROM ring_input r
    JOIN account_state s USING (user_id)
),
links AS (
    SELECT a.ring_id, a.user_id AS u, b.user_id AS v, 'shared_device' AS signal
    FROM members a JOIN members b
      ON a.ring_id = b.ring_id AND a.device_id = b.device_id AND a.user_id < b.user_id
    UNION ALL
    SELECT a.ring_id, a.user_id, b.user_id, 'shared_instrument'
    FROM members a JOIN members b
      ON a.ring_id = b.ring_id AND a.payment_id = b.payment_id AND a.user_id < b.user_id
    UNION ALL
    SELECT a.ring_id, a.user_id, b.user_id, 'ip_subnet_overlap'
    FROM members a JOIN members b
      ON a.ring_id = b.ring_id AND a.ip_subnet = b.ip_subnet AND a.user_id < b.user_id
    UNION ALL
    SELECT a.ring_id, LEAST(a.user_id, b.user_id), GREATEST(a.user_id, b.user_id), 'referral_link'
    FROM referral_links l
    JOIN members a ON a.user_id = l.referrer_id
    JOIN members b ON b.user_id = l.referred_id AND b.ring_id = a.ring_id
),
link_stats AS (
    SELECT ring_id, COUNT(DISTINCT (u, v)) AS n_edges, LIST_SORT(LIST(DISTINCT signal)) AS signals_present
    FROM links
    GROUP BY ring_id
),
member_windows AS (
    SELECT
        *,
        IF(device_id IS NULL, 0, COUNT(*) OVER (PARTITION BY ring_id, device_id))   AS same_device,
        IF(payment_id IS NULL, 0, COUNT(*) OVER (PARTITION BY ring_id, payment_id)) AS same_payment,
        EPOCH(signup_ts - LAG(signup_ts) OVER (PARTITION BY ring_id ORDER BY signup_ts, user_id)) / 3600.0
            AS gap_hours,
        EPOCH(claim_ts - signup_ts) / 3600.0 AS claim_hours
    FROM members
),
member_stats AS (
    SELECT
        ring_id,
        COUNT(*)                                            AS size,
        MAX(same_device)                                    AS top_device_accounts,
        MAX(same_payment)                                   AS top_payment_accounts,
        EPOCH(MAX(signup_ts) - MIN(signup_ts)) / 86400.0    AS signup_span_days,
        COALESCE(AVG(gap_hours), 0)                         AS avg_gap_hours,
        AVG(claim_hours)                                    AS bonus_claim_velocity_hours,
        COUNT(claim_hours)                                  AS n_claims,
        AVG((sessions_after_claim = 0)::INT) FILTER (WHERE claim_ts IS NOT NULL) AS claim_then_dormant_frac,
        SUM(sessions_after_first_week)                      AS late_sessions
    FROM member_windows
    GROUP BY ring_id
),
order_stats AS (
    SELECT ring_id, COUNT(*) AS n_orders, AVG(value) AS mean_value, STDDEV_SAMP(value) AS std_value
    FROM (SELECT ring_id, UNNEST(order_values) AS value FROM members)
    GROUP BY ring_id
)
SELECT
    m.*,
    COALESCE(l.n_edges, 0)          AS n_edges,
    COALESCE(l.signals_present, []) AS signals_present,
    COALESCE(o.n_orders, 0)         AS n_orders,
    IF(o.n_orders >= 2 AND o.mean_value > 0, o.std_value / o.mean_value, NULL) AS order_value_cv
FROM member_stats m
LEFT JOIN link_stats l USING (ring_id)
LEFT JOIN order_stats o USING (ring_id)
ORDER BY m.ring_id;
