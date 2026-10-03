import networkx as nx

from backend.pipeline.clustering import (
    MIN_HARD_SIZE, MIN_SOFT_SIZE, dedupe_candidates, stage2_hard_clusters, stage3_soft_clusters,
)


def _clique(prefix, n, weight=3.0):
    nodes = [f"{prefix}{i}" for i in range(n)]
    G = nx.Graph()
    G.add_nodes_from(nodes)
    for i in range(n):
        for j in range(i + 1, n):
            G.add_edge(nodes[i], nodes[j], weight=weight)
    return G


def test_stage2_returns_each_connected_component_whole():
    H = nx.compose(_clique("a", 5), _clique("b", 3))
    clusters = sorted(stage2_hard_clusters(H), key=len)
    assert [len(c) for c in clusters] == [3, 5]
    assert clusters[0] == {"b0", "b1", "b2"}


def test_stage2_keeps_pairs_but_drops_singletons():
    assert MIN_HARD_SIZE == 2
    H = nx.Graph()
    H.add_edge("p1", "p2")
    H.add_node("loner")
    assert stage2_hard_clusters(H) == [{"p1", "p2"}]


def test_stage3_separates_two_dense_groups_joined_by_one_weak_edge():
    G = nx.compose(_clique("a", 6), _clique("b", 6))
    G.add_edge("a0", "b0", weight=0.1)
    clusters = stage3_soft_clusters(G)
    assert sorted(len(c) for c in clusters) == [6, 6]
    assert {f"a{i}" for i in range(6)} in clusters


def test_stage3_drops_communities_below_minimum_size():
    G = nx.compose(_clique("a", 6), _clique("tiny", 2))
    clusters = stage3_soft_clusters(G)
    assert MIN_SOFT_SIZE == 3
    assert all(len(c) >= MIN_SOFT_SIZE for c in clusters)
    assert not any("tiny0" in c for c in clusters)


def test_stage3_on_edgeless_graph_returns_nothing():
    G = nx.Graph()
    G.add_nodes_from(["x", "y", "z"])
    assert stage3_soft_clusters(G) == []


def test_stage3_is_deterministic():
    G = nx.compose(_clique("a", 6), _clique("b", 6))
    G.add_edge("a0", "b0", weight=0.1)
    runs = [sorted(map(sorted, stage3_soft_clusters(G))) for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]


def test_dedupe_prefers_hard_cluster_over_a_soft_copy_of_it():
    hard = [{"a", "b", "c", "d"}]
    soft = [{"a", "b", "c", "d", "e"}, {"x", "y", "z"}]
    candidates = dedupe_candidates(hard, soft)
    assert ({"a", "b", "c", "d"}, "hard") in candidates
    assert ({"x", "y", "z"}, "soft") in candidates
    assert len(candidates) == 2  # the near-duplicate soft cluster is dropped
