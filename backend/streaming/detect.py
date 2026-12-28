"""
Runs the existing detector on the feature store.

Grouping (Stages 1 to 3) and the rules (Stage 5) are the unchanged functions in
backend/pipeline/. Only Stage 4's features come from SQL here.
"""

import json

import pandas as pd

from ..pipeline.clustering import dedupe_candidates, stage2_hard_clusters, stage3_soft_clusters
from ..pipeline.confounder_filter import evaluate_cluster
from ..pipeline.data_io import DataBundle
from ..pipeline.graph_build import build_graph, hard_signal_subgraph
from .store import FeatureStore, read_sql


def graph_input(con) -> DataBundle:
    """What build_graph() reads, straight from the store. Row order matches the CSVs because
    Louvain's result depends on it."""
    state = con.execute("SELECT user_id, device_id, payment_id, ip_subnet, signup_ts, claim_ts "
                        "FROM account_state ORDER BY user_id").fetchall()
    links = con.execute("SELECT referrer_id, referred_id FROM referral_links ORDER BY referral_id").fetchall()
    users = [r[0] for r in state]
    return DataBundle(
        accounts=pd.DataFrame({"user_id": users, "device_fingerprint_id": [r[1] for r in state]}, dtype=object),
        instruments=pd.DataFrame({"user_id": users, "instrument_hash": [r[2] for r in state]}, dtype=object),
        referrals=pd.DataFrame(links, columns=["referrer_user_id", "referred_user_id"], dtype=object),
        sessions=pd.DataFrame(), orders=pd.DataFrame(),
        signup_ts={r[0]: r[4] for r in state},
        claim_ts={r[0]: r[5] for r in state if r[5] is not None},
        ip_subnet={r[0]: r[3] for r in state},
        session_timestamps_by_user={}, order_values_by_user={},
    )


def _round(value, digits):
    return None if value is None else round(value, digits)


def ring_features(con) -> dict:
    """Runs 03_ring_features.sql over the ring_input table and rounds the way features.py does."""
    cursor = con.execute(read_sql("03_ring_features.sql"))
    names = [d[0] for d in cursor.description]
    out = {}
    for values in cursor.fetchall():
        r = dict(zip(names, values))
        size = r["size"]
        pairs = size * (size - 1) / 2
        out[r["ring_id"]] = {
            "size": size,
            "n_edges": r["n_edges"],
            "edge_density": round(r["n_edges"] / pairs, 4) if pairs else 0.0,
            "signals_present": r["signals_present"],
            "shared_device": r["top_device_accounts"] >= 2,
            "shared_device_frac": round(r["top_device_accounts"] / size, 3),
            "shared_instrument": r["top_payment_accounts"] >= 2,
            "shared_instrument_frac": round(r["top_payment_accounts"] / size, 3),
            "signup_span_days": round(r["signup_span_days"], 2),
            "avg_gap_hours": round(r["avg_gap_hours"], 2),
            "bonus_claim_velocity_hours": _round(r["bonus_claim_velocity_hours"], 2),
            "claim_frac": round(r["n_claims"] / size, 3),
            "claim_then_dormant_frac": _round(r["claim_then_dormant_frac"], 3),
            "n_orders": r["n_orders"],
            "order_value_cv": _round(r["order_value_cv"], 4),
            "post_signup_engagement": round(int(r["late_sessions"]) / size, 3),
        }
    return out


def refresh(store: FeatureStore) -> list[dict]:
    """Rebuilds features, groups and verdicts from the events stored so far."""
    con = store.con
    store.build_account_features()
    G = build_graph(graph_input(con))
    candidates = dedupe_candidates(stage2_hard_clusters(hard_signal_subgraph(G)), stage3_soft_clusters(G))
    members = [(f"C{i + 1:04d}", uid) for i, (group, _) in enumerate(candidates) for uid in sorted(group)]
    member_frame = pd.DataFrame(members, columns=["ring_id", "user_id"], dtype="str")
    con.register("member_frame", member_frame)
    con.execute("CREATE OR REPLACE TEMP TABLE ring_input AS SELECT * FROM member_frame")
    con.execute("CREATE OR REPLACE TABLE ring_members AS SELECT * FROM ring_input ORDER BY ring_id, user_id")
    con.unregister("member_frame")

    features = ring_features(con)
    results = []
    for i, (group, stage) in enumerate(candidates):
        ring_id = f"C{i + 1:04d}"
        verdict = evaluate_cluster(features[ring_id])
        results.append({
            "cluster_id": ring_id, "detection_stage": stage, "members": sorted(group),
            "features": features[ring_id], "flagged": verdict["flagged"], "filter_reason": verdict["reason"],
            "organic_score": verdict["organic_score"], "suspicion_score": verdict["suspicion_score"],
        })
    con.execute("""CREATE OR REPLACE TABLE rings (ring_id VARCHAR PRIMARY KEY, detection_stage VARCHAR,
        flagged BOOLEAN, reason VARCHAR, organic_score INTEGER, suspicion_score INTEGER, features VARCHAR)""")
    if results:
        con.executemany("INSERT INTO rings VALUES (?, ?, ?, ?, ?, ?, ?)", [
            [r["cluster_id"], r["detection_stage"], r["flagged"], r["filter_reason"], r["organic_score"],
             r["suspicion_score"], json.dumps(r["features"])] for r in results])
    return results
