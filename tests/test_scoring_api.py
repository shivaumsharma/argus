"""The scoring API against a snapshot built from the frozen dataset."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.scoring import api, snapshot as snapshot_module
from backend.scoring.snapshot import SnapshotStore
from backend.streaming.detect import refresh
from backend.streaming.events import events_from_csv
from backend.streaming.store import FeatureStore
from tests.stream_helpers import parse, signup


@pytest.fixture(scope="module")
def serving_dir(tmp_path_factory):
    path = tmp_path_factory.mktemp("serving")
    store = FeatureStore()
    store.write_batch([parse(e) for e in events_from_csv()])
    refresh(store)
    store.publish(path)
    return path


@pytest.fixture
def client(serving_dir, monkeypatch):
    monkeypatch.setattr(api, "snapshots", SnapshotStore(serving_dir))
    return TestClient(api.app)


@pytest.mark.slow
def test_ring_scores_equal_the_batch_detector(client, frozen_clusters):
    for c in frozen_clusters:
        body = client.post("/score/ring", json={"account_ids": c["members"][::-1]}).json()
        assert body["features"] == c["features"], c["cluster_id"]
        assert (body["flagged"], body["reason"]) == (c["flagged"], c["filter_reason"])


@pytest.mark.slow
def test_account_scores_equal_the_batch_detector(client, frozen_clusters):
    flagged = {m for c in frozen_clusters if c["flagged"] for m in c["members"]}
    grouped = {m for c in frozen_clusters for m in c["members"]}
    for uid in sorted(grouped)[::10] + ["U007499", "U007500"]:
        body = client.get(f"/score/account/{uid}").json()
        assert body["flagged"] == (uid in flagged), uid
        assert bool(body["rings"]) == (uid in grouped), uid


def test_a_known_ring_lists_its_members(client, frozen_clusters):
    body = client.get("/score/ring/C0001").json()
    assert body["account_ids"] == frozen_clusters[0]["members"]
    assert body["features"] == frozen_clusters[0]["features"]


@pytest.mark.parametrize("path", ["/score/account/U999999", "/score/account/%27%20OR%201%3D1", "/score/ring/C9999"])
def test_unknown_ids_are_404(client, path):
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("ids, status", [
    ([], 422), (["U000001"], 422), (["U000001", " U000001 "], 422), (["U000001", ""], 422), (["U000001", 5], 422),
    (["U000001", "x" * 65], 422), ([f"U{i:06d}" for i in range(1, 502)], 422), (["U000001", "nobody"], 404),
    ([f"U{i:06d}" for i in range(1, 501)], 200),
])
def test_ring_request_limits(client, ids, status):
    response = client.post("/score/ring", json={"account_ids": ids})
    assert response.status_code == status
    if status == 404:
        assert response.json()["account_ids"] == ["nobody"]


def test_before_the_first_snapshot_it_is_up_but_not_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "snapshots", SnapshotStore(tmp_path))
    client = TestClient(api.app)
    assert client.get("/health").status_code == 200
    for path in ("/ready", "/score/account/U000001"):
        assert client.get(path).status_code == 503


def _publish(store, path, *user_ids):
    store.write_batch([parse(signup(u, device_id="d")) for u in user_ids])
    refresh(store)
    return store.publish(path)


def test_a_new_snapshot_is_picked_up_and_a_broken_one_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot_module, "CHECK_SECONDS", 0)
    monkeypatch.setattr(api, "snapshots", SnapshotStore(tmp_path))
    client, store = TestClient(api.app), FeatureStore()
    _publish(store, tmp_path, "U1", "U2")
    assert client.get("/score/account/U1").json()["flagged"] is True
    assert client.get("/score/account/U3").status_code == 404

    latest = _publish(store, tmp_path, "U3")
    assert client.get("/score/account/U3").json()["features"]["device_accounts"] == 3

    for broken in ("missing", "garbage"):
        (tmp_path / "garbage.duckdb").write_bytes(b"not a database")
        (tmp_path / "CURRENT").write_text(broken)
        response = client.get("/ready")
        assert response.status_code == 200
        assert response.json()["snapshot"]["version"] == latest


def test_scoring_stays_correct_while_snapshots_are_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot_module, "CHECK_SECONDS", 0)
    monkeypatch.setattr(api, "snapshots", SnapshotStore(tmp_path))
    client, store = TestClient(api.app), FeatureStore()
    _publish(store, tmp_path, "U1", "U2")
    done = threading.Event()

    def ask(_):
        seen = 0
        while not done.is_set():
            r = client.post("/score/ring", json={"account_ids": ["U1", "U2"]})
            assert r.status_code == 200, r.text
            assert (r.json()["features"]["size"], r.json()["flagged"]) == (2, True)
            seen += 1
        return seen

    with ThreadPoolExecutor(4) as pool:
        asking = [pool.submit(ask, i) for i in range(4)]
        try:
            for i in range(8):
                _publish(store, tmp_path, f"N{i}")
                time.sleep(0.05)
        finally:
            done.set()
        assert all(a.result() > 0 for a in asking)


def test_docs_page_and_schema_load(client):
    assert client.get("/docs").status_code == 200
    assert "/score/ring" in json.dumps(client.get("/openapi.json").json())
