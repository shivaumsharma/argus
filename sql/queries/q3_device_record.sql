-- Q3. Is fraud more common when we have a device record?
-- LEFT JOIN keeps payments with no identity row; an inner join would silently drop them and
-- leave nothing to compare with.
SELECT t.product_cd,
       (i.transaction_id IS NOT NULL)      AS has_device_record,
       count(*)                            AS payments,
       round(100.0 * avg(t.is_fraud), 2)   AS fraud_rate_pct
FROM ieee_cis.transactions t
LEFT JOIN ieee_cis.identity i ON i.transaction_id = t.transaction_id
GROUP BY t.product_cd, (i.transaction_id IS NOT NULL)
ORDER BY t.product_cd, has_device_record;
