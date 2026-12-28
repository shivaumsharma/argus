"""The streaming pipeline without a broker: event parsing, exactly-once storage, SQL features, parity."""

import json
import random

import pytest

from backend.streaming import consumer as consumer_module
from backend.streaming.consumer import consume_batch, run
from backend.streaming.detect import refresh
from backend.streaming.events import InvalidEvent, events_from_csv, parse_event
from backend.streaming.replay import replay
from backend.streaming.store import FeatureStore
from tests.helpers import account, instrument, order, session
from tests.stream_helpers import FakeConsumer, FakeProducer, event, parse, signup


def features(store, user_id):
    store.build_account_features()
    cursor = store.con.execute("SELECT * FROM account_features WHERE user_id = ?", [user_id])
    return dict(zip([d[0] for d in cursor.description], cursor.fetchone()))


# --- the promise: streaming finds exactly what the batch detector finds ---

@pytest.fixture(scope="module")
def frozen_events():
    return events_from_csv()


@pytest.mark.slow
def test_streamed_results_equal_the_batch_detector_exactly(frozen_events, frozen_clusters):
    shuffled = frozen_events[:]
    random.Random(1).shuffle(shuffled)  # arrival order must not matter
    store = FeatureStore()
    rows = [parse(e) for e in shuffled]
    for i in range(0, len(rows), 40_000):
        store.write_batch(rows[i:i + 40_000])
    assert refresh(store) == frozen_clusters


def test_events_carry_no_phone_or_email(frozen_events):
    assert len(frozen_events) == 7500 + 7500 + 64856 + 16293 + 1257
    assert not {"phone_number", "email"} & {k for e in frozen_events for k in e}
    assert len({e["event_id"] for e in frozen_events}) == len(frozen_events)


# --- parsing ---

@pytest.mark.parametrize("raw, reason", [
    (None, "JSON"), (b"", "JSON"), (b"\xff\xfe", "JSON"), (b"{", "JSON"), (b"[1]", "object"), (b"null", "object"),
    (event(event_type="ban_user"), "unknown event_type"), (event(event_type=None), "missing event_type"),
    (event(user_id=" "), "missing user_id"), (event(user_id=7), "not text"), (event(event_id=""), "missing event_id"),
    (event(event_ts="soon"), "event_ts"), (event(event_ts=None), "missing event_ts"),
    (event(event_ts="0001-01-01T00:00:00+23:00"), "event_ts"),
    (event("order_placed"), "order_value"), (event("order_placed", order_value=-1), "order_value"),
    (event("order_placed", order_value="abc"), "order_value"), (event("order_placed", order_value=True), "order_value"),
    (event("order_placed", order_value=float("nan")), "order_value"),
    (event("referral", bonus_amount=5), "referrer_id"), (event("referral", referrer_id="U2"), "bonus_amount"),
    (event("session"), "action_type"), (event("payment_added"), "payment_id"),
])
def test_bad_events_are_rejected_with_a_reason(raw, reason):
    with pytest.raises(InvalidEvent, match=reason):
        parse_event(json.dumps(raw).encode() if isinstance(raw, dict) else raw)


def test_a_zero_order_is_valid_and_offsets_become_utc():
    row = parse(event("order_placed", order_value=0, event_ts="2026-03-01T05:30:00+05:30"))
    assert row[8] == 0.0
    assert row[2].isoformat() == "2026-03-01T00:00:00"


def test_a_corrupt_csv_row_is_sent_and_then_rejected(make_raw_dir):
    raw = make_raw_dir(accounts=[account("U1")], orders=[order("U1", "O1", "not-a-number"), order("", "O2", 5)])
    outcomes = []
    for e in events_from_csv(raw):
        try:
            outcomes.append(parse(e)[1])
        except InvalidEvent as err:
            outcomes.append(str(err))
    assert outcomes == ["account_signup", "missing, negative or non-numeric order_value", "missing user_id"]


# --- storing ---

def test_the_same_event_is_stored_once():
    store = FeatureStore()
    row = parse(signup("U1"))
    assert store.write_batch([row, row]) == 1
    assert store.write_batch([row]) == 0
    assert store.event_count() == 1


def test_a_failed_batch_saves_neither_events_nor_offsets():
    store = FeatureStore()
    with pytest.raises(Exception):
        store.write_batch([parse(signup("U1"))], offsets={("t", "not a partition"): 1})
    assert store.event_count() == 0
    assert store.write_batch([parse(signup("U1"))], offsets={("t", 0): 1}) == 1  # still usable
    assert store.next_offset("t", 0) == 1


def test_consumer_saves_offsets_and_keeps_bad_messages():
    store = FeatureStore()
    good = json.dumps(signup("U1")).encode()
    read, stored = consume_batch(FakeConsumer([[good, b"junk", None]]), store)
    assert (read, stored) == (3, 1)
    assert store.next_offset("argus.events", 0) == 3
    assert store.con.execute("SELECT source, reason, raw FROM dead_letters ORDER BY source").fetchall() == [
        ("argus.events/0/1", "not valid JSON", "junk"), ("argus.events/0/2", "not valid JSON", "")]


def test_a_fatal_kafka_error_stops_the_consumer_and_a_passing_one_does_not():
    assert consume_batch(FakeConsumer([[("error", False)]]), FeatureStore()) == (0, 0)
    with pytest.raises(RuntimeError, match="Kafka error"):
        consume_batch(FakeConsumer([[("error", True)]]), FeatureStore())


def test_the_consumer_publishes_only_when_something_new_arrived(tmp_path, monkeypatch):
    monkeypatch.setattr(consumer_module.time, "monotonic", lambda: 0)
    ticks = iter(range(0, 1000, 5))
    messages = [json.dumps(signup(f"U{i}", device_id="d")).encode() for i in range(3)]
    fake = FakeConsumer([messages, [], [], messages, [], []])  # the same three events twice
    totals = run(fake, FeatureStore(), tmp_path, refresh_seconds=5, until_idle=20, clock=lambda: next(ticks))
    assert totals == {"read": 6, "stored": 3, "snapshots": 1}


def test_stopping_the_consumer_publishes_what_it_already_read(tmp_path):
    import threading
    stop = threading.Event()
    fake = FakeConsumer([[json.dumps(signup("U1")).encode()]], after=stop.set)
    assert run(fake, FeatureStore(), tmp_path, refresh_seconds=999, stop=stop)["snapshots"] == 1


def test_events_saved_before_a_crash_are_published_after_a_restart(tmp_path):
    store = FeatureStore()
    store.write_batch([parse(signup("U1"))])  # saved, then the process died before publishing
    ticks = iter(range(0, 1000, 5))
    totals = run(FakeConsumer([]), store, tmp_path, until_idle=10, clock=lambda: next(ticks))
    assert totals == {"read": 0, "stored": 0, "snapshots": 1}


def test_old_snapshots_are_cleaned_up(tmp_path):
    store = FeatureStore(tmp_path / "s.duckdb")
    store.write_batch([parse(signup("U1"))])
    refresh(store)
    (tmp_path / "it's serving").mkdir()
    (tmp_path / "it's serving" / "old.building").touch()
    versions = [store.publish(tmp_path / "it's serving") for _ in range(5)]
    files = sorted(p.name for p in (tmp_path / "it's serving").iterdir())
    assert files == [f"{v}.duckdb" for v in versions[-3:]] + ["CURRENT"]


# --- replaying ---

def test_replay_keys_by_account_and_reports_lost_messages():
    producer = FakeProducer(full_first=2)
    events = [signup("U1"), signup("U2")]
    assert replay(events, producer) == 2
    assert [m[1] for m in producer.sent] == [b"U1", b"U2"]
    with pytest.raises(RuntimeError, match="not delivered"):
        replay(events, FakeProducer(fail=True))


# --- the SQL features ---

def test_shared_device_windows():
    store = FeatureStore()
    store.write_batch([parse(e) for e in [
        signup("U1", "2026-03-01", device_id="d"), signup("U2", "2026-03-02", device_id="d"),
        signup("U3", "2026-03-20", device_id="d"), signup("U4", "2026-03-02", device_id="other")]])
    u2, u3, u4 = (features(store, u) for u in ("U2", "U3", "U4"))
    assert (u2["device_accounts"], u2["device_accounts_7d"], u2["device_signup_rank"]) == (3, 2, 2)
    assert u2["hours_since_device_signup"] == 24
    assert (u3["device_accounts"], u3["device_accounts_7d"], u3["device_signup_rank"]) == (3, 1, 3)
    assert (u4["device_accounts"], u4["hours_since_device_signup"]) == (1, None)


def test_a_missing_device_or_payment_is_never_shared():
    store = FeatureStore()
    store.write_batch([parse(signup(u, device_id=d, ip_address="nonsense")) for u, d in (("U1", ""), ("U2", None))])
    u1 = features(store, "U1")
    assert (u1["device_accounts"], u1["payment_accounts"], u1["subnet_accounts_7d"]) == (0, 0, 0)
    assert u1["device_signup_rank"] is None


def refer(referrer, referred, ts="2026-03-02"):
    return event("referral", event_id=f"ref:{referrer}{referred}", user_id=referred, referrer_id=referrer,
                 event_ts=ts, bonus_amount=10)


def test_referral_chains():
    store = FeatureStore()
    store.write_batch([parse(e) for e in [
        *(signup(u) for u in ("A", "B", "C", "D")), refer("A", "B"), refer("B", "C"), refer("A", "D"),
        refer("D", "C", "2026-03-09"),  # a second referrer for C: the first one counts
        refer("ghost", "A"), refer("A", "A")]])
    c, a = features(store, "C"), features(store, "A")
    assert (c["referral_chain_root"], c["referral_chain_depth"], c["referral_chain_size"]) == ("A", 2, 4)
    assert (a["referral_chain_depth"], a["referrals_made"], a["referral_chain_max_depth"]) == (0, 2, 2)


def test_a_referral_loop_ends_and_is_marked():
    store = FeatureStore()
    store.write_batch([parse(e) for e in [signup("A"), signup("B"), signup("C"), refer("A", "B"), refer("B", "A")]])
    assert features(store, "A")["in_referral_loop"] is True
    assert features(store, "C")["in_referral_loop"] is False


def test_an_account_is_scored_once_its_late_signup_arrives():
    store = FeatureStore()
    store.write_batch([parse(event("session", action_type="signup", event_ts="2026-03-01 10:00:00"))])
    assert refresh(store) == []
    store.write_batch([parse(signup("U1"))])
    assert features(store, "U1")["signup_ts"].hour == 10


def test_an_empty_store_refreshes_and_publishes(tmp_path):
    store = FeatureStore()
    assert refresh(store) == []
    store.publish(tmp_path)


def test_small_hand_made_ring_matches_the_batch_detector(make_raw_dir):
    from tests.conftest import run_stages_1_to_5
    users = ["U1", "U2", "U3"]
    raw = make_raw_dir(
        accounts=[account(u, device="d", ip=f"10.0.0.{i}") for i, u in enumerate(users)],
        instruments=[instrument(u, "p" if i else "q") for i, u in enumerate(users)],
        sessions=[session(f"S{u}", u, "signup", f"2026-03-0{i + 1} 09:00:00") for i, u in enumerate(users)],
        orders=[order("U1", "O1", 100), order("U2", "O2", 300)])
    store = FeatureStore()
    store.write_batch([parse(e) for e in events_from_csv(raw)])
    assert refresh(store) == run_stages_1_to_5(raw)
