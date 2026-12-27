-- Q5. Are rapid repeat payments riskier?
-- LAG reads the previous payment on the same card1 value without joining the table to itself.
-- transaction_id breaks ties when two payments share the same second.
WITH gaps AS (
    SELECT is_fraud,
           transaction_dt - lag(transaction_dt) OVER (PARTITION BY card1
                                                      ORDER BY transaction_dt, transaction_id) AS seconds_since_last
    FROM ieee_cis.transactions
)
SELECT CASE WHEN seconds_since_last <= 60 THEN 'within 60 seconds'
            WHEN seconds_since_last IS NULL THEN 'first payment seen on this card1'
            ELSE 'later than 60 seconds' END AS timing,
       count(*)                              AS payments,
       round(100.0 * avg(is_fraud), 2)       AS fraud_rate_pct
FROM gaps
GROUP BY 1
ORDER BY fraud_rate_pct DESC;
