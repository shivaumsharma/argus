-- Q8. Which payments look like accidental double charges?
-- A payment counts when an earlier one has the same card1, addr1, product and amount and came at
-- most 10 minutes before it. PARTITION BY puts missing addr1 values in one group, which "=" would not.
WITH matched AS (
    SELECT transaction_amt, is_fraud,
           transaction_dt - lag(transaction_dt) OVER (
               PARTITION BY card1, addr1, product_cd, transaction_amt
               ORDER BY transaction_dt, transaction_id) AS seconds_since_same_charge
    FROM ieee_cis.transactions
)
SELECT count(*)                              AS suspected_repeats,
       coalesce(sum(transaction_amt), 0)     AS value,
       coalesce(sum(is_fraud), 0)            AS marked_fraud,
       round(100.0 * avg(is_fraud), 2)       AS fraud_rate_pct
FROM matched
WHERE seconds_since_same_charge <= 600;
