"""The hosted demo: a fresh checkout can build its database, and a visitor's ring never reaches the shared data."""

import hashlib

import pytest

from backend import build_demo_db, db
from backend.custom_scenario import run_scenario, validate_csv_files
from backend.live_injection import ring_as_files
from backend.pipeline.data_io import RAW_DIR


def _raw_hashes():
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in RAW_DIR.glob("*.csv")}


def test_build_demo_db_loads_every_saved_case(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "app.db")
    counts = build_demo_db.build(verbose=False)
    build_demo_db.build(verbose=False)  # running it again must not duplicate anything

    flagged = [c for c in db.get_all_clusters() if c["flagged"]]
    assert len(flagged) == counts["flagged"] == counts["cases"] > 0
    assert all(c["llm_case_summary"] for c in flagged)
    assert len(db.get_audit_log(limit=10_000)) == counts["clusters"] + counts["cases"]


@pytest.mark.parametrize("kind", ["hard", "soft"])
def test_a_visitor_ring_leaves_shared_data_alone(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "app.db")
    before = _raw_hashes()
    files = ring_as_files(kind, 9)
    assert validate_csv_files(files) == (True, [])

    outcome = run_scenario(files, run_llm=False, verbose=False)

    assert outcome["size"] == 9
    assert _raw_hashes() == before
    assert not (tmp_path / "app.db").exists()
    assert outcome["graph"].number_of_nodes() < 200  # only the scenario's own subgraph is kept
