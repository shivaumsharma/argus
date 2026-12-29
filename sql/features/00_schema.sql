-- Tables the stream consumer writes to. One row per event, keyed by event_id,
-- so a message delivered twice is stored once.

CREATE TABLE IF NOT EXISTS events (
    event_id     VARCHAR PRIMARY KEY,
    event_type   VARCHAR NOT NULL,   -- account_signup | payment_added | session | order_placed | referral
    event_ts     TIMESTAMP NOT NULL,
    user_id      VARCHAR NOT NULL,
    device_id    VARCHAR,
    ip_address   VARCHAR,
    payment_id   VARCHAR,
    action_type  VARCHAR,
    order_value  DOUBLE,
    referrer_id  VARCHAR             -- on referral events: who referred user_id
);

-- Messages that failed validation. Kept with the reason, never dropped silently.
CREATE TABLE IF NOT EXISTS dead_letters (
    source       VARCHAR PRIMARY KEY, -- topic/partition/offset
    reason       VARCHAR NOT NULL,
    raw          VARCHAR
);

-- Offsets are saved in the same transaction as the events they cover.
CREATE TABLE IF NOT EXISTS stream_offsets (
    topic          VARCHAR,
    partition_id   INTEGER,
    next_offset    BIGINT NOT NULL,
    PRIMARY KEY (topic, partition_id)
);
