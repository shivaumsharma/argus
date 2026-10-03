"""The standing safeguard that no detection-time function reads ground truth,
run as part of the suite -- and a check that the safeguard itself can fail."""

import pytest

from backend import no_label_leakage_test as leakage


@pytest.fixture(autouse=True)
def _isolate_report(tmp_path, monkeypatch):
    monkeypatch.setattr(leakage, "PROCESSED_DIR", tmp_path)  # run() writes a JSON report; keep it out of data/


def test_no_detection_function_references_ground_truth():
    report = leakage.run(verbose=False)
    assert report["n_violations"] == 0
    assert report["n_checked"] >= 14


def test_the_scanner_actually_catches_a_leaky_function(monkeypatch):
    def leaky_feature(cluster):
        from backend.pipeline.data_io import GT_DIR  # a detector reading the answer key
        return GT_DIR

    monkeypatch.setattr(leakage, "CHECKED_FUNCTIONS", [("leaky", leaky_feature)])
    with pytest.raises(AssertionError, match="leakage detected"):
        leakage.run(verbose=False)
