"""Split construction with an overlap assertion and a stable trial-id hash."""

from __future__ import annotations

import hashlib

import numpy as np
from sklearn.model_selection import StratifiedKFold


def trial_ids(meta: np.ndarray) -> list[str]:
    """Ids from subject, session, and order within that session. Not from the label."""
    meta = np.asarray(meta)
    counts: dict[tuple[int, int], int] = {}
    ids = []
    for subject, session in meta[:, :2]:
        key = (int(subject), int(session))
        n = counts.get(key, 0)
        counts[key] = n + 1
        ids.append(f"{key[0]:02d}-{key[1]:02d}-{n:04d}")
    return ids


def split_hash(ids: list[str]) -> str:
    payload = "\n".join(sorted(ids))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def assert_disjoint(train_idx: np.ndarray, test_idx: np.ndarray, ids: list[str]) -> str:
    train_idx = np.asarray(train_idx, dtype=int)
    test_idx = np.asarray(test_idx, dtype=int)
    shared = set(train_idx.tolist()) & set(test_idx.tolist())
    if shared:
        raise AssertionError(f"Split shares trial positions {sorted(shared)[:5]}")
    train_ids = [ids[i] for i in train_idx]
    test_ids = [ids[i] for i in test_idx]
    if set(train_ids) & set(test_ids):
        raise AssertionError("Split shares trial ids")
    return split_hash(train_ids + test_ids)


def leave_session_out_masks(meta: np.ndarray):
    meta = np.asarray(meta)
    ids = trial_ids(meta)
    sessions = sorted(np.unique(meta[:, 1]).tolist())
    for test_ses in sessions:
        test_mask = meta[:, 1] == test_ses
        train_mask = ~test_mask
        train_idx = np.flatnonzero(train_mask)
        test_idx = np.flatnonzero(test_mask)
        digest = assert_disjoint(train_idx, test_idx, ids)
        yield int(test_ses), train_mask, test_mask, digest


def within_subject_kfold(y: np.ndarray, n_splits: int = 5, seed: int = 0):
    """Stratified trial folds. For the within-subject Adeika replication only."""
    y = np.asarray(y)
    if len(np.unique(y)) < 2:
        raise ValueError("K-fold needs at least two classes")
    splitter = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=seed)
    ids = [f"trial-{i:04d}" for i in range(len(y))]
    dummy = np.zeros(len(y))
    folds = []
    for fold_id, (train_idx, test_idx) in enumerate(splitter.split(dummy, y)):
        digest = assert_disjoint(train_idx, test_idx, ids)
        folds.append((fold_id, train_idx, test_idx, digest))
    return folds


def permute_labels_within_session(y: np.ndarray, meta: np.ndarray, rng) -> np.ndarray:
    y_perm = np.asarray(y).copy()
    meta = np.asarray(meta)
    for ses in np.unique(meta[:, 1]):
        idx = np.flatnonzero(meta[:, 1] == ses)
        y_perm[idx] = rng.permutation(y_perm[idx])
    return y_perm
