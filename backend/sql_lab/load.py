"""Load the IEEE-CIS CSVs into PostgreSQL for the SQL investigation in sql/.

Optional and separate from the app: nothing in the pipeline, API or dashboard imports this.

    pip install -r requirements-sql.txt
    set ARGUS_SQL_DSN=postgresql://postgres:PASSWORD@localhost:5432/argus     (Windows)
    python -m backend.sql_lab.load

Needs Kaggle's train_transaction.csv and train_identity.csv in data/external/ieee_cis/
(git-ignored). Each run rebuilds both tables in a single database transaction, so a failed
load leaves the previous tables as they were.
"""

import argparse
import csv
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "sql" / "schema.sql"
DEFAULT_SOURCE = ROOT / "data" / "external" / "ieee_cis"

TABLES = {"transactions": "train_transaction.csv", "identity": "train_identity.csv"}
# Column names that differ from the CSV header by more than upper/lower case.
CSV_NAMES = {"transaction_id": "transactionid", "is_fraud": "isfraud", "transaction_dt": "transactiondt",
             "transaction_amt": "transactionamt", "product_cd": "productcd",
             "device_type": "devicetype", "device_info": "deviceinfo"}


def _table_columns(cur, table: str) -> list[tuple[str, str]]:
    cur.execute("SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'ieee_cis' AND table_name = %s ORDER BY ordinal_position", (table,))
    return cur.fetchall()


def _copy_csv(cur, table: str, path: Path) -> int:
    columns = _table_columns(cur, table)
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        position = {name.lower(): i for i, name in enumerate(next(reader))}
        missing = [c for c, _ in columns if CSV_NAMES.get(c, c) not in position]
        if missing:
            raise ValueError(f"{path.name} is missing columns: {', '.join(missing)}")
        plan = [(position[CSV_NAMES.get(c, c)], kind == "integer") for c, kind in columns]
        rows = 0
        with cur.copy(f"COPY ieee_cis.{table} ({', '.join(c for c, _ in columns)}) FROM STDIN") as copy:
            for record in reader:
                out = []
                for i, is_integer in plan:
                    value = record[i]
                    # Kaggle writes whole numbers in columns with gaps as "321.0".
                    if is_integer and value.endswith(".0"):
                        value = value[:-2]
                    out.append(value if value != "" else None)
                copy.write_row(out)
                rows += 1
    return rows


def load(dsn: str, source: Path = DEFAULT_SOURCE) -> dict[str, int]:
    """Rebuild both tables from `source` and return {table: rows}. Raises on duplicate IDs."""
    import psycopg

    absent = [name for name in TABLES.values() if not (source / name).exists()]
    if absent:
        raise FileNotFoundError(f"Not found in {source}: {', '.join(absent)}")
    counts = {}
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
        for table, filename in TABLES.items():
            in_file = _copy_csv(cur, table, source / filename)
            cur.execute(f"SELECT count(*) FROM ieee_cis.{table}")
            in_table = cur.fetchone()[0]
            if in_table != in_file:
                raise RuntimeError(f"{table}: {in_file} rows in the CSV but {in_table} in the table")
            counts[table] = in_table
            # Added after the copy because one bulk index build is faster than row-by-row upkeep.
            cur.execute(f"ALTER TABLE ieee_cis.{table} ADD PRIMARY KEY (transaction_id)")
    with psycopg.connect(dsn, autocommit=True) as conn:
        for table in TABLES:
            conn.execute(f"VACUUM ANALYZE ieee_cis.{table}")
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the IEEE-CIS CSVs into PostgreSQL.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--dsn", default=os.environ.get("ARGUS_SQL_DSN"))
    args = parser.parse_args()
    if not args.dsn:
        parser.error("set ARGUS_SQL_DSN or pass --dsn")
    started = time.perf_counter()
    for table, rows in load(args.dsn, args.source).items():
        print(f"{table}: {rows:,} rows")
    print(f"done in {time.perf_counter() - started:.1f}s")


if __name__ == "__main__":
    main()
