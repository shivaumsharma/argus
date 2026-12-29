"""A missing device or payment id is a gap in the data, never something two accounts share."""

import pytest

from backend.fraudar_analysis import build_bipartite_graph
from backend.pipeline.confounder_filter import evaluate_cluster
from backend.pipeline.data_io import load_data
from backend.pipeline.features import build_lookups, compute_features
from backend.pipeline.graph_build import build_graph
from backend.streaming.detect import refresh
from backend.streaming.events import events_from_csv
from backend.streaming.store import FeatureStore
from tests.conftest import run_stages_1_to_5
from tests.helpers import account, instrument, order, session
from tests.stream_helpers import parse

USERS = ["U1", "U2", "U3", "U4"]


def office(make_raw_dir, devices, payments):
    """Four unrelated people on one office network: signups weeks apart, varied orders, still active."""
    days = ["2026-03-01", "2026-03-15", "2026-04-02", "2026-04-20"]
    return make_raw_dir(
        accounts=[account(u, device=d, ip=f"10.0.0.{i}", signup=day)
                  for i, (u, d, day) in enumerate(zip(USERS, devices, days))],
        instruments=[instrument(u, p) for u, p in zip(USERS, payments)],
        sessions=[session(f"S{i}{j}", u, action, ts) for i, (u, day) in enumerate(zip(USERS, days))
                  for j, (action, ts) in enumerate([("signup", f"{day} 10:00:00"), ("login", "2026-06-01 10:00:00"),
                                                    ("login", "2026-06-02 10:00:00")])],
        orders=[order(u, f"O{i}", value) for i, (u, value) in enumerate(zip(USERS, [100, 450, 900, 2000]))])


@pytest.mark.parametrize("blank", ["", "   "])
def test_people_with_missing_ids_are_not_flagged(make_raw_dir, blank):
    [cluster] = run_stages_1_to_5(office(make_raw_dir, [blank] * 4, [blank] * 4))
    f = cluster["features"]
    assert (f["shared_device"], f["shared_device_frac"]) == (False, 0)
    assert (f["shared_instrument"], f["shared_instrument_frac"]) == (False, 0)
    assert cluster["flagged"] is False


def test_missing_ids_do_not_hide_a_real_shared_one(make_raw_dir):
    data = load_data(raw_dir=office(make_raw_dir, ["", "", "", "d"], ["", "", "p", "p"]), verbose=False)
    f = compute_features(build_graph(data), set(USERS), data, *build_lookups(data))
    assert (f["shared_device"], f["shared_device_frac"]) == (False, 0.25)
    assert (f["shared_instrument"], f["shared_instrument_frac"]) == (True, 0.5)
    assert evaluate_cluster(f)["flagged"] is True


def test_fraudar_does_not_link_missing_ids(make_raw_dir):
    _, accounts_by_attribute = build_bipartite_graph(office(make_raw_dir, ["", " ", "d", "d"], ["", "", " ", "p"]))
    assert accounts_by_attribute == {"device:d": {"U3", "U4"}, "instrument:p": {"U4"}, "subnet:10.0.0": set(USERS)}


@pytest.mark.parametrize("devices, payments", [
    ([""] * 4, [""] * 4), (["", "", "d", "d"], ["p", "", "", "q"]), (["  ", "d", "d", ""], [""] * 4),
])
def test_streaming_and_batch_agree_when_ids_are_missing(make_raw_dir, devices, payments):
    raw = office(make_raw_dir, devices, payments)
    rows = []
    for event in events_from_csv(raw):
        if event["event_type"] == "payment_added" and not event.get("payment_id", "").strip():
            continue  # the consumer rejects a payment event with no payment id
        rows.append(parse(event))
    store = FeatureStore()
    store.write_batch(rows)
    assert refresh(store) == run_stages_1_to_5(raw)
