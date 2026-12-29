"""Starts Spark. Local mode by default; pass master to use a cluster."""

import os
import sys

from pyspark.sql import SparkSession


def get_spark(master: str = None, driver_memory: str = "2g", shuffle_partitions: int = None) -> SparkSession:
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    master = master or os.environ.get("SPARK_MASTER", "local[*]")
    builder = (
        SparkSession.builder.appName("argus-features").master(master)
        .config("spark.driver.memory", driver_memory)
        .config("spark.ui.enabled", "false")
        .config("spark.ui.showConsoleProgress", "false")
        .config("spark.sql.session.timeZone", "UTC")
        # Keep a folder name like shard=000 as text, not the number 0.
        .config("spark.sql.sources.partitionColumnTypeInference.enabled", "false")
    )
    spark = builder.getOrCreate()
    if shuffle_partitions is None and master.startswith("local"):
        # Spark's default of 200 is meant for a cluster. On one machine it mostly adds overhead.
        shuffle_partitions = 2 * spark.sparkContext.defaultParallelism
    if shuffle_partitions:
        spark.conf.set("spark.sql.shuffle.partitions", str(shuffle_partitions))
    spark.sparkContext.setLogLevel("ERROR")
    return spark
