-- Spark version of sql/features/03_ring_features.sql: features for each group in
-- ring_input(ring_id, user_id). Rounding happens in Python, in the same code DuckDB uses.

WITH members AS (
    SELECT r.ring_id, s.*
    FROM (SELECT DISTINCT ring_id, user_id FROM ring_input) r
    JOIN account_state s ON s.user_id = r.user_id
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
    SELECT ring_id, COUNT(DISTINCT u, v) AS n_edges, SORT_ARRAY(COLLECT_SET(signal)) AS signals_present
    FROM links
    GROUP BY ring_id
),
member_windows AS (
    SELECT
        *,
        IF(device_id IS NULL, 0, COUNT(*) OVER (PARTITION BY ring_id, device_id))   AS same_device,
        IF(payment_id IS NULL, 0, COUNT(*) OVER (PARTITION BY ring_id, payment_id)) AS same_payment,
        TIMESTAMPDIFF(MICROSECOND,
                      LAG(signup_ts) OVER (PARTITION BY ring_id ORDER BY signup_ts, user_id),
                      signup_ts) / 1000000D / 3600D AS gap_hours,
        TIMESTAMPDIFF(MICROSECOND, signup_ts, claim_ts) / 1000000D / 3600D AS claim_hours
    FROM members
),
member_stats AS (
    SELECT
        ring_id,
        COUNT(*)                                            AS size,
        MAX(same_device)                                    AS top_device_accounts,
        MAX(same_payment)                                   AS top_payment_accounts,
        TIMESTAMPDIFF(MICROSECOND, MIN(signup_ts), MAX(signup_ts)) / 1000000D / 86400D AS signup_span_days,
        COALESCE(AVG(gap_hours), 0D)                        AS avg_gap_hours,
        AVG(claim_hours)                                    AS bonus_claim_velocity_hours,
        COUNT(claim_hours)                                  AS n_claims,
        AVG(CAST(sessions_after_claim = 0 AS INT)) FILTER (WHERE claim_ts IS NOT NULL) AS claim_then_dormant_frac,
        SUM(sessions_after_first_week)                      AS late_sessions
    FROM member_windows
    GROUP BY ring_id
),
order_stats AS (
    SELECT ring_id, COUNT(*) AS n_orders, AVG(value) AS mean_value, STDDEV_SAMP(value) AS std_value
    FROM (SELECT ring_id, EXPLODE(order_values) AS value FROM members)
    GROUP BY ring_id
)
SELECT
    m.*,
    COALESCE(l.n_edges, 0)                                  AS n_edges,
    COALESCE(l.signals_present, CAST(ARRAY() AS ARRAY<STRING>)) AS signals_present,
    COALESCE(o.n_orders, 0)                                 AS n_orders,
    IF(o.n_orders >= 2 AND o.mean_value > 0, o.std_value / o.mean_value, NULL) AS order_value_cv
FROM member_stats m
LEFT JOIN link_stats l ON l.ring_id = m.ring_id
LEFT JOIN order_stats o ON o.ring_id = m.ring_id
ORDER BY m.ring_id
