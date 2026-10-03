"""The adversarial-evasion test generator and its three headline findings.

The structural tests guard the generator itself -- an earlier draft never
created a referral_claim session, which silently capped suspicion_score and
produced a misleading result, so that is asserted explicitly."""

import pytest

from backend import adversarial_evasion as ev
from backend.pipeline.data_io import RAW_DIR


def _devices(ring):
    by_user = {a["user_id"]: a["device_fingerprint_id"] for a in ring["accounts"]}
    return by_user


def test_pods_share_a_device_inside_and_never_across():
    ring = ev.build_fragmented_ring("T", seed=1, n_pods=3)
    assert sorted(ring["pod_sizes"]) == [4, 4, 4]
    devices = _devices(ring)
    members = ring["members"]
    for pod in range(3):
        pod_devices = {devices[m] for m in members[pod * 4:(pod + 1) * 4]}
        assert len(pod_devices) == 1
    assert len(set(devices.values())) == 3


def test_full_atomization_gives_every_account_its_own_device():
    ring = ev.build_fragmented_ring("T", seed=1, n_pods=12)
    assert len(set(_devices(ring).values())) == 12


def test_uneven_split_still_covers_every_member():
    ring = ev.build_fragmented_ring("T", seed=1, n_pods=5)
    assert sum(ring["pod_sizes"]) == ev.RING_SIZE
    assert len(ring["accounts"]) == ev.RING_SIZE


def test_shared_subnet_option_controls_whether_ips_share_a_prefix():
    prefix = lambda ring: {a["ip_address_at_signup"].rsplit(".", 1)[0] for a in ring["accounts"]}
    assert len(prefix(ev.build_fragmented_ring("T", seed=2, n_pods=12, shared_subnet=True))) == 1
    assert len(prefix(ev.build_fragmented_ring("T", seed=2, n_pods=12, shared_subnet=False))) > 6


def test_every_member_has_a_referral_claim_session_so_claim_then_dormant_is_measurable():
    ring = ev.build_fragmented_ring("T", seed=3, n_pods=4)
    claimed = {s["user_id"] for s in ring["sessions"] if s["action_type"] == "referral_claim"}
    assert claimed == set(ring["members"])


@pytest.mark.slow
@pytest.mark.parametrize("n_pods,subnet,expected_recall", [
    (6, False, 1.0),    # tactic 1: pairs-only pods are still caught
    (12, False, 0.0),   # the real blind spot: zero shared attributes of any kind
    (12, True, 1.0),    # a shared IP subnet alone is enough for Stage 3 to recover the ring
])
def test_headline_findings_hold_end_to_end(n_pods, subnet, expected_recall):
    result = ev.sweep(pod_counts=(n_pods,), shared_subnet=subnet, stagger_days=0, verbose=False)[0]
    assert result["recall"] == expected_recall
