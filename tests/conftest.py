"""Shared fixtures. Nothing here writes to data/ -- every test that needs a
filesystem works in pytest's tmp_path, so running the suite never dirties the
tracked, frozen dataset or its stored reports."""

import pandas as pd
import pytest

from backend.pipeline.clustering import dedupe_candidates, stage2_hard_clusters, stage3_soft_clusters
from backend.pipeline.confounder_filter import evaluate_cluster
from backend.pipeline.data_io import RAW_DIR, load_data
from backend.pipeline.features import build_lookups, compute_features
from backend.pipeline.graph_build import build_graph, hard_signal_subgraph


def run_stages_1_to_5(raw_dir):
    """Stages 1-5 on `raw_dir`, calling the real production functions in the same
    order as backend/pipeline/run_pipeline.py -- minus its database/JSON writes."""
    data = load_data(raw_dir=raw_dir, verbose=False)
    G = build_graph(data)
    H = hard_signal_subgraph(G)
    candidates = dedupe_candidates(stage2_hard_clusters(H), stage3_soft_clusters(G))
    device_by_user, instrument_by_user = build_lookups(data)
    clusters = []
    for i, (members, stage) in enumerate(candidates):
        feats = compute_features(G, members, data, device_by_user, instrument_by_user)
        verdict = evaluate_cluster(feats)
        clusters.append({
            "cluster_id": f"C{i + 1:04d}", "detection_stage": stage, "members": sorted(members),
            "features": feats, "flagged": verdict["flagged"], "filter_reason": verdict["reason"],
            "organic_score": verdict["organic_score"], "suspicion_score": verdict["suspicion_score"],
        })
    return clusters


@pytest.fixture(scope="session")
def frozen_clusters():
    return run_stages_1_to_5(RAW_DIR)


@pytest.fixture
def make_raw_dir(tmp_path):
    """Writes a tiny, hand-built dataset (the five raw CSVs) into tmp_path and
    returns that directory. Each argument is a list of row dicts; omitted
    tables get a valid empty file with the right header."""
    headers = {
        "accounts": ["user_id", "signup_date", "phone_number", "email", "device_fingerprint_id",
                     "ip_address_at_signup", "referral_code_used", "referred_by_user_id",
                     "kyc_status", "home_pincode"],
        "sessions": ["session_id", "user_id", "device_fingerprint_id", "ip_address", "timestamp", "action_type"],
        "referrals": ["referral_id", "referrer_user_id", "referred_user_id", "bonus_amount", "bonus_status", "claim_date"],
        "instruments": ["user_id", "instrument_hash", "instrument_first_seen_date"],
        "orders": ["user_id", "order_id", "order_value", "order_date", "delivery_pincode"],
    }
    filenames = {"accounts": "accounts.csv", "sessions": "sessions.csv", "referrals": "referrals.csv",
                 "instruments": "payment_instruments.csv", "orders": "orders.csv"}

    def _make(**tables):
        for name, cols in headers.items():
            rows = tables.get(name, [])
            df = pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)
            df.to_csv(tmp_path / filenames[name], index=False)
        return tmp_path

    return _make
