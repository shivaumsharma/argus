-- Q1. Can I trust this load?
-- One row per check, so the whole answer reads top to bottom.
-- An anti-join (NOT EXISTS) finds identity rows whose transaction is missing.
WITH gaps AS (
    SELECT count(*)                          AS total,
           count(*) - count(card2)           AS card2,
           count(*) - count(addr1)           AS addr1,
           count(*) - count(p_emaildomain)   AS p_emaildomain,
           count(*) - count(d1)              AS d1
    FROM ieee_cis.transactions
),
repeats AS (
    SELECT transaction_id
    FROM ieee_cis.transactions
    GROUP BY transaction_id
    HAVING count(*) > 1
)
SELECT 1 AS check_no, 'transactions: rows' AS check_name, total::numeric AS value FROM gaps
UNION ALL SELECT 2, 'identity: rows', count(*) FROM ieee_cis.identity
UNION ALL SELECT 3, 'transactions: IDs that appear more than once', count(*) FROM repeats
UNION ALL SELECT 4, 'identity: rows with no matching transaction', count(*)
          FROM ieee_cis.identity i
          WHERE NOT EXISTS (SELECT 1 FROM ieee_cis.transactions t WHERE t.transaction_id = i.transaction_id)
UNION ALL SELECT 5, 'card2: % missing', round(100.0 * card2 / nullif(total, 0), 2) FROM gaps
UNION ALL SELECT 6, 'addr1: % missing', round(100.0 * addr1 / nullif(total, 0), 2) FROM gaps
UNION ALL SELECT 7, 'p_emaildomain: % missing', round(100.0 * p_emaildomain / nullif(total, 0), 2) FROM gaps
UNION ALL SELECT 8, 'd1: % missing', round(100.0 * d1 / nullif(total, 0), 2) FROM gaps
ORDER BY check_no;
