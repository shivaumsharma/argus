"""FRAUDAR baseline and the CTU-13 botnet-detection helpers, on tiny synthetic inputs
(no downloaded datasets needed)."""

import pandas as pd

from backend.external_validation import ctu13
from backend.fraudar_analysis import detect_top_k_blocks


def _bipartite(edges):
    rows, cols = {}, {}
    for r, c in edges:
        rows.setdefault(r, set()).add(c)
        cols.setdefault(c, set()).add(r)
    return rows, cols


def test_fraudar_recovers_a_planted_dense_block():
    clique = [(f"fraud{i}", f"attr{j}") for i in range(6) for j in range(5)]
    background = [(f"user{i}", f"solo{i}") for i in range(40)]
    rows, cols = _bipartite(clique + background)
    top = detect_top_k_blocks(rows, cols, k=1, min_block_users=2)[0]
    assert top["users"] == {f"fraud{i}" for i in range(6)}


def test_fraudar_still_finds_the_block_under_camouflage_edges():
    clique = [(f"fraud{i}", f"attr{j}") for i in range(6) for j in range(5)]
    camouflage = [(f"fraud{i}", "popular") for i in range(6)] + [(f"user{i}", "popular") for i in range(60)]
    rows, cols = _bipartite(clique + camouflage)
    top = detect_top_k_blocks(rows, cols, k=1, min_block_users=2)[0]
    assert {f"fraud{i}" for i in range(6)} <= top["users"]


def _flows(rows):
    return pd.DataFrame(rows, columns=["SrcAddr", "DstAddr", "Dport", "is_botnet", "is_normal"])


def test_ctu13_host_is_malicious_if_any_outgoing_flow_is_botnet_labeled():
    df = _flows([
        ("h1", "d1", 80, True, False), ("h1", "d2", 80, False, True),   # mixed -> malicious
        ("h2", "d1", 80, False, True),                                   # normal only
        ("h3", "d3", 53, False, False),                                  # background only -> unlabeled
    ])
    assert ctu13._host_labels(df) == {"h1": 1, "h2": 0}


def test_ctu13_co_destination_graph_links_hosts_sharing_a_destination_port():
    df = _flows([("a", "c2", 6667, False, False), ("b", "c2", 6667, False, False),
                 ("c", "c2", 8080, False, False)])
    G = ctu13._build_graph(df, verbose=False)
    assert G.has_edge("a", "b") and not G.has_edge("a", "c")


def test_ctu13_popular_destinations_are_excluded_as_shared_infrastructure():
    n = ctu13.DESTINATION_DEGREE_CAP + 1
    df = _flows([(f"h{i}", "dns", 53, False, False) for i in range(n)])
    assert ctu13._build_graph(df, verbose=False).number_of_edges() == 0


def test_ctu13_flagging_needs_enough_labeled_members_and_a_majority_malicious():
    labels = {"a": 1, "b": 1, "c": 1, "d": 0, "e": 0, "f": 0, "g": 1}
    clusters = [{"a", "b", "c"}, {"d", "e", "f"}, {"a", "d", "g"}, {"a", "zz"}]
    flagged = ctu13._flagged_at(clusters, labels, threshold=0.5)
    assert flagged == [{"a", "b", "c"}, {"a", "d", "g"}]  # {a,zz} has <3 labeled members
