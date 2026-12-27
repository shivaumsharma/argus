-- Q4. On which 5 days did the fraud rate jump furthest above its previous 7-day average?
-- The window stops at the row before the current one, so a spike is not averaged into its own
-- baseline. The baseline is total fraud over total payments, so busy days count for more.
-- RANGE counts calendar days, so a missing day cannot stretch the window past a week.
WITH daily AS (
    SELECT transaction_dt / 86400 AS day_no,
           count(*)               AS payments,
           sum(is_fraud)          AS frauds
    FROM ieee_cis.transactions
    GROUP BY 1
),
with_baseline AS (
    SELECT day_no, payments, frauds,
           sum(frauds)   OVER previous_week AS base_frauds,
           sum(payments) OVER previous_week AS base_payments,
           count(*)      OVER previous_week AS base_days
    FROM daily
    WINDOW previous_week AS (ORDER BY day_no RANGE BETWEEN 7 PRECEDING AND 1 PRECEDING)
)
SELECT day_no,
       payments,
       round(100.0 * frauds / payments, 2)                                              AS fraud_rate_pct,
       round(100.0 * base_frauds / base_payments, 2)                                    AS previous_7_day_rate_pct,
       round(100.0 * frauds / payments - 100.0 * base_frauds / base_payments, 2)        AS jump_points
FROM with_baseline
WHERE base_days = 7
ORDER BY 100.0 * frauds / payments - 100.0 * base_frauds / base_payments DESC, day_no
LIMIT 5;
