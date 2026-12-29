"""
Logs the stored training and evaluation results to MLflow. Nothing is retrained: every number is
read from data/processed/*.json, so MLflow always shows what the docs show.

Run:  python -m backend.log_experiments
View: mlflow ui --backend-store-uri ./mlruns   (set MLFLOW_ALLOW_FILE_STORE=true first)

Each run is tagged with how its flags were chosen:
  rules         the detector's own rules, labels never read
  label_density a group is flagged when over half its members are labelled fraud, so precision is
                high by design. These runs measure the grouping, not a detector you could deploy.
  trained_model a classifier trained on a separate split and scored on held-out data
"""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path

from .pipeline import confounder_filter as rules
from .pipeline.clustering import LOUVAIN_RESOLUTION
from .pipeline.data_io import PROCESSED_DIR, ROOT

STORE = ROOT / "mlruns"
SYNTHETIC, EXTERNAL = "argus-synthetic", "argus-external-validation"


def _load(name: str) -> dict:
    return json.loads((PROCESSED_DIR / name).read_text(encoding="utf-8"))


def _numbers(d: dict) -> dict:
    return {k: v for k, v in d.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}


def _run(experiment, name, source, flag_rule, metrics, params=None, sweep=()) -> dict:
    return {"experiment": experiment, "name": name, "source": source, "flag_rule": flag_rule,
            "metrics": _numbers(metrics), "params": params or {}, "sweep": list(sweep)}


def synthetic_runs() -> list[dict]:
    report = _load("eval_report.json")
    params = {"louvain_resolution": LOUVAIN_RESOLUTION, **{k: v[0] for k, v in rules.TUNABLE_PARAMETERS.items()}}
    return [_run(SYNTHETIC, f"detector-{split}", "eval_report.json", "rules", report[split], {**params, "split": split})
            for split in ("dev", "holdout", "overall")]


def external_runs() -> list[dict]:
    source = "external_validation.json"
    report = _load(source)
    runs = []

    for key in ("yelpchi", "amazon"):
        d = report[key]
        metrics = {"recall": d["fraud_recall"], "precision": d["flagged_cluster_precision"],
                   "lift": d["lift_over_base_rate"], "base_rate": d["base_fraud_rate"],
                   "accounts_flagged": d["captured_total_nodes"], "groups_flagged": d["n_flagged"], "accounts": d["n_nodes"]}
        runs.append(_run(EXTERNAL, f"{key}-grouping", source, "label_density", metrics,
                         {"dataset": d["dataset"], "louvain_resolution": LOUVAIN_RESOLUTION, "flag_threshold": 0.5},
                         d["threshold_sweep"]))
        b = report["behavioral_scoring"][key]
        for model in ("logistic_regression", "xgboost"):
            chosen = b[f"{model}_model"]
            test = b["methods"][model]["test_result_at_dev_chosen_threshold"]
            runs.append(_run(EXTERNAL, f"{key}-{model}", source, "trained_model",
                             {"recall": test["recall"], "precision": test["precision"], "dev_auc": chosen["dev_auc"],
                              "accounts_flagged": test["captured_total"], "groups_flagged": test["n_flagged"]},
                             {"dataset": d["dataset"], "split": "test", "threshold": test["threshold"],
                              **chosen["chosen_hyperparameters"]}))

    d = report["elliptic"]
    soft = d["soft"]
    runs.append(_run(EXTERNAL, "elliptic-grouping", source, "label_density",
                     {"recall": soft["recall"], "precision": soft["precision"], "base_rate": d["base_rate"],
                      "lift": soft["precision"] / d["base_rate"], "accounts_flagged": soft["n_captured"],
                      "groups_flagged": soft["n_flagged"], "accounts": d["n_nodes"]},
                     {"dataset": "Elliptic", "louvain_resolution": LOUVAIN_RESOLUTION, "flag_threshold": 0.5},
                     d["soft_threshold_sweep"]))
    check = d["label_blind_classifier_check"]
    classifier = check["graph_blind_ensemble_check"]["classifier_alone"]
    xgb = check["xgboost_model"]
    runs.append(_run(EXTERNAL, "elliptic-xgboost", source, "trained_model",
                     {"recall": classifier["recall"], "precision": classifier["precision"], "dev_auc": xgb["dev_auc"],
                      "accounts_flagged": classifier["n_flagged"]},
                     {"dataset": "Elliptic", "split": "test", "threshold": classifier["threshold"], **xgb["chosen_params"]}))

    d = _load("ctu13_validation.json")
    runs.append(_run(EXTERNAL, "ctu13-grouping", "ctu13_validation.json", "label_density",
                     {"recall": d["stage3_soft"]["recall"], "precision": d["stage3_soft"]["precision"],
                      "base_rate": d["base_rate"], "groups_flagged": d["stage3_soft"]["n_flagged"],
                      "accounts": d["n_hosts_total"]},
                     {"dataset": "CTU-13", "louvain_resolution": LOUVAIN_RESOLUTION, "flag_threshold": 0.5},
                     d["threshold_sweep"]))
    d = _load("ulb_validation.json")
    runs.append(_run(EXTERNAL, "ulb-xgboost", "ulb_validation.json", "trained_model", d["holdout"],
                     {"dataset": d["dataset"], "split": "holdout"}))

    d = _load("ieee_cis_validation.json")
    runs.append(_run(EXTERNAL, "ieee-cis-xgboost", "ieee_cis_validation.json", "trained_model", d["holdout"],
                     {"dataset": "IEEE-CIS", "split": "holdout"}))
    d = _load("ieee_cis_graph_validation.json")
    runs.append(_run(EXTERNAL, "ieee-cis-grouping", "ieee_cis_graph_validation.json", "label_density",
                     {"recall": d["fraud_recall"], "precision": d["flagged_cluster_precision"],
                      "lift": d["lift_over_base_rate"], "base_rate": d["base_fraud_rate"],
                      "accounts_flagged": d["captured_total_nodes"], "groups_flagged": d["n_flagged"]},
                     {"dataset": "IEEE-CIS", "louvain_resolution": LOUVAIN_RESOLUTION, "flag_threshold": 0.5},
                     d["threshold_sweep"]))
    return runs


def log_all(store: Path = STORE, verbose: bool = True) -> dict:
    """Logs every run not logged yet. A run is logged again only if its stored numbers changed."""
    os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
    from mlflow import MlflowClient

    client = MlflowClient(tracking_uri=Path(store).resolve().as_uri())
    counts = {"logged": 0, "skipped": 0}
    for run in synthetic_runs() + external_runs():
        found = client.get_experiment_by_name(run["experiment"])
        experiment_id = found.experiment_id if found else client.create_experiment(run["experiment"])
        fingerprint = hashlib.sha256(json.dumps(run, sort_keys=True).encode()).hexdigest()[:16]
        if client.search_runs([experiment_id], f"tags.fingerprint = '{fingerprint}' and attributes.status = 'FINISHED'",
                              max_results=1):
            counts["skipped"] += 1
            continue
        run_id = client.create_run(experiment_id, run_name=run["name"], tags={
            "flag_rule": run["flag_rule"], "source": f"data/processed/{run['source']}", "fingerprint": fingerprint}).info.run_id
        for k, v in run["params"].items():
            client.log_param(run_id, k, v)
        for k, v in run["metrics"].items():
            client.log_metric(run_id, k, v)
        for point in run["sweep"]:  # charted against the threshold, as a whole-number percent
            for k in ("recall", "precision"):
                if point[k] is not None and math.isfinite(point[k]):
                    client.log_metric(run_id, f"sweep_{k}", point[k], step=round(point["threshold"] * 100))
        client.set_terminated(run_id)
        counts["logged"] += 1
        if verbose:
            shown = ", ".join(f"{k}={run['metrics'][k]:.3f}" for k in ("recall", "precision") if k in run["metrics"])
            print(f"  {run['experiment']}/{run['name']} [{run['flag_rule']}] {shown}")
    if verbose:
        print(f"{counts['logged']} runs logged, {counts['skipped']} already there -> {store}")
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", type=Path, default=STORE)
    log_all(parser.parse_args().store)
