"""Checks for the evaluation harness. No dataset required."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

_PKG = Path(__file__).resolve().parents[1]
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from nort_eval.inject import inject_erd
from nort_eval.labels import assert_session_blocks
from nort_eval.linear import log_bandpower
from nort_eval.preprocess import bandpass_then_crop, crop_time
from nort_eval.splits import assert_disjoint, permute_labels_within_session, trial_ids, within_subject_kfold
from nort_eval.stats import binomial_sf, binomial_threshold, group_inference, permutation_p

# Published leave-session-out balanced accuracies, subjects 01–08.
# Source: wiki/logs/2026-07-20-phase-0-fbcsp-findings.md
FBCSP_BINARY = [0.600, 0.550, 0.567, 0.467, 0.508, 0.546, 0.558, 0.530]
FBCSP_4CLASS = [0.265, 0.296, 0.278, 0.263, 0.221, 0.241, 0.267, 0.245]


def test_permutation_floor():
    p = permutation_p(0.60, [0.50] * 10)
    assert p["at_floor"] is True
    assert abs(p["p_value_ge_observed"] - (1 / 11)) < 1e-12
    assert p["p_floor"] > 0.05
    assert permutation_p(0.60, [])["p_value_ge_observed"] is None
    missed = permutation_p(0.55, [0.60, 0.40, 0.50])
    assert missed["n_null_ge_observed"] == 1
    assert abs(missed["p_value_ge_observed"] - (2 / 4)) < 1e-12


def test_binomial_threshold_can_clear_five_percent():
    # n=200, chance 0.25. The threshold must be a real accuracy, and a chance
    # score of 0.25 must not clear it.
    thr = binomial_threshold(200, 0.25)
    assert 0.25 < thr["threshold_accuracy"] < 0.5
    assert thr["tail_at_threshold"] <= 0.05
    assert binomial_sf(thr["min_correct"] - 1, 200, 0.25) > 0.05
    assert 50 < thr["min_correct"]


def test_group_signflip_on_published_fbcsp():
    binary = group_inference(FBCSP_BINARY, 0.50)
    four = group_inference(FBCSP_4CLASS, 0.25)
    assert binary["signflip_method"] == "exact_signflip"
    assert binary["signflip_draws"] == 256
    # Exact enumeration of the published vectors. These fractions are the
    # re-test recorded in wiki/logs/2026-11-28-week1-eval-harness.md.
    # Binary clears 0.05. Four-class does not. Neither value is 1/11.
    assert binary["n_subjects_above_chance"] == 7
    assert abs(binary["signflip_p_greater"] - (4 / 256)) < 1e-12
    assert four["n_subjects"] == 8
    assert abs(four["signflip_p_greater"] - (37 / 256)) < 1e-12
    print(
        f"published FBCSP binary signflip p={binary['signflip_p_greater']:.4f} "
        f"mean={binary['mean_balanced_accuracy']:.3f}"
    )
    print(
        f"published FBCSP 4-class signflip p={four['signflip_p_greater']:.4f} "
        f"mean={four['mean_balanced_accuracy']:.3f}"
    )


def test_blocks_and_splits():
    good = np.column_stack(
        [
            np.arange(200),
            np.resize(np.arange(4), 200),
            np.concatenate([np.zeros(40), np.ones(80), np.full(80, 2)]),
        ]
    )
    full = assert_session_blocks(good, "synthetic")
    assert full["canonical"] is True
    half_events = np.column_stack(
        [
            np.arange(100),
            np.resize(np.arange(4), 100),
            np.concatenate([np.zeros(20), np.ones(40), np.full(40, 2)]),
        ]
    )
    short = assert_session_blocks(half_events, "half")
    assert short["canonical"] is False
    assert short["counts"] == {"pronounced": 20, "inner": 40, "visualized": 40}
    bad = good.copy()
    bad[:, 2] = bad[::-1, 2]
    try:
        assert_session_blocks(bad, "reversed")
    except AssertionError:
        pass
    else:
        raise AssertionError("reversed condition order was accepted")
    y = np.array([0, 1, 0, 1, 0, 1, 0, 1, 0, 1])
    folds = within_subject_kfold(y, n_splits=5, seed=0)
    assert len(folds) == 5
    meta = np.array([[1, 1], [1, 1], [1, 2], [1, 2]])
    ids = trial_ids(meta)
    assert ids == ["01-01-0000", "01-01-0001", "01-02-0000", "01-02-0001"]
    assert_disjoint(np.array([0, 1]), np.array([2, 3]), ids)
    rng = np.random.default_rng(0)
    shuffled = permute_labels_within_session(np.array([0, 1, 0, 1]), meta, rng)
    assert sorted(shuffled[:2].tolist()) == [0, 1]


def test_filter_then_crop_keeps_length_and_injection_changes_power():
    sfreq = 128.0
    times = np.arange(-32, 224) / sfreq  # -0.25 .. just under 1.75
    rng = np.random.default_rng(1)
    X = rng.normal(scale=5.0, size=(8, 4, times.size))
    cropped = bandpass_then_crop(X, sfreq, times, 0.0, 1.0, 8.0, 30.0)
    expected = crop_time(X, times, 0.0, 1.0).shape[-1]
    assert cropped.shape[-1] == expected
    assert cropped.shape[-1] < X.shape[-1]
    y = np.array([0, 1, 0, 1, 0, 1, 0, 1])
    names = [f"A{i+1}" for i in range(4)]
    baseline, info0 = inject_erd(X, y, sfreq, times, names, 0.0, 0.0, 1.0, subject_id=1)
    shifted, info = inject_erd(X, y, sfreq, times, names, 4.0, 0.0, 1.0, subject_id=1)
    assert info0["depth"] == 0.0
    assert info["depth"] > 0.0
    assert np.allclose(baseline, X)
    window0 = crop_time(baseline, times, 0.0, 1.0)
    window1 = crop_time(shifted, times, 0.0, 1.0)
    f0 = log_bandpower(window0, sfreq)
    f1 = log_bandpower(window1, sfreq)
    gap0 = np.linalg.norm(f0[y == 0].mean(axis=0) - f0[y == 1].mean(axis=0))
    gap1 = np.linalg.norm(f1[y == 0].mean(axis=0) - f1[y == 1].mean(axis=0))
    assert gap1 > gap0


def main():
    test_permutation_floor()
    test_binomial_threshold_can_clear_five_percent()
    test_group_signflip_on_published_fbcsp()
    test_blocks_and_splits()
    test_filter_then_crop_keeps_length_and_injection_changes_power()
    print("nort_eval checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
