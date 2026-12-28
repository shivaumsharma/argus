"""The drift report: quiet on a normal week, loud on a changed one."""

import json
from datetime import timedelta

import pytest

from backend import drift_report as drift
from backend.streaming.store import FeatureStore
from tests.stream_helpers import event, parse, signup


@pytest.fixture(scope="module")
def frozen_store():
    return drift.store_from_csv()


@pytest.fixture(scope="module")
def baseline():
    return json.loads(drift.BASELINE_PATH.read_text(encoding="utf-8"))


def test_the_committed_baseline_matches_the_code_and_data(frozen_store, baseline):
    assert drift.build_baseline(frozen_store) == baseline


def test_the_latest_real_week_does_not_raise_the_alarm(frozen_store, baseline):
    report = drift.compare(baseline, frozen_store)
    assert report["accounts"] >= drift.MIN_ACCOUNTS
    assert report["status"] in ("stable", "watch")


def test_few_false_alarms_on_weeks_the_baseline_never_saw(frozen_store):
    end, week = drift.latest_week_end(frozen_store.con), timedelta(days=7)
    older = drift.build_baseline(frozen_store, end=end - 24 * week)
    alarms = sum(drift.compare(older, frozen_store, end - i * week)["status"] == "drift" for i in range(24))
    assert alarms <= 2


def _week(n, **fields):
    store = FeatureStore()
    rows = [signup(f"N{i}", f"2026-09-{1 + i % 6:02d}", **{"ip_address": f"10.{i}.0.1", "device_id": f"d{i}", **fields})
            for i in range(n)]
    store.write_batch([parse(e) for e in rows + [event("session", action_type="login", event_ts="2026-09-08")]])
    store.build_account_features()
    return store


def test_a_wave_of_shared_devices_is_drift(baseline, tmp_path):
    report = drift.compare(baseline, _week(120, device_id="one-device"))
    status = {f["feature"]: f["status"] for f in report["features"]}
    assert report["status"] == "drift"
    assert status["device_accounts_7d"] == "drift"
    assert status["payment_accounts_7d"] != "drift"  # nothing changed there
    assert "Accounts on the same device" in drift._headline(report)


def test_too_few_signups_gives_no_verdict(baseline):
    report = drift.compare(baseline, _week(drift.MIN_ACCOUNTS - 1))
    assert report["status"] == "not enough data"
    assert "Not enough data" in drift.to_html(report) and "Not enough data" in drift.to_markdown(report)


def test_psi_basics():
    assert drift.psi([50, 50, 0], [500, 500, 0]) == pytest.approx(0, abs=1e-4)
    assert drift.psi([50, 50], [90, 10]) > drift.psi([50, 50], [60, 40]) > 0
    assert drift.psi([1000, 30], [140, 0]) < drift.WATCH  # an empty rare bin is not drift
    assert drift.bin_counts([1, 2, 2, 9, None, float("nan")], [1.5, 2.5]) == [1, 2, 1, 2]


def test_command_line(tmp_path, monkeypatch, capsys, baseline):
    out = tmp_path / "r.html"
    assert drift.main(["--out", str(out), "--fail-on-drift"]) == 0
    page = out.read_text(encoding="utf-8")
    assert all(label in page for label in drift.LABELS.values())
    assert drift.main(["--out", str(tmp_path / "r.md")]) == 0
    assert (tmp_path / "r.md").read_text(encoding="utf-8").startswith("# Argus weekly drift report")

    monkeypatch.setattr(drift, "store_from_csv", lambda _dir: _week(120, device_id="one-device"))
    assert drift.main(["--out", str(out)]) == 0
    assert drift.main(["--out", str(out), "--fail-on-drift"]) == 1
    with pytest.raises(SystemExit, match="No baseline"):
        drift.main(["--baseline", str(tmp_path / "none.json")])


def test_an_empty_dataset_is_a_clear_error():
    with pytest.raises(SystemExit, match="No events"):
        drift.latest_week_end(FeatureStore().con)
