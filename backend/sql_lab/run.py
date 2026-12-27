"""Run the investigation queries and the two tuning experiments, and save what they return.

    python -m backend.sql_lab.run queries     # sql/queries/*.sql -> sql/results/*.csv
    python -m backend.sql_lab.run tune        # before/after plans and timings

Reads ARGUS_SQL_DSN, like backend.sql_lab.load. Results are saved to sql/results/ only when the
loaded data matches known facts about the real Kaggle files; for anything else pass --out, so
sample numbers cannot be mistaken for real ones.
"""

import argparse
import csv
import json
import os
import statistics
import time
from pathlib import Path

from .load import ROOT

SQL_DIR = ROOT / "sql"
RESULTS_DIR = SQL_DIR / "results"
TABLES = ("transactions", "identity")
# What the real Kaggle files look like. The card1 and addr1 figures were measured by the pandas
# study in data/processed/ieee_cis_validation.json, so matching them also cross-checks the load.
FULL_LOAD = {"transactions": 590_540, "identity": 144_233, "card1_values": 13_553,
             "largest_card1_group": 14_932, "addr1_values": 332, "largest_addr1_group": 46_335}
RUNS = 5
INDEX = "ieee_cis.transactions_card1_time_idx"


def read_sql(relative: str) -> str:
    return (SQL_DIR / relative).read_text(encoding="utf-8")


def table_counts(conn) -> dict[str, int]:
    return {t: conn.execute(f"SELECT count(*) FROM ieee_cis.{t}").fetchone()[0] for t in TABLES}


def fingerprint(conn) -> dict[str, int]:
    found = table_counts(conn)
    for column in ("card1", "addr1"):
        found[f"{column}_values"], found[f"largest_{column}_group"] = conn.execute(
            f"SELECT count(*), coalesce(max(n), 0) FROM (SELECT count(*) AS n FROM ieee_cis.transactions "
            f"WHERE {column} IS NOT NULL GROUP BY {column}) g").fetchone()
    return found


def run_queries(conn, out: Path) -> None:
    for path in sorted((SQL_DIR / "queries").glob("q*.sql")):
        cur = conn.execute(path.read_text(encoding="utf-8"))
        rows = cur.fetchall()
        with open(out / f"{path.stem}.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow([c.name for c in cur.description])
            writer.writerows(rows)
        print(f"{path.stem}: {len(rows)} rows")


def measure(conn, sql: str, plan_path: Path) -> tuple[dict, list]:
    """One warm-up run, then RUNS timed ones, then the plan. Returns timings and the rows."""
    rows = conn.execute(sql).fetchall()
    times = []
    for _ in range(RUNS):
        started = time.perf_counter()
        conn.execute(sql).fetchall()
        times.append((time.perf_counter() - started) * 1000)
    plan = conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql).fetchall()
    plan_path.write_text("\n".join(line for (line,) in plan) + "\n", encoding="utf-8")
    return {"median_ms": round(statistics.median(times), 1), "runs_ms": [round(t, 1) for t in times]}, rows


def run_tuning(conn, out: Path) -> dict:
    q8, q5 = read_sql("queries/q8_double_charges.sql"), read_sql("queries/q5_rapid_repeats.sql")
    conn.execute(f"DROP INDEX IF EXISTS {INDEX}")
    conn.execute("VACUUM ANALYZE ieee_cis.transactions")
    report = {"postgres": conn.execute("SHOW server_version").fetchone()[0],
              "work_mem": conn.execute("SHOW work_mem").fetchone()[0],
              "rows": table_counts(conn), "timed_runs_each": RUNS, "experiments": {}}

    before_1, rows_1 = measure(conn, read_sql("tuning/t1_double_charges_before.sql"), out / "t1_before_plan.txt")
    after_1, tuned_1 = measure(conn, q8, out / "t1_after_plan.txt")
    before_2, rows_2 = measure(conn, q5, out / "t2_before_plan.txt")
    conn.execute(read_sql("tuning/t2_index.sql"))
    conn.execute("VACUUM ANALYZE ieee_cis.transactions")
    after_2, tuned_2 = measure(conn, q5, out / "t2_after_plan.txt")
    index_size = conn.execute("SELECT pg_size_pretty(pg_relation_size(%s))", (INDEX,)).fetchone()[0]
    conn.execute(f"DROP INDEX {INDEX}")
    if rows_1 != tuned_1 or rows_2 != tuned_2:
        raise RuntimeError("a tuned query returned different rows from the slow one")

    for name, change, before, after in (
            ("t1_double_charges", "self-lookup rewritten as a window function", before_1, after_1),
            ("t2_rapid_repeats", f"same SQL, covering index added ({index_size})", before_2, after_2)):
        report["experiments"][name] = {"change": change, "before": before, "after": after,
                                       "times_faster": round(before["median_ms"] / after["median_ms"], 1)}
        print(f"{name}: {before['median_ms']} ms -> {after['median_ms']} ms")
    (out / "tuning.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    import psycopg

    parser = argparse.ArgumentParser(description="Run the SQL investigation.")
    parser.add_argument("what", choices=("queries", "tune"))
    parser.add_argument("--dsn", default=os.environ.get("ARGUS_SQL_DSN"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not args.dsn:
        parser.error("set ARGUS_SQL_DSN or pass --dsn")
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        if args.out is None and (found := fingerprint(conn)) != FULL_LOAD:
            parser.error(f"this is not the real Kaggle data: expected {FULL_LOAD}, found {found}. "
                         "Pass --out to save elsewhere")
        out = args.out or RESULTS_DIR
        out.mkdir(parents=True, exist_ok=True)
        {"queries": run_queries, "tune": run_tuning}[args.what](conn, out)


if __name__ == "__main__":
    main()
