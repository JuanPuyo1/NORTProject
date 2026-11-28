"""Leave-session-out linear decoder used by the detection-floor sweep.

Log band power and L2 logistic regression with C fixed at 0.1. No model
selection, so the validation set is not required. The scaler is fit on the
training sessions only.
"""

from __future__ import annotations

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, confusion_matrix, f1_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from nort_eval.splits import leave_session_out_masks


def log_bandpower(X: np.ndarray, sfreq: float, bands=((8.0, 30.0),)) -> np.ndarray:
    n_times = X.shape[-1]
    freqs = np.fft.rfftfreq(n_times, d=1.0 / float(sfreq))
    spectra = np.abs(np.fft.rfft(X, axis=-1)) ** 2
    feats = []
    for lo, hi in bands:
        idx = (freqs >= lo) & (freqs < hi)
        if not np.any(idx):
            raise ValueError(f"No frequency bins in {lo}-{hi} Hz at sfreq={sfreq} n_times={n_times}")
        feats.append(spectra[:, :, idx].mean(axis=-1))
    return np.log(np.concatenate(feats, axis=1) + 1e-12)


def _pipeline(seed: int) -> Pipeline:
    return Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "clf",
                LogisticRegression(
                    C=0.1,
                    max_iter=500,
                    solver="lbfgs",
                    random_state=seed,
                ),
            ),
        ]
    )


def leave_session_out_bandpower(X, y, meta, sfreq: float, seed: int = 0, bands=((8.0, 30.0),)):
    features = log_bandpower(X, sfreq, bands=bands)
    y = np.asarray(y).astype(int)
    folds = []
    y_true_all, y_pred_all = [], []
    for test_ses, train_mask, test_mask, digest in leave_session_out_masks(meta):
        if len(np.unique(y[train_mask])) < 2 or int(test_mask.sum()) == 0:
            continue
        pipe = _pipeline(seed)
        pipe.fit(features[train_mask], y[train_mask])
        pred = pipe.predict(features[test_mask])
        yt = y[test_mask]
        folds.append(
            {
                "test_session": int(test_ses),
                "n_train": int(train_mask.sum()),
                "n_test": int(test_mask.sum()),
                "split_hash": digest,
                "accuracy": float(accuracy_score(yt, pred)),
                "balanced_accuracy": float(balanced_accuracy_score(yt, pred)),
            }
        )
        y_true_all.append(yt)
        y_pred_all.append(pred)
    y_true = np.concatenate(y_true_all)
    y_pred = np.concatenate(y_pred_all)
    overall = {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
        "macro_f1": float(f1_score(y_true, y_pred, average="macro")),
        "confusion_matrix": confusion_matrix(y_true, y_pred).tolist(),
        "n_trials": int(len(y_true)),
    }
    return folds, overall, y_true, y_pred
