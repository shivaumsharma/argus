"""End-to-end: the real Stage 1-5 pipeline on the frozen 7,500-account dataset,
scored against ground truth with the real eval harness. These are the numbers
the README claims -- if a code change moves them, this fails."""

import json

import pytest

from backend.pipeline import eval as eval_harness

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def report(frozen_clusters, tmp_path_factory, monkeypatch_module):
    out = tmp_path_factory.mktemp("eval")
    clusters_path = out / "clusters.json"
    clusters_path.write_text(json.dumps(frozen_clusters))
    monkeypatch_module.setattr(eval_harness, "PROCESSED_DIR", out)  # eval writes eval_report.json here
    return eval_harness.evaluate(clusters_path=clusters_path, verbose=False)


@pytest.fixture(scope="module")
def monkeypatch_module():
    from _pytest.monkeypatch import MonkeyPatch
    mp = MonkeyPatch()
    yield mp
    mp.undo()


def test_dataset_is_the_documented_size(frozen_clusters):
    members = {m for c in frozen_clusters for m in c["members"]}
    assert len(frozen_clusters) > 100
    assert len(members) < 7500  # background accounts mostly never form a candidate cluster


def test_every_hard_signal_ring_is_recovered(report):
    overall = report["overall"]
    assert overall["n_rings_hard"] == 40
    assert overall["hard_signal_recall"] == 1.0


def test_soft_signal_recall_matches_the_readme(report):
    overall = report["overall"]
    assert overall["n_rings_soft"] == 40
    assert overall["soft_signal_recall"] == pytest.approx(0.85, abs=0.001)


def test_at_most_one_confounder_is_wrongly_flagged(report):
    overall = report["overall"]
    assert overall["n_confounders"] == 40
    assert overall["confounder_false_positive_rate"] <= 0.025 + 1e-9


def test_cluster_level_precision_is_above_97_percent(report):
    assert report["overall"]["cluster_precision"] >= 0.97


def test_flagged_hard_stage_clusters_are_flagged_with_a_shared_device_or_instrument(frozen_clusters):
    for c in frozen_clusters:
        if c["detection_stage"] == "hard" and c["flagged"]:
            f = c["features"]
            assert f["shared_device"] or f["shared_instrument"]


def test_every_flagged_cluster_has_a_reason(frozen_clusters):
    flagged = [c for c in frozen_clusters if c["flagged"]]
    assert len(flagged) > 50
    assert all(c["filter_reason"] for c in flagged)


def test_pipeline_is_deterministic(frozen_clusters):
    from backend.pipeline.data_io import RAW_DIR
    from tests.conftest import run_stages_1_to_5
    again = run_stages_1_to_5(RAW_DIR)
    flag_sets = lambda cs: sorted(tuple(c["members"]) for c in cs if c["flagged"])
    assert flag_sets(again) == flag_sets(frozen_clusters)


def test_committed_eval_report_agrees_with_a_fresh_run(report):
    from backend.pipeline.data_io import PROCESSED_DIR
    stored = json.loads((PROCESSED_DIR / "eval_report.json").read_text())["overall"]
    fresh = report["overall"]
    for key in ("hard_signal_recall", "soft_signal_recall", "confounder_false_positive_rate", "cluster_precision"):
        assert fresh[key] == pytest.approx(stored[key]), key


def test_louvain_resolution_is_inert_on_the_synthetic_dataset():
    """A documented finding, not a desired property: the synthetic rings are so cleanly
    separable that Stage 3 finds the identical communities at any resolution from 0.1 to 4.0.
    If this ever fails, the dataset changed -- update the README's limitations note."""
    from backend.pipeline.clustering import stage3_soft_clusters
    from backend.pipeline.data_io import RAW_DIR, load_data
    from backend.pipeline.graph_build import build_graph
    G = build_graph(load_data(raw_dir=RAW_DIR, verbose=False))
    as_sets = lambda r: {frozenset(c) for c in stage3_soft_clusters(G, resolution=r)}
    assert as_sets(0.5) == as_sets(1.3) == as_sets(4.0)


def test_eval_report_rows_come_out_in_a_stable_order(report):
    """The harness once iterated sets, so every regeneration reordered the committed report."""
    for split in ("dev", "holdout"):
        for key, id_key in (("ring_detail", "ring_id"), ("confounder_detail", "confounder_id")):
            rows = report[split][key]
            hard_then_soft = [r[id_key] for r in rows]
            by_type = {}
            for r in rows:
                by_type.setdefault(r.get("type"), []).append(r[id_key])
            for ids in by_type.values():
                assert ids == sorted(ids), (split, key)
