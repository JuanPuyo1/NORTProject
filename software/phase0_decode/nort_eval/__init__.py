"""Shared Phase 0 evaluation harness.

Loaders, splits, significance tests, and the detection-floor injection live here
so the per-method scripts do not each invent a p-value.
"""

from nort_eval.stats import group_inference, permutation_p, subject_inference

__all__ = ["group_inference", "permutation_p", "subject_inference"]
