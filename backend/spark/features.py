"""Runs the feature SQL in backend/spark/sql/ over a view named events."""

from functools import cache
from pathlib import Path

from pyspark import StorageLevel
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

SQL_DIR = Path(__file__).resolve().parent / "sql"


@cache
def read_sql(name: str) -> str:
    return (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")


def build_referral_chain(spark: SparkSession) -> DataFrame:
    """Finds the start of every referral chain. DuckDB walks down one link at a time with a
    recursive query. Spark plans each step again, so here the reach doubles instead: a chain of
    1,000 links takes 10 rounds. Accounts in or below a referral loop never finish."""
    chain = spark.sql(read_sql("chain_start")).localCheckpoint()
    unfinished = chain.where("NOT finished").count()
    while unfinished:
        chain.createOrReplaceTempView("chain")
        chain = spark.sql(read_sql("chain_step")).localCheckpoint()
        before, unfinished = unfinished, chain.where("NOT finished").count()
        if unfinished == before:  # nothing at this distance means nothing further out: only loops are left
            break
    return chain


def build_account_features(spark: SparkSession, events: DataFrame) -> dict[str, DataFrame]:
    """Creates the views account_state, referral_links and account_features. The first two are
    kept in memory (or on disk when they do not fit), because every later step reads them."""
    events.createOrReplaceTempView("events")
    tables = {}
    for name in ("account_state", "referral_links"):
        tables[name] = spark.sql(read_sql(name)).persist(StorageLevel.MEMORY_AND_DISK)
        tables[name].createOrReplaceTempView(name)
    build_referral_chain(spark).createOrReplaceTempView("referral_chain")
    tables["account_features"] = spark.sql(read_sql("account_features"))
    tables["account_features"].createOrReplaceTempView("account_features")
    return tables


def build_ring_features(spark: SparkSession, ring_input: DataFrame) -> DataFrame:
    ring_input.createOrReplaceTempView("ring_input")
    return spark.sql(read_sql("ring_features"))


def write_tables(tables: dict[str, DataFrame], out_dir):
    """account_features is partitioned by signup date. The other tables are small."""
    out_dir = Path(out_dir)
    for name, df in tables.items():
        if name == "account_features":
            (df.withColumn("signup_date", F.to_date("signup_ts")).repartition("signup_date")
             .write.mode("overwrite").partitionBy("signup_date").parquet(str(out_dir / name)))
        else:
            df.write.mode("overwrite").parquet(str(out_dir / name))


def release(tables: dict[str, DataFrame]):
    for df in tables.values():
        df.unpersist()
