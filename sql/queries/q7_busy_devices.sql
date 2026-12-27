-- Q7. Which devices were used with 10+ different card1 values in a single day?
-- device_info is often a generic label such as an operating system, so a high count can be many
-- ordinary people on the same kind of device. That is why the fraud rate is shown beside it.
WITH device_days AS (
    SELECT i.device_info,
           t.transaction_dt / 86400  AS day_no,
           count(DISTINCT t.card1)   AS card1_values,
           count(*)                  AS payments,
           sum(t.is_fraud)           AS frauds
    FROM ieee_cis.transactions t
    JOIN ieee_cis.identity i ON i.transaction_id = t.transaction_id
    WHERE i.device_info IS NOT NULL
    GROUP BY i.device_info, t.transaction_dt / 86400
    HAVING count(DISTINCT t.card1) >= 10
)
SELECT device_info,
       count(*)                                        AS busy_days,
       max(card1_values)                               AS most_card1_values_in_a_day,
       sum(payments)                                   AS payments_on_those_days,
       round(100.0 * sum(frauds) / sum(payments), 2)   AS fraud_rate_pct
FROM device_days
GROUP BY device_info
ORDER BY fraud_rate_pct DESC, device_info
LIMIT 15;
