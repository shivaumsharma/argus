"""The Spark features must equal the DuckDB features, value for value, and lead to the same groups.
Skipped without PySpark and Java: pip install -r requirements-spark.txt"""

import json
import os
import shutil
import sys
from collections import Counter

import pandas as pd
import pytest

pytest.importorskip("pyspark")
if not (os.environ.get("JAVA_HOME") or shutil.which("java")):
    pytest.skip("Spark needs Java", allow_module_level=True)

from backend.pipeline import eval as eval_harness  # noqa: E402
from backend.pipeline.data_io import GT_DIR, PROCESSED_DIR, RAW_DIR  # noqa: E402
from backend.spark.detect import detect  # noqa: E402
from backend.spark.features import build_account_features, release  # noqa: E402
from backend.spark.ingest import read_events  # noqa: E402
from backend.spark.job import run as run_job  # noqa: E402
from backend.spark.session import get_spark  # noqa: E402
from backend.streaming.detect import refresh  # noqa: E402
from backend.streaming.events import InvalidEvent, events_from_csv  # noqa: E402
from backend.streaming.store import FeatureStore  # noqa: E402
from tests.helpers import account, instrument, order, session  # noqa: E402
from tests.stream_helpers import parse  # noqa: E402

TABLES = {"account_state": "user_id", "referral_links": "referral_id", "account_features": "user_id"}
needs_parquet = pytest.mark.skipif(sys.platform == "win32", reason="Spark cannot write Parquet on plain Windows")


@pytest.fixture(scope="module")
def spark():
    spark = get_spark("local[2]", driver_memory="1g", shuffle_partitions=2)
    yield spark
    spark.stop()


def duckdb_side(raw_dir):
    rows, reasons = [], Counter()
    for event in events_from_csv(raw_dir):
        try:
            rows.append(parse(event))
        except InvalidEvent as e:
            reasons[str(e)] += 1
    store = FeatureStore()
    store.write_batch(rows)
    return store, refresh(store), reasons


def assert_same(spark, raw_dir):
    """Compares every account value and every group. Returns the groups."""
    store, want_groups, want_reasons = duckdb_side(raw_dir)
    events, rejected = read_events(spark, raw_dir)
    events = events.persist()
    assert events.count() == store.event_count()
    assert Counter(r.reason for r in rejected.collect()) == want_reasons

    tables = build_account_features(spark, events)
    try:
        for name, key in TABLES.items():
            columns = tables[name].columns
            result = store.con.execute(f"SELECT * FROM {name} ORDER BY {key}")
            assert columns == [d[0] for d in result.description]
            want = result.fetchall()
            got = [tuple(r) for r in tables[name].orderBy(key).collect()]
            assert len(got) == len(want), name
            for g, w in zip(got, want):
                for column, a, b in zip(columns, g, w):
                    if isinstance(b, float):
                        assert a == pytest.approx(b, rel=1e-9, abs=1e-9), (name, g[0], column)
                    else:
                        assert a == b, (name, g[0], column)
        got_groups = detect(spark)
    finally:
        release(tables)
        events.unpersist()
    assert got_groups == want_groups
    return got_groups


@pytest.fixture(scope="module")
def sample_dir(tmp_path_factory):
    """The first 1,500 accounts of the dataset with all their activity. Rings and lookalikes come first."""
    out = tmp_path_factory.mktemp("sample")
    for name in ("accounts", "sessions", "orders", "payment_instruments", "referrals"):
        df = pd.read_csv(RAW_DIR / f"{name}.csv", dtype=str, keep_default_na=False)
        column = "referred_user_id" if name == "referrals" else "user_id"
        df[df[column] <= "U001500"].to_csv(out / f"{name}.csv", index=False)
    return out


def test_sample_agrees(spark, sample_dir):
    groups = assert_same(spark, sample_dir)
    assert len(groups) > 50 and any(g["flagged"] for g in groups)


def test_full_dataset_agrees(spark):
    groups = assert_same(spark, RAW_DIR)
    assert groups == json.loads((PROCESSED_DIR / "clusters.json").read_text(encoding="utf-8"))
    assert (len(groups), sum(g["flagged"] for g in groups)) == (166, 75)


def referral(n, referrer, referred, ts="2026-03-02", bonus="100"):
    return {"referral_id": f"RF{n}", "referrer_user_id": referrer, "referred_user_id": referred,
            "bonus_amount": bonus, "bonus_status": "paid", "claim_date": ts}


def test_awkward_data_agrees(spark, make_raw_dir):
    users = [f"U{i}" for i in range(1, 11)]
    accounts = [account(u, device="d1", ip="10.0.0.1", signup="2026-03-01") for u in users[:3]]
    accounts += [account(u, device=blank, ip=ip, signup="2026-03-05") for u, blank, ip in zip(
        users[3:], ["", "  ", "N/A", "null", "d2", "d2", "d3"], ["", "::1", "10.0.0", "1.2.3.4.5", "1.2.3.4", "", "x.y.z.w"])]
    raw = make_raw_dir(
        accounts=accounts,
        instruments=[instrument(u, p) for u, p in zip(users, ["p1", "p1", "N/A", "null", "p2", "p2", "p3", "p4", "p5", "p6"])],
        sessions=[session("S1", "U1", "signup", "2026-03-01 10:00:00"),
                  session("S2", "U2", "signup", "2026-03-08 10:00:00"),       # exactly 7 days later: inside
                  session("S3", "U3", "signup", "2026-03-15 10:00:01"),       # one second over: outside
                  session("S4", "U2", "referral_claim", "2026-03-08 12:30:00"),
                  session("S5", "U2", "login", "2026-03-11 12:30:00"),        # exactly 3 days after the claim
                  session("S5", "U2", "login", "2026-03-11 12:30:00"),        # sent twice
                  session("S6", "U2", "login", "2026-03-30 09:00:00"),
                  session("S7", "ghost", "login", "2026-03-30 09:00:00")],    # no such account
        orders=[order("U1", "O2", 100.10), order("U1", "O1", 250), order("U2", "O3", 0)],
        referrals=[referral(1, "U1", "U2"), referral(2, "U2", "U3"), referral(3, "U1", "U3", "2026-03-03"),
                   referral(4, "U5", "U6"), referral(5, "U6", "U5"),          # a loop
                   referral(6, "U6", "U7"),                                   # hangs off the loop
                   referral(7, "U8", "U8"), referral(8, "ghost", "U9"), referral(9, "U1", "U2")])
    assert_same(spark, raw)


def test_malformed_rows_are_rejected_for_the_same_reasons(spark, make_raw_dir):
    raw = make_raw_dir(
        accounts=[account("U1"), account("U2", signup="soon"), account("", device="d"), account("U3", signup="")],
        instruments=[instrument("U1", "p"), instrument("U2", " ")],
        sessions=[session("S1", "U1", "signup", "2026-13-01 10:00:00"), session("S2", "U1", "", "2026-03-01 10:00:00"),
                  session("", "U1", "login", "2026-03-01 10:00:00"), session("S3", "U1", "login", "2026-03-01 10:00:00")],
        orders=[order("U1", "O1", -5), order("U1", "O2", "free"), order("U1", "O3", ""), order("U1", "O4", "inf"),
                order("U1", "O5", 10)],
        referrals=[referral(1, "", "U1"), referral(2, "U1", "U1", bonus="x")])
    assert_same(spark, raw)


def test_long_referral_chain(spark, make_raw_dir):
    users = [f"U{i:03d}" for i in range(130)]
    raw = make_raw_dir(accounts=[account(u, device=u, ip="") for u in users],
                       referrals=[referral(i, a, b) for i, (a, b) in enumerate(zip(users, users[1:]))])
    events, _ = read_events(spark, raw)
    tables = build_account_features(spark, events)
    last = tables["account_features"].where("user_id = 'U129'").collect()[0]
    release(tables)
    assert (last.referral_chain_root, last.referral_chain_depth, last.referral_chain_size) == ("U000", 129, 130)


def test_shards_keep_their_accounts_apart(spark, make_raw_dir, tmp_path):
    raw = make_raw_dir(accounts=[account("U1", device="d", signup="2026-03-01")], instruments=[instrument("U1", "p")])
    root = tmp_path / "shards"
    for shard in ("000", "001"):
        (root / f"shard={shard}").mkdir(parents=True)
        for csv in raw.glob("*.csv"):
            shutil.copy(csv, root / f"shard={shard}" / csv.name)
    events, rejected = read_events(spark, root)
    assert rejected.count() == 0
    assert sorted((r.event_id, r.user_id) for r in events.collect()) == [
        ("acct:000-U1", "000-U1"), ("acct:001-U1", "001-U1"), ("pay:000-U1", "000-U1"), ("pay:001-U1", "001-U1")]


def test_generate_to_eval(spark, tmp_path):
    """The whole path from a fresh run of the generator, scored against the answer key."""
    from backend.generate_data import generate
    generate(raw_dir=tmp_path / "raw", gt_dir=tmp_path / "gt", verbose=False)
    events, rejected = read_events(spark, tmp_path / "raw")
    events = events.persist()
    tables = build_account_features(spark, events)
    groups = detect(spark)
    release(tables)
    events.unpersist()

    (tmp_path / "clusters.json").write_text(json.dumps(groups), encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(eval_harness, "GT_DIR", tmp_path / "gt")
        patch.setattr(eval_harness, "PROCESSED_DIR", tmp_path)
        report = eval_harness.evaluate(clusters_path=tmp_path / "clusters.json", verbose=False)
    assert report == json.loads((PROCESSED_DIR / "eval_report.json").read_text(encoding="utf-8"))
    assert (tmp_path / "gt" / "rings.json").read_text() == (GT_DIR / "rings.json").read_text()


@needs_parquet
def test_job_writes_parquet_by_date(spark, sample_dir, tmp_path):
    out = tmp_path / "lake"
    for _ in range(2):  # a second run replaces the first
        stats = run_job(spark, sample_dir, out)
    store, groups, _ = duckdb_side(sample_dir)
    days = {p.name for p in (out / "events").glob("event_date=*")}
    assert len(days) > 100 and "event_date=__HIVE_DEFAULT_PARTITION__" not in days
    assert any((out / "account_features").glob("signup_date=*"))
    assert spark.read.parquet(str(out / "events")).count() == stats["events"] == store.event_count()
    assert spark.read.parquet(str(out / "account_features")).count() == stats["accounts"] == 1500
    assert json.loads((out / "clusters.json").read_text(encoding="utf-8")) == groups
    assert (stats["rejected"], stats["groups"]) == (0, len(groups))
