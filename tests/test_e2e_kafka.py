"""Replay -> Kafka -> features -> API score, on a real broker.

Skipped unless KAFKA_BOOTSTRAP is set:
    docker compose up -d redpanda
    KAFKA_BOOTSTRAP=127.0.0.1:19092 python -m pytest tests/test_e2e_kafka.py
"""

import os
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.scoring import api
from backend.scoring.snapshot import SnapshotStore

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP")
pytestmark = [pytest.mark.slow, pytest.mark.skipif(not BOOTSTRAP, reason="KAFKA_BOOTSTRAP is not set")]


def _module(name, *args):
    done = subprocess.run([sys.executable, "-m", f"backend.streaming.{name}", "--bootstrap", BOOTSTRAP, *args],
                          capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_replayed_events_reach_the_api_with_the_same_verdicts(tmp_path, monkeypatch, frozen_clusters):
    topic = f"argus-test-{uuid.uuid4().hex[:8]}"
    consume = ("consumer", "--topic", topic, "--store", str(tmp_path / "s.duckdb"),
               "--serving-dir", str(tmp_path / "serving"), "--until-idle", "6")
    try:
        assert "Replayed 97,406 events" in _module("replay", "--topic", topic)
        assert "stored 97,406 new events" in _module(*consume)

        monkeypatch.setattr(api, "snapshots", SnapshotStore(tmp_path / "serving"))
        client = TestClient(api.app)
        for c in frozen_clusters:
            assert client.get(f"/score/ring/{c['cluster_id']}").json()["features"] == c["features"]
            assert client.get(f"/score/account/{c['members'][0]}").json()["flagged"] >= c["flagged"]

        # a restart picks up from the saved offsets, and a second replay adds nothing
        assert "Read 0 messages" in _module(*consume)
        _module("replay", "--topic", topic)
        assert "stored 0 new events" in _module(*consume)
    finally:
        from confluent_kafka.admin import AdminClient
        admin = AdminClient({"bootstrap.servers": BOOTSTRAP})
        admin.delete_topics([topic])[topic].result(timeout=20)
