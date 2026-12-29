-- Signup features for one cohort, used by the drift report.
-- Every column is known one day after signup. Slower ones (first order, chain size, later
-- engagement) are left out: the newest accounts have not had time, so they would always look odd.

SELECT
    payment_accounts_7d,
    device_accounts_7d,
    subnet_accounts_7d,
    referral_chain_depth,
    IF(claim_hours <= 24, claim_hours, NULL) AS first_day_claim_hours
FROM account_features
WHERE signup_ts > $start_ts AND signup_ts <= $end_ts;
