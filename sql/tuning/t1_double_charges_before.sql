-- Slow version of Q8: for every payment, look for an earlier matching one.
SELECT count(*)                              AS suspected_repeats,
       coalesce(sum(p.transaction_amt), 0)   AS value,
       coalesce(sum(p.is_fraud), 0)          AS marked_fraud,
       round(100.0 * avg(p.is_fraud), 2)     AS fraud_rate_pct
FROM ieee_cis.transactions p
WHERE EXISTS (
    SELECT 1
    FROM ieee_cis.transactions earlier
    WHERE earlier.card1 = p.card1
      AND earlier.addr1 IS NOT DISTINCT FROM p.addr1
      AND earlier.product_cd = p.product_cd
      AND earlier.transaction_amt = p.transaction_amt
      AND (earlier.transaction_dt, earlier.transaction_id) < (p.transaction_dt, p.transaction_id)
      AND earlier.transaction_dt >= p.transaction_dt - 600
);
