"""
Raw CSVs -> the same events the Kafka consumer stores, as Parquet partitioned by date.

The checks and reject reasons match parse_event() in backend/streaming/events.py. One rule is
stricter: a timestamp must look like 2026-03-01 or 2026-03-01 10:00:00, with no time zone.
"""

from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from ..streaming.events import COLUMNS

# What pandas reads as a missing value, so both pipelines see the same gaps.
MISSING = ["", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan", "1.#IND", "1.#QNAN", "<NA>",
           "N/A", "NA", "NULL", "NaN", "None", "n/a", "nan", "null"]
TIMESTAMP = r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?)?$"

# file, event type, id column, id prefix, CSV column -> event column
TABLES = [
    ("accounts.csv", "account_signup", "user_id", "acct:", {
        "user_id": "user_id", "signup_date": "event_ts", "device_fingerprint_id": "device_id",
        "ip_address_at_signup": "ip_address"}),
    ("payment_instruments.csv", "payment_added", "user_id", "pay:", {
        "user_id": "user_id", "instrument_first_seen_date": "event_ts", "instrument_hash": "payment_id"}),
    ("sessions.csv", "session", "session_id", "sess:", {
        "user_id": "user_id", "timestamp": "event_ts", "device_fingerprint_id": "device_id",
        "ip_address": "ip_address", "action_type": "action_type"}),
    ("orders.csv", "order_placed", "order_id", "order:", {
        "user_id": "user_id", "order_date": "event_ts", "order_value": "amount"}),
    ("referrals.csv", "referral", "referral_id", "ref:", {
        "referred_user_id": "user_id", "claim_date": "event_ts", "referrer_user_id": "referrer_id",
        "bonus_amount": "amount"}),
]
ACCOUNT_IDS = ("user_id", "referred_user_id", "referrer_user_id")


def _raw_events(spark: SparkSession, raw_dir: Path) -> DataFrame:
    """raw_dir holds the five CSVs, or many shard=NAME folders that each hold them. Every shard
    numbers its accounts from 1, so the shard name goes in front of its ids."""
    sharded = any(raw_dir.glob("shard=*"))
    frames = []
    for name, event_type, id_col, id_prefix, columns in TABLES:
        reader = spark.read.option("header", True).option("escape", '"').option("mode", "PERMISSIVE")
        if sharded:
            # listed here because Spark's own wildcards hang on Windows
            files = [str(p) for p in sorted(raw_dir.glob(f"shard=*/{name}"))]
            df = reader.option("basePath", str(raw_dir)).csv(files)
        else:
            df = reader.csv(str(raw_dir / name))
        ids = {id_col, *ACCOUNT_IDS}

        def cell(col):
            text = F.when(~F.col(col).isin(MISSING), F.col(col))
            return F.concat("shard", F.lit("-"), text) if sharded and col in ids else text  # missing stays missing

        out = {target: cell(source) for source, target in columns.items()}
        out["event_id"] = F.concat(F.lit(id_prefix), cell(id_col))
        out["event_type"] = F.lit(event_type)
        frames.append(df.select(*[
            out.get(c, F.lit(None)).cast("string").alias(c)
            for c in [c for c in COLUMNS if c != "order_value"] + ["amount"]]))
    events = frames[0]
    for frame in frames[1:]:
        events = events.unionByName(frame)
    return events


def read_events(spark: SparkSession, raw_dir) -> tuple[DataFrame, DataFrame]:
    """Returns (events, rejected). An event that appears twice is kept once."""
    raw = _raw_events(spark, Path(raw_dir))

    def blank(col):
        return F.col(col).isNull() | (F.trim(F.col(col)) == "")

    def is_type(*types):
        return F.col("event_type").isin(*types)

    number = F.expr("try_cast(amount AS DOUBLE)")
    checked = raw.withColumns({
        "ts": F.when(F.col("event_ts").rlike(TIMESTAMP), F.expr("try_cast(event_ts AS TIMESTAMP_NTZ)")),
        "number": F.when(~F.isnan(number) & (number >= 0) & (number < float("inf")), number),
    })
    reason = (
        F.when(blank("event_ts"), "missing event_ts")
        .when(F.col("ts").isNull(), "unparseable event_ts")
        .when(is_type("order_placed") & F.col("number").isNull(), "missing, negative or non-numeric order_value")
        .when(is_type("referral") & F.col("number").isNull(), "missing, negative or non-numeric bonus_amount")
        .when(blank("event_id"), "missing event_id")
        .when(blank("user_id"), "missing user_id")
        .when(is_type("payment_added") & blank("payment_id"), "missing payment_id")
        .when(is_type("session") & blank("action_type"), "missing action_type")
        .when(is_type("referral") & blank("referrer_id"), "missing referrer_id")
    )
    checked = checked.withColumn("reason", reason)
    rejected = checked.where("reason IS NOT NULL").select("reason", *raw.columns)

    def text(col):
        return F.when(~blank(col), F.col(col)).alias(col)

    events = checked.where("reason IS NULL").select(
        "event_id", "event_type", F.col("ts").alias("event_ts"), "user_id", text("device_id"), text("ip_address"),
        text("payment_id"), text("action_type"),
        F.when(is_type("order_placed"), F.col("number")).alias("order_value"), text("referrer_id"))
    events.createOrReplaceTempView("checked_events")
    events = spark.sql(f"""SELECT * FROM checked_events
        QUALIFY ROW_NUMBER() OVER (PARTITION BY event_id ORDER BY {', '.join(COLUMNS[2:])}) = 1""")
    return events, rejected


def write_events(events: DataFrame, path):
    (events.withColumn("event_date", F.to_date("event_ts")).repartition("event_date")
     .write.mode("overwrite").partitionBy("event_date").parquet(str(path)))
