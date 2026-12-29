"""
Raw CSVs -> Parquet events by date -> features -> groups and verdicts, all from Spark's output.

Run: python -m backend.spark.job --out data/spark
     docker compose run --rm spark            (no local Java needed)

On Windows use the Docker command, because Spark cannot write Parquet there without extra files.
"""

import argparse
import json
import time
from pathlib import Path

from ..pipeline.data_io import RAW_DIR
from .detect import detect
from .features import build_account_features, release, write_tables
from .ingest import read_events, write_events
from .session import get_spark


def run(spark, raw_dir, out_dir, with_groups: bool = True) -> dict:
    out_dir = Path(out_dir)
    stats, start = {}, time.monotonic()

    def lap(step):
        nonlocal start
        stats[f"{step}_sec"] = round(time.monotonic() - start, 1)
        start = time.monotonic()

    events, rejected = read_events(spark, raw_dir)
    write_events(events, out_dir / "events")
    rejected.write.mode("overwrite").parquet(str(out_dir / "rejected"))
    events = spark.read.parquet(str(out_dir / "events"))
    stats["events"] = events.count()
    stats["rejected"] = spark.read.parquet(str(out_dir / "rejected")).count()
    lap("ingest")

    tables = build_account_features(spark, events)
    write_tables(tables, out_dir)
    stats["accounts"] = tables["account_state"].count()
    lap("features")

    if with_groups:
        groups = detect(spark)
        (out_dir / "clusters.json").write_text(json.dumps(groups, indent=2), encoding="utf-8")
        stats["groups"] = len(groups)
        stats["flagged"] = sum(g["flagged"] for g in groups)
        lap("groups")
    release(tables)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--master", default=None, help="Spark master (default: local[*])")
    parser.add_argument("--driver-memory", default="2g")
    parser.add_argument("--features-only", action="store_true", help="skip the grouping and the rules")
    args = parser.parse_args()
    spark = get_spark(args.master, args.driver_memory)
    try:
        print(json.dumps(run(spark, args.raw_dir, args.out, not args.features_only), indent=2))
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
