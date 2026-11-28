"""Significance that is not capped by the number of label shuffles.

A permutation p-value with m shuffles cannot be smaller than 1/(m+1).
Ten shuffles therefore bottom out at 1/11 ≈ 0.091, which cannot clear 0.05
even when the real score beats every shuffle. The binomial threshold and the
group sign-flip test do not have that floor.
"""

from __future__ import annotations

import math

import numpy as np

SIGNFLIP_EXACT_LIMIT = 16


def permutation_p(observed: float, null_scores) -> dict:
    null = np.asarray([] if null_scores is None else null_scores, dtype=float)
    m = int(null.size)
    if m == 0:
        return {
            "p_value_ge_observed": None,
            "n_permutations": 0,
            "n_null_ge_observed": None,
            "p_floor": None,
            "at_floor": False,
            "resolution_note": "No permutations were run, so there is no permutation p-value.",
        }
    b = int(np.sum(null >= observed))
    floor = 1.0 / (1 + m)
    p = (1 + b) / (1 + m)
    at_floor = b == 0
    note = None
    if floor > 0.05:
        note = (
            f"With {m} permutations the smallest reportable p is {floor:.4f}. "
            "A value sitting on that floor means the real score beat every shuffle. "
            "It is not a test at alpha 0.05. Use the binomial threshold and the "
            "group sign-flip test."
        )
    return {
        "p_value_ge_observed": float(p),
        "n_permutations": m,
        "n_null_ge_observed": b,
        "p_floor": float(floor),
        "at_floor": bool(at_floor),
        "resolution_note": note,
    }


def _log_binom_pmf(i: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 0.0 if i == 0 else -math.inf
    if p >= 1.0:
        return 0.0 if i == n else -math.inf
    return (
        math.lgamma(n + 1)
        - math.lgamma(i + 1)
        - math.lgamma(n - i + 1)
        + i * math.log(p)
        + (n - i) * math.log(1.0 - p)
    )


def binomial_sf(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p)."""
    if n < 0:
        raise ValueError("n must be non-negative")
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    logs = [_log_binom_pmf(i, n, p) for i in range(k, n + 1)]
    finite = [v for v in logs if math.isfinite(v)]
    if not finite:
        return 0.0
    top = max(finite)
    total = math.exp(top) * sum(math.exp(v - top) for v in finite)
    return float(min(1.0, total))


def binomial_threshold(n_trials: int, chance: float, alpha: float = 0.05) -> dict:
    """Smallest proportion correct whose one-sided binomial p is at most alpha.

    This is the Combrisson & Jerbi threshold: it uses the trial count, not the
    number of label shuffles.
    """
    n = int(n_trials)
    if n <= 0:
        raise ValueError("n_trials must be positive")
    if not 0.0 < chance < 1.0:
        raise ValueError("chance must be between 0 and 1")
    k_star = n + 1
    for k in range(0, n + 1):
        if binomial_sf(k, n, chance) <= alpha:
            k_star = k
            break
    if k_star > n:
        k_star = n
    return {
        "n_trials": n,
        "chance": float(chance),
        "alpha": float(alpha),
        "min_correct": int(k_star),
        "threshold_accuracy": float(k_star / n),
        "tail_at_threshold": float(binomial_sf(k_star, n, chance)),
    }


def subject_inference(
    y_true,
    y_pred,
    balanced_accuracy: float,
    null_scores,
    n_classes: int,
    alpha: float = 0.05,
) -> dict:
    y_true = np.asarray(y_true)
    y_pred = np.asarray(y_pred)
    n = int(y_true.shape[0])
    n_correct = int(np.sum(y_true == y_pred))
    chance = 1.0 / int(n_classes)
    threshold = binomial_threshold(n, chance, alpha=alpha)
    accuracy = float(n_correct / n) if n else float("nan")
    perm = permutation_p(balanced_accuracy, null_scores)
    return {
        "permutation": perm,
        "binomial": {
            **threshold,
            "n_correct": n_correct,
            "accuracy": accuracy,
            "exceeds_threshold": bool(n_correct >= threshold["min_correct"]),
        },
    }


def group_inference(subject_balanced_accuracies, chance: float, n_signflip: int = 20000, seed: int = 0) -> dict:
    """One-sided sign-flip test that the subject means sit above chance.

    Exact for up to 16 subjects. This uses the subject scores already in hand.
    It does not retrain a decoder, and its smallest p is 1/2^n, not 1/11.
    """
    scores = np.asarray(subject_balanced_accuracies, dtype=float)
    if scores.ndim != 1 or scores.size == 0:
        raise ValueError("subject_balanced_accuracies must be a non-empty vector")
    deltas = scores - float(chance)
    observed = float(deltas.sum())
    n = int(scores.size)
    if n <= SIGNFLIP_EXACT_LIMIT:
        count = 0
        total = 1 << n
        for mask in range(total):
            signed = 0.0
            for i in range(n):
                sign = -1.0 if (mask >> i) & 1 else 1.0
                signed += sign * float(deltas[i])
            if signed >= observed - 1e-12:
                count += 1
        p = count / total
        method = "exact_signflip"
        draws = total
    else:
        rng = np.random.default_rng(seed)
        signs = rng.choice(np.array([-1.0, 1.0]), size=(n_signflip, n))
        null = signs @ deltas
        count = int(np.sum(null >= observed - 1e-12))
        p = (1 + count) / (1 + n_signflip)
        method = "monte_carlo_signflip"
        draws = n_signflip
    return {
        "n_subjects": n,
        "chance": float(chance),
        "mean_balanced_accuracy": float(scores.mean()),
        "std_balanced_accuracy": float(scores.std()),
        "n_subjects_above_chance": int(np.sum(scores > chance)),
        "signflip_p_greater": float(p),
        "signflip_method": method,
        "signflip_draws": int(draws),
    }


def detection_decision(
    accuracies,
    thresholds,
    group_p: float,
    min_subjects_clear: int = 8,
    alpha: float = 0.05,
) -> dict:
    """Adeika & Osuagwu detection rule, fixed before looking at the sweep.

    Mean accuracy at or above the mean per-subject binomial threshold, at least
    eight subjects each clear their own threshold, and the group test is below alpha.
    """
    acc = np.asarray(accuracies, dtype=float)
    thr = np.asarray(thresholds, dtype=float)
    if acc.shape != thr.shape or acc.size == 0:
        raise ValueError("accuracies and thresholds must be the same non-empty shape")
    n_clear = int(np.sum(acc >= thr))
    mean_acc = float(acc.mean())
    mean_thr = float(thr.mean())
    enough_subjects = int(acc.size) >= int(min_subjects_clear)
    detected = bool(
        enough_subjects
        and mean_acc >= mean_thr
        and n_clear >= int(min_subjects_clear)
        and float(group_p) < float(alpha)
    )
    return {
        "n_subjects": int(acc.size),
        "n_clear": n_clear,
        "min_subjects_clear": int(min_subjects_clear),
        "mean_accuracy": mean_acc,
        "mean_threshold": mean_thr,
        "group_p": float(group_p),
        "alpha": float(alpha),
        "enough_subjects": enough_subjects,
        "detected": detected,
    }
