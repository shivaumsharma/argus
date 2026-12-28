"""
Times the DuckDB and Spark feature pipelines on the same Parquet events, at growing sizes.

Both engines get the same cores and the same memory limit, read the same files, and write the same
Parquet tables. Each run is a new process. Afterwards every value in the two outputs is compared.

1x is the dataset in the repo. Larger sizes are made by the existing generator in shards of 75,000
accounts, each with its own seed, because it keeps everything in memory. These are for timing only
and are never used for accuracy claims.

Run: docker compose run --rm spark backend.spark.benchmark --work /lake/bench --scales 1 10 50 100
"""

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import duckdb

from ..pipeline.data_io import RAW_DIR
from ..streaming.store import read_sql as duckdb_sql

ROOT = Path(__file__).resolve().parents[2]
SEED = 90210  # the scale stress test's seed; shard N uses SEED + N
SHARD_SCALE = 10
KEYS = {"account_state": ["user_id"], "referral_links": ["referral_id"], "account_features": ["user_id"],
        "ring_features": ["ring_id"]}


def _run(*args) -> dict:
    """Runs one step of this module in a new process and returns the JSON it prints last."""
    done = subprocess.run([sys.executable, "-m", "backend.spark.benchmark", *map(str, args)],
                          capture_output=True, text=True, cwd=ROOT)
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, args))} failed:\n{done.stderr[-3000:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def _files(folder: Path) -> str:
    return f"read_parquet('{folder}/**/*.parquet', hive_partitioning = false)"


def generate(scale: int, raw: Path) -> float:
    """Writes the CSV shards. Returns the seconds it took."""
    if scale % SHARD_SCALE:
        raise ValueError(f"sizes above 1 must be a multiple of {SHARD_SCALE}")
    start = time.monotonic()
    for i in range(scale // SHARD_SCALE):
        shard = raw / f"shard={i:03d}"
        if (shard / "orders.csv").exists():
            continue
        building = raw.parent / "building"
        shutil.rmtree(building, ignore_errors=True)
        subprocess.run([sys.executable, "-m", "backend.generate_data", "--scale", str(SHARD_SCALE), "--seed",
                        str(SEED + i), "--raw-dir", str(building / "raw"), "--gt-dir", str(building / "gt")],
                       check=True, capture_output=True, cwd=ROOT)
        raw.mkdir(parents=True, exist_ok=True)
        (building / "raw").rename(shard)
    return time.monotonic() - start


def connect(folder: Path, cores: int, memory: str):
    con = duckdb.connect(config={"threads": cores, "memory_limit": memory.upper() + "B"})
    con.execute(f"SET temp_directory = '{folder / 'duckdb_tmp'}'")
    con.execute(f"CREATE VIEW events AS SELECT * FROM {_files(folder / 'events')}")
    return con


def step_ingest(folder: Path, raw: Path, args) -> dict:
    from .ingest import read_events, write_events
    from .session import get_spark
    spark = get_spark(f"local[{args.cores}]", args.memory)
    start = time.monotonic()
    events, rejected = read_events(spark, raw)
    write_events(events, folder / "events")
    seconds = time.monotonic() - start
    out = {"events": spark.read.parquet(str(folder / "events")).count(), "rejected": rejected.count(),
           "dates": len(list((folder / "events").glob("event_date=*"))), "ingest_sec": round(seconds, 1)}
    spark.stop()
    return out


def step_groups(folder: Path, args) -> dict:
    """The detector's own groups, so both engines score the same ones. Not part of the timing."""
    import pandas as pd

    from .detect import find_groups, group_rows
    con = connect(folder, args.cores, args.memory)
    con.execute(duckdb_sql("01_account_state.sql"))
    start = time.monotonic()
    rows = pd.DataFrame(group_rows(find_groups(con)), columns=["ring_id", "user_id"])
    seconds = time.monotonic() - start
    (folder / "ring_input").mkdir(exist_ok=True)
    con.execute(f"COPY rows TO '{folder}/ring_input/part.parquet' (FORMAT parquet)")
    return {"groups": int(rows.ring_id.nunique()), "accounts_in_groups": len(rows), "grouping_sec": round(seconds, 1)}


def step_duckdb(folder: Path, args) -> dict:
    out = folder / "duckdb"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    start = time.monotonic()
    con = connect(folder, args.cores, args.memory)
    ready = time.monotonic()
    con.execute(duckdb_sql("01_account_state.sql"))
    con.execute(duckdb_sql("02_account_features.sql"))
    for name in ("account_state", "referral_links"):
        (out / name).mkdir()
        con.execute(f"COPY {name} TO '{out}/{name}/part.parquet' (FORMAT parquet)")
    con.execute(f"""COPY (SELECT *, signup_ts::DATE AS signup_date FROM account_features)
        TO '{out}/account_features' (FORMAT parquet, PARTITION_BY (signup_date))""")
    accounts = time.monotonic()
    con.execute(f"CREATE TEMP TABLE ring_input AS SELECT * FROM {_files(folder / 'ring_input')}")
    (out / "ring_features").mkdir()
    con.execute(f"COPY ({duckdb_sql('03_ring_features.sql').strip().rstrip(';')}) "
                f"TO '{out}/ring_features/part.parquet' (FORMAT parquet)")
    end = time.monotonic()
    return {"start_sec": ready - start, "account_sec": accounts - ready, "group_sec": end - accounts}


def step_spark(folder: Path, args) -> dict:
    from .features import build_account_features, build_ring_features, write_tables
    from .session import get_spark
    out = folder / "spark"
    shutil.rmtree(out, ignore_errors=True)
    start = time.monotonic()
    spark = get_spark(f"local[{args.cores}]", args.memory)
    ready = time.monotonic()
    write_tables(build_account_features(spark, spark.read.parquet(str(folder / "events"))), out)
    accounts = time.monotonic()
    ring_input = spark.read.parquet(str(folder / "ring_input"))
    build_ring_features(spark, ring_input).write.parquet(str(out / "ring_features"))
    end = time.monotonic()
    spark.stop()
    return {"start_sec": ready - start, "account_sec": accounts - ready, "group_sec": end - accounts}


def step_compare(folder: Path, args) -> dict:
    """Counts rows where the two outputs differ. Decimals may differ by one part in a billion."""
    con = duckdb.connect(config={"threads": args.cores, "memory_limit": args.memory.upper() + "B"})
    con.execute(f"SET temp_directory = '{folder / 'duckdb_tmp'}'")
    out = {}
    for name, keys in KEYS.items():
        left, right = _files(folder / "duckdb" / name), _files(folder / "spark" / name)
        columns = [r[:2] for r in con.execute(f"DESCRIBE SELECT * FROM {left}").fetchall()]
        differs = " OR ".join(
            f"(a.{c} IS DISTINCT FROM b.{c}" + (
                f" AND NOT COALESCE(ABS(a.{c} - b.{c}) <= 1e-9 * GREATEST(1, ABS(a.{c})), false))"
                if kind == "DOUBLE" else ")")
            for c, kind in columns)
        rows, different = con.execute(f"""SELECT COUNT(*), COUNT(*) FILTER (WHERE {differs})
            FROM {left} a FULL JOIN {right} b USING ({', '.join(keys)})""").fetchone()
        out[name] = {"rows": rows, "different": different}
    return out


def bench(scale: int, args) -> dict:
    folder = args.work / f"{scale}x"
    folder.mkdir(parents=True, exist_ok=True)
    ready = folder / "prepared.json"
    if not ready.exists():
        raw = RAW_DIR if scale == 1 else folder / "raw"
        info = {"generate_sec": round(generate(scale, raw), 1) if scale > 1 else None}
        info |= _run("--step", "ingest", "--folder", folder, "--raw", raw, *args.passed)
        info |= _run("--step", "groups", "--folder", folder, *args.passed)
        ready.write_text(json.dumps(info))
    result = json.loads(ready.read_text())
    runs = {"duckdb": [], "spark": []}
    for _ in range(args.repeats):
        for engine in runs:  # taking turns, so a slow moment on the machine hits both
            run = _run("--step", engine, "--folder", folder, *args.passed)
            run["total_sec"] = sum(run.values())
            runs[engine].append(run)
    for engine, all_runs in runs.items():
        result[engine] = {k: round(statistics.median(r[k] for r in all_runs), 2) for k in all_runs[0]}
        result[engine]["all_totals"] = [round(r["total_sec"], 2) for r in all_runs]
    result["compare"] = _run("--step", "compare", "--folder", folder, *args.passed)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, default=ROOT / "data" / "spark" / "bench")
    parser.add_argument("--scales", type=int, nargs="+", default=[1, 10, 50, 100])
    parser.add_argument("--cores", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--memory", default="2g", help="limit for each engine")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--out", type=Path, default=None, help="where to save the results as JSON")
    parser.add_argument("--step", help=argparse.SUPPRESS)
    parser.add_argument("--folder", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--raw", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.passed = ["--cores", args.cores, "--memory", args.memory]

    if args.step:
        if args.step == "ingest":
            print(json.dumps(step_ingest(args.folder, args.raw, args)))
        else:
            step = {"groups": step_groups, "duckdb": step_duckdb, "spark": step_spark, "compare": step_compare}
            print(json.dumps(step[args.step](args.folder, args)))
        return

    out = args.out or args.work / "results.json"
    report = {"cores": args.cores, "memory_per_engine": args.memory, "repeats": args.repeats, "sizes": {}}
    for scale in args.scales:
        report["sizes"][f"{scale}x"] = r = bench(scale, args)
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        different = sum(t["different"] for t in r["compare"].values())
        print(f"{scale}x: {r['events']:,} events, duckdb {r['duckdb']['total_sec']}s, spark {r['spark']['total_sec']}s, "
              f"{different} rows differ", flush=True)


if __name__ == "__main__":
    main()
