-- IEEE-CIS fraud data in PostgreSQL: one row per transaction, plus the device/identity
-- record that exists for only some transactions.
-- The 339 anonymised V1-V339 columns are left out: their meaning is not published, so no
-- investigation question here can use them.
CREATE SCHEMA IF NOT EXISTS ieee_cis;
DROP TABLE IF EXISTS ieee_cis.identity;
DROP TABLE IF EXISTS ieee_cis.transactions;

CREATE TABLE ieee_cis.transactions (
    transaction_id  bigint NOT NULL,
    is_fraud        smallint NOT NULL CHECK (is_fraud IN (0, 1)),
    transaction_dt  integer NOT NULL,          -- seconds from an unpublished start point, not a date
    transaction_amt numeric(12, 3) NOT NULL,
    product_cd      text,
    card1 integer, card2 integer, card3 integer, card4 text, card5 integer, card6 text,
    addr1 integer, addr2 integer,
    dist1 double precision, dist2 double precision,
    p_emaildomain text, r_emaildomain text,    -- purchaser / recipient email domain
    c1 double precision, c2 double precision, c3 double precision, c4 double precision,
    c5 double precision, c6 double precision, c7 double precision, c8 double precision,
    c9 double precision, c10 double precision, c11 double precision, c12 double precision,
    c13 double precision, c14 double precision,
    d1 double precision, d2 double precision, d3 double precision, d4 double precision,
    d5 double precision, d6 double precision, d7 double precision, d8 double precision,
    d9 double precision, d10 double precision, d11 double precision, d12 double precision,
    d13 double precision, d14 double precision, d15 double precision,
    m1 text, m2 text, m3 text, m4 text, m5 text, m6 text, m7 text, m8 text, m9 text
);

-- No foreign key on purpose: whether every identity row has a transaction is one of the
-- data-quality questions, so the load must not hide the answer.
CREATE TABLE ieee_cis.identity (
    transaction_id bigint NOT NULL,
    id_01 double precision, id_02 double precision, id_03 double precision, id_04 double precision,
    id_05 double precision, id_06 double precision, id_07 double precision, id_08 double precision,
    id_09 double precision, id_10 double precision, id_11 double precision,
    id_12 text, id_13 double precision, id_14 double precision, id_15 text, id_16 text,
    id_17 double precision, id_18 double precision, id_19 double precision, id_20 double precision,
    id_21 double precision, id_22 double precision, id_23 text,
    id_24 double precision, id_25 double precision, id_26 double precision,
    id_27 text, id_28 text, id_29 text, id_30 text, id_31 text,
    id_32 double precision, id_33 text, id_34 text, id_35 text, id_36 text, id_37 text, id_38 text,
    device_type text, device_info text
);
