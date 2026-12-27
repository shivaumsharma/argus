-- Q2. Which product code loses us the most?
-- sum(...) OVER () runs after GROUP BY, so it adds up the group totals into a grand total.
SELECT product_cd,
       count(*)                                                              AS payments,
       round(100.0 * avg(is_fraud), 2)                                       AS fraud_rate_pct,
       round(sum(transaction_amt) FILTER (WHERE is_fraud = 1), 0)            AS fraud_value,
       round(100.0 * sum(transaction_amt) FILTER (WHERE is_fraud = 1)
             / sum(sum(transaction_amt) FILTER (WHERE is_fraud = 1)) OVER (), 1) AS share_of_fraud_value_pct
FROM ieee_cis.transactions
GROUP BY product_cd
ORDER BY fraud_value DESC NULLS LAST;
