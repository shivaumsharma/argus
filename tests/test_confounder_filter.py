"""Stage 5 decision rules, tested directly with hand-built feature dicts.

The filter has three branches with a deliberate asymmetry that several earlier
findings in this project hinge on: the shared-device branch flags by default
(unless 3/3 organic checks pass), while the soft-only branch does NOT flag by
default (it needs real suspicion evidence). These tests pin that behavior so a
future threshold change can't silently flip it."""

import copy

import pytest

from backend.pipeline import confounder_filter as cf
from backend.pipeline.confounder_filter import evaluate_cluster

# A feature dict with no evidence either way: not spread out, no engagement,
# order/claim data missing, mid-length signup window (neither burst nor spread).
NEUTRAL = {
    "signup_span_days": 10, "order_value_cv": None, "post_signup_engagement": 0.0,
    "claim_then_dormant_frac": None, "bonus_claim_velocity_hours": None,
    "shared_device": False, "shared_instrument": False,
}
ORGANIC = {"signup_span_days": 60, "order_value_cv": 0.5, "post_signup_engagement": 3.0}
SUSPICIOUS = {"signup_span_days": 1, "order_value_cv": 0.02, "claim_then_dormant_frac": 1.0,
              "bonus_claim_velocity_hours": 2}


def feats(**overrides):
    return {**NEUTRAL, **overrides}


def test_shared_instrument_always_flags_even_when_fully_organic():
    v = evaluate_cluster(feats(shared_instrument=True, **ORGANIC))
    assert v["flagged"] is True
    assert v["organic_score"] == 3


def test_shared_device_clears_only_when_all_three_organic_checks_pass():
    assert evaluate_cluster(feats(shared_device=True, **ORGANIC))["flagged"] is False
    two_of_three = {**ORGANIC, "post_signup_engagement": 0.0}
    assert evaluate_cluster(feats(shared_device=True, **two_of_three))["flagged"] is True


def test_shared_device_threshold_is_overridable():
    two_of_three = {**ORGANIC, "post_signup_engagement": 0.0}
    v = evaluate_cluster(feats(shared_device=True, **two_of_three), device_clear_organic_threshold=2)
    assert v["flagged"] is False


def test_soft_only_clears_at_two_organic_checks():
    two_of_three = {**ORGANIC, "post_signup_engagement": 0.0}
    assert evaluate_cluster(feats(**two_of_three))["flagged"] is False


def test_soft_only_flags_at_three_suspicion_signals():
    v = evaluate_cluster(feats(**SUSPICIOUS))
    assert v["flagged"] is True
    assert v["suspicion_score"] == 4


def test_soft_only_ambiguous_evidence_is_not_flagged():
    one_organic_two_suspicious = feats(signup_span_days=1, order_value_cv=0.02)
    v = evaluate_cluster(one_organic_two_suspicious)
    assert v["suspicion_score"] == 2 and v["organic_score"] == 0
    assert v["flagged"] is False
    assert "insufficient" in v["reason"].lower()


def test_same_ambiguous_evidence_flags_on_device_branch_but_not_soft_branch():
    ambiguous = {"signup_span_days": 1, "order_value_cv": 0.02}
    assert evaluate_cluster(feats(shared_device=True, **ambiguous))["flagged"] is True
    assert evaluate_cluster(feats(**ambiguous))["flagged"] is False


def test_missing_claim_and_order_data_contributes_no_evidence_and_does_not_crash():
    v = evaluate_cluster(feats(signup_span_days=1))
    assert v["suspicion_score"] == 1  # only the burst signal; None fields add nothing
    assert v["organic_score"] == 0


def test_every_verdict_carries_a_plain_english_reason():
    cases = [feats(shared_instrument=True), feats(shared_device=True), feats(shared_device=True, **ORGANIC),
             feats(**ORGANIC), feats(**SUSPICIOUS), feats()]
    for case in cases:
        reason = evaluate_cluster(case)["reason"]
        assert isinstance(reason, str) and len(reason) > 30


def test_evaluate_is_pure():
    f = feats(shared_device=True, **ORGANIC)
    before = copy.deepcopy(f)
    assert evaluate_cluster(f) == evaluate_cluster(f)
    assert f == before


def test_tunable_parameter_table_matches_production_constants():
    assert cf.TUNABLE_PARAMETERS["spread_out_days"][0] == cf.SPREAD_OUT_DAYS
    assert cf.TUNABLE_PARAMETERS["device_clear_organic_threshold"][0] == cf.DEVICE_CLEAR_ORGANIC_THRESHOLD
    for name, (default, lo, hi, _step) in cf.TUNABLE_PARAMETERS.items():
        assert lo <= default <= hi, name
