-- Q6. The 3 riskiest purchaser email domains in each product code (500+ payments there).
-- HAVING filters groups after counting them; the outer WHERE filters on the rank.
WITH by_domain AS (
    SELECT product_cd, p_emaildomain, count(*) AS payments, avg(is_fraud) AS fraud_rate
    FROM ieee_cis.transactions
    WHERE p_emaildomain IS NOT NULL
    GROUP BY product_cd, p_emaildomain
    HAVING count(*) >= 500
),
ranked AS (
    SELECT *, rank() OVER (PARTITION BY product_cd ORDER BY fraud_rate DESC) AS risk_rank
    FROM by_domain
)
SELECT product_cd, risk_rank, p_emaildomain, payments, round(100.0 * fraud_rate, 2) AS fraud_rate_pct
FROM ranked
WHERE risk_rank <= 3
ORDER BY product_cd, risk_rank, p_emaildomain;
