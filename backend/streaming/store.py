"""
The DuckDB feature store. The SQL lives in sql/features/; this module only runs it.

DuckDB lets one process write a file at a time, so the consumer keeps its own
working file and publishes read-only snapshots for the scoring API to open.
"""

import os
import time
from datetime import datetime, timezone
from functools import cache
from pathlib import Path

import duckdb
import pandas as pd

from .events import COLUMNS

ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = ROOT / "sql" / "features"
STORE_DIR = ROOT / "data" / "feature_store"
SERVED_TABLES = ("account_state", "referral_links", "account_features", "rings", "ring_members")
SNAPSHOTS_KEPT = 3


@cache
def read_sql(name: str) -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")


def _quote(path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


class FeatureStore:
    def __init__(self, path=":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(str(path))
        self.con.execute(read_sql("00_schema.sql"))

    def write_batch(self, rows: list, dead_letters: list = (), offsets: dict = None) -> int:
        """Saves events, rejects and offsets in one transaction. Returns how many events were new."""
        con = self.con
        before = self.event_count()
        con.execute("BEGIN")
        try:
            if rows:
                batch = pd.DataFrame(rows, columns=COLUMNS)
                batch["event_ts"] = batch["event_ts"].astype("datetime64[us]")
                con.register("batch", batch)
                con.execute(f"INSERT INTO events SELECT {', '.join(COLUMNS)} FROM batch ON CONFLICT DO NOTHING")
                con.unregister("batch")
            for letter in dead_letters:
                con.execute("INSERT INTO dead_letters VALUES (?, ?, ?) ON CONFLICT DO NOTHING", list(letter))
            for (topic, partition), next_offset in (offsets or {}).items():
                con.execute("INSERT OR REPLACE INTO stream_offsets VALUES (?, ?, ?)", [topic, partition, next_offset])
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        return self.event_count() - before

    def event_count(self) -> int:
        return self.con.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def next_offset(self, topic: str, partition: int):
        row = self.con.execute("SELECT next_offset FROM stream_offsets WHERE topic = ? AND partition_id = ?",
                               [topic, partition]).fetchone()
        return row[0] if row else None

    def build_account_features(self):
        self.con.execute(read_sql("01_account_state.sql"))
        self.con.execute(read_sql("02_account_features.sql"))

    def publish(self, serving_dir) -> str:
        """Writes a new snapshot file, then points CURRENT at it. Readers never see a half-written file."""
        serving_dir = Path(serving_dir)
        serving_dir.mkdir(parents=True, exist_ok=True)
        version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        final = serving_dir / f"{version}.duckdb"
        building = serving_dir / f"{version}.building"
        self.con.execute(f"ATTACH {_quote(building)} AS snapshot")
        try:
            for table in SERVED_TABLES:
                self.con.execute(f"CREATE TABLE snapshot.{table} AS SELECT * FROM {table}")
            self.con.execute("CREATE UNIQUE INDEX account_pk ON snapshot.account_features (user_id)")
            self.con.execute("CREATE INDEX member_idx ON snapshot.ring_members (user_id)")
            self.con.execute("""CREATE TABLE snapshot.snapshot_info AS
                SELECT ? AS version, COUNT(*) AS events, MAX(event_ts) AS latest_event_ts FROM events""", [version])
        finally:
            self.con.execute("DETACH snapshot")
        os.replace(building, final)
        _replace_text(serving_dir / "CURRENT", version)
        _remove_old_snapshots(serving_dir)
        return version

    def close(self):
        self.con.close()


def _replace_text(path: Path, text: str):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: a reader has the file open for an instant
            if attempt == 19:
                raise
            time.sleep(0.05)


def _remove_old_snapshots(serving_dir: Path):
    unfinished = list(serving_dir.glob("*.building*"))  # left by a crash; ours is already renamed
    for old in sorted(serving_dir.glob("*.duckdb"))[:-SNAPSHOTS_KEPT] + unfinished:
        try:
            old.unlink()
        except PermissionError:
            pass  # still open in a reader on Windows; removed on a later publish
