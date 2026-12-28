"""Read side of the feature store: opens the newest published snapshot and answers score lookups."""

import json
import threading
import time
from pathlib import Path

import duckdb

from ..pipeline.confounder_filter import evaluate_cluster
from ..streaming.detect import ring_features

CHECK_SECONDS = 1.0


class NoSnapshot(RuntimeError):
    pass


class UnknownAccounts(KeyError):
    def __init__(self, ids):
        super().__init__(ids)
        self.ids = ids


class Snapshot:
    """One immutable snapshot file. Each request uses its own connection, so threads do not share state."""

    def __init__(self, path):
        self.con = duckdb.connect(str(path), read_only=True, config={"threads": 2})
        cursor = self.con.execute("SELECT * FROM snapshot_info")
        info = dict(zip([d[0] for d in cursor.description], cursor.fetchone()))
        self.info = {"version": info["version"], "events": info["events"],
                     "latest_event": info["latest_event_ts"].isoformat() if info["latest_event_ts"] else None}

    @staticmethod
    def _rows(cursor, sql, params=()):
        result = cursor.execute(sql, list(params))
        names = [d[0] for d in result.description]
        return [dict(zip(names, row)) for row in result.fetchall()]

    def score_account(self, user_id: str) -> dict:
        with self.con.cursor() as cur:
            account = self._rows(cur, "SELECT * FROM account_features WHERE user_id = ?", [user_id])
            if not account:
                raise UnknownAccounts([user_id])
            rings = self._rows(cur, """
                SELECT r.ring_id, r.flagged, r.reason, r.suspicion_score, r.organic_score, r.detection_stage,
                       CAST(json_extract(r.features, '$.size') AS INTEGER) AS size
                FROM ring_members m JOIN rings r USING (ring_id)
                WHERE m.user_id = ?
                ORDER BY r.flagged DESC, r.suspicion_score DESC, r.ring_id""", [user_id])
        features = account[0]
        del features["user_id"]
        top = rings[0] if rings else None
        return {
            "user_id": user_id,
            "flagged": bool(top and top["flagged"]),
            "suspicion_score": top["suspicion_score"] if top else 0,
            "organic_score": top["organic_score"] if top else 0,
            "reason": top["reason"] if top else "Not part of any linked group of accounts.",
            "rings": rings,
            "features": features,
        }

    def score_accounts_as_ring(self, user_ids: list[str]) -> dict:
        """Scores any set of accounts as if they were one group, with the detector's own rules."""
        ids = sorted(set(user_ids))
        with self.con.cursor() as cur:
            known = {r[0] for r in cur.execute(
                "SELECT user_id FROM account_state WHERE user_id IN (SELECT UNNEST(?))", [ids]).fetchall()}
            unknown = [i for i in ids if i not in known]
            if unknown:
                raise UnknownAccounts(unknown)
            cur.execute("CREATE TEMP TABLE ring_input AS SELECT 'request' AS ring_id, UNNEST(?) AS user_id", [ids])
            features = ring_features(cur)["request"]
        verdict = evaluate_cluster(features)
        return {"account_ids": ids, "flagged": verdict["flagged"], "suspicion_score": verdict["suspicion_score"],
                "organic_score": verdict["organic_score"], "reason": verdict["reason"], "features": features}

    def ring(self, ring_id: str):
        with self.con.cursor() as cur:
            rows = self._rows(cur, "SELECT * FROM rings WHERE ring_id = ?", [ring_id])
            if not rows:
                return None
            members = cur.execute("SELECT user_id FROM ring_members WHERE ring_id = ? ORDER BY user_id",
                                  [ring_id]).fetchall()
        ring = rows[0]
        ring["features"] = json.loads(ring["features"])
        ring["account_ids"] = [m[0] for m in members]
        return ring


class SnapshotStore:
    """Hands out the current snapshot and switches to a newer one when the consumer publishes it."""

    def __init__(self, serving_dir):
        self.serving_dir = Path(serving_dir)
        self._lock = threading.Lock()
        self._snapshot = None
        self._checked = float("-inf")

    def current(self) -> Snapshot:
        if self._snapshot is None or time.monotonic() - self._checked >= CHECK_SECONDS:
            with self._lock:
                if self._snapshot is None or time.monotonic() - self._checked >= CHECK_SECONDS:
                    self._reload()
                    self._checked = time.monotonic()
        return self._snapshot

    def _reload(self):
        # Requests already running keep their old snapshot; it closes when the last one finishes.
        try:
            version = (self.serving_dir / "CURRENT").read_text(encoding="utf-8").strip()
            if self._snapshot is None or version != self._snapshot.info["version"]:
                self._snapshot = Snapshot(self.serving_dir / f"{version}.duckdb")
        except (OSError, duckdb.Error) as e:
            if self._snapshot is None:
                raise NoSnapshot("No feature snapshot yet. Start the consumer and replay some events.") from e
            print(f"Keeping snapshot {self._snapshot.info['version']}: {e}")
