-- Index for Q5. It stores payments already in (card1, time) order, so the window needs no sort,
-- and INCLUDE carries is_fraud so the table itself is not read.
CREATE INDEX transactions_card1_time_idx
    ON ieee_cis.transactions (card1, transaction_dt, transaction_id) INCLUDE (is_fraud);
