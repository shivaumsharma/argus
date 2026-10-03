"""Stage 1 (graph construction) and the data-loading guardrails, on tiny hand-built datasets."""

from backend.pipeline.data_io import load_data
from backend.pipeline.graph_build import (
    W_DEVICE, W_INSTRUMENT, W_IP_SUBNET, build_graph, hard_signal_subgraph,
)
from tests.helpers import account, instrument, order, session


def _graph(raw_dir, **kwargs):
    return build_graph(load_data(raw_dir=raw_dir, verbose=False), **kwargs)


def test_shared_device_creates_a_hard_edge_that_records_its_signal(make_raw_dir):
    raw = make_raw_dir(accounts=[account("U1", "dfp_a", "1.1.1.1"), account("U2", "dfp_a", "2.2.2.2"),
                                 account("U3", "dfp_b", "3.3.3.3")])
    G = _graph(raw)
    assert G.has_edge("U1", "U2") and not G.has_edge("U1", "U3")
    assert "shared_device" in G["U1"]["U2"]["signals"]
    assert hard_signal_subgraph(G).has_edge("U1", "U2")


def test_ip_subnet_overlap_is_soft_only_and_not_in_the_hard_subgraph(make_raw_dir):
    raw = make_raw_dir(accounts=[account("U1", "dfp_a", "9.9.9.10"), account("U2", "dfp_b", "9.9.9.77")])
    G = _graph(raw)
    assert G.has_edge("U1", "U2")
    assert G["U1"]["U2"]["signals"] == {"ip_subnet_overlap"}
    assert not hard_signal_subgraph(G).has_edge("U1", "U2")


def test_signal_strength_ordering_instrument_over_device_over_subnet(make_raw_dir):
    assert W_INSTRUMENT > W_DEVICE > W_IP_SUBNET
    raw = make_raw_dir(
        accounts=[account("U1", "dfp_a", "1.1.1.1"), account("U2", "dfp_b", "2.2.2.2")],
        instruments=[instrument("U1", "upi_same"), instrument("U2", "upi_same")],
    )
    G = _graph(raw)
    assert G["U1"]["U2"]["weight"] == W_INSTRUMENT
    assert "shared_instrument" in G["U1"]["U2"]["signals"]


def test_missing_attributes_never_link_accounts(make_raw_dir):
    raw = make_raw_dir(
        accounts=[account("U1", device="", ip="1.1.1.1"), account("U2", device="", ip="2.2.2.2")],
        instruments=[instrument("U1", ""), instrument("U2", "")],
    )
    G = _graph(raw)
    assert G.number_of_edges() == 0


def test_shared_attribute_group_above_the_cap_builds_no_edges(make_raw_dir):
    users = [account(f"U{i}", device="dfp_shared", ip=f"{i}.0.0.1") for i in range(6)]
    raw = make_raw_dir(accounts=users)
    assert _graph(raw).number_of_edges() == 15  # uncapped: full clique of 6
    assert _graph(raw, max_shared_attribute_group_size=5).number_of_edges() == 0


def test_malformed_rows_are_dropped_and_reported_without_crashing(make_raw_dir):
    raw = make_raw_dir(
        accounts=[account("U1", "dfp_a"), account("U2", "dfp_a"), account("", "dfp_a"),
                  account("U3", "dfp_c", signup="not-a-date")],
        sessions=[session("S1", "U1", "signup"), session("S2", "U1", "signup", ts="garbage")],
        orders=[order("U1", "O1", 100), order("U1", "O2", -5), order("U2", "O3", "")],
    )
    data = load_data(raw_dir=raw, verbose=False)
    dropped = {(r["table"], r["reason"]): r["rows_dropped"] for r in data.data_quality_report}
    assert dropped[("accounts", "missing user_id")] == 1
    assert dropped[("accounts", "unparseable signup_date")] == 1
    assert dropped[("sessions", "unparseable timestamp")] == 1
    assert dropped[("orders", "missing/negative order_value")] == 2
    assert sorted(data.accounts.user_id) == ["U1", "U2"]
    assert data.order_values_by_user == {"U1": [100.0]}


def test_clean_data_reports_zero_drops(make_raw_dir):
    raw = make_raw_dir(accounts=[account("U1", "dfp_a"), account("U2", "dfp_b")],
                       orders=[order("U1", "O1", 250.0)])
    assert load_data(raw_dir=raw, verbose=False).data_quality_report == []
