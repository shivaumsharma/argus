"""MLflow must show exactly the numbers the docs show, and say how each was produced."""

import pytest

from backend.log_experiments import EXTERNAL, SYNTHETIC, external_runs, log_all, synthetic_runs


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    store = tmp_path_factory.mktemp("mlruns")
    assert log_all(store, verbose=False)["skipped"] == 0
    again = log_all(store, verbose=False)
    assert again["logged"] == 0 and again["skipped"] == len(synthetic_runs() + external_runs())
    from mlflow import MlflowClient
    return MlflowClient(tracking_uri=store.resolve().as_uri())


def _run(client, experiment, name):
    exp = client.get_experiment_by_name(experiment)
    runs = [r for r in client.search_runs([exp.experiment_id]) if r.info.run_name == name]
    assert len(runs) == 1
    return runs[0]


@pytest.mark.parametrize("name, recall, precision, flagged", [
    ("yelpchi-grouping", 0.1698, 0.9921, 1143), ("elliptic-grouping", 0.2440, 0.7201, 829),
])
def test_headline_external_numbers(client, name, recall, precision, flagged):
    run = _run(client, EXTERNAL, name)
    assert run.data.metrics["recall"] == pytest.approx(recall, abs=1e-4)
    assert run.data.metrics["precision"] == pytest.approx(precision, abs=1e-4)
    assert run.data.metrics["accounts_flagged"] == flagged
    assert run.data.tags["flag_rule"] == "label_density"
    assert run.info.status == "FINISHED"


def test_elliptic_lift_matches_the_readme(client):
    assert _run(client, EXTERNAL, "elliptic-grouping").data.metrics["lift"] == pytest.approx(7.3, abs=0.05)


def test_synthetic_runs_and_sweep(client):
    overall = _run(client, SYNTHETIC, "detector-overall")
    assert overall.data.metrics["soft_signal_recall"] == 0.85
    assert overall.data.params["louvain_resolution"] == "1.3"
    assert overall.data.tags["flag_rule"] == "rules"
    sweep = client.get_metric_history(_run(client, EXTERNAL, "yelpchi-grouping").info.run_id, "sweep_recall")
    assert {m.step: m.value for m in sweep}[10] == 0.6729


def test_trained_models_are_logged_on_held_out_data():
    trained = [r for r in external_runs() if r["flag_rule"] == "trained_model"]
    assert len(trained) >= 6
    assert all(r["params"]["split"] in ("test", "holdout") for r in trained)
