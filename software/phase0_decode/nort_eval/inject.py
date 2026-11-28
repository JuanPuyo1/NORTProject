"""Inject a class-dependent 8–30 Hz desynchronization into real epochs.

The ongoing rhythm is scaled down. Nothing synthetic is added, so the phase
and the spatial covariance of the recording stay those of the trial. Depth is
``peak_uv`` divided by the trial's own central 8–30 Hz standard deviation.
``peak_uv = 0`` returns a copy and is the no-injection control.

This is the measurement used for a detection floor. It is not a source model
of inner speech, and it is not a training set.
"""

from __future__ import annotations

import mne
import numpy as np

from nort_eval.preprocess import bandpass, crop_indices


def _electrode_xyz(ch_names: list[str]) -> tuple[np.ndarray, int]:
    montage = mne.channels.make_standard_montage("biosemi128")
    pos = montage.get_positions()["ch_pos"]
    lookup = {name.lower(): value for name, value in pos.items()}
    xyz = np.zeros((len(ch_names), 3), dtype=float)
    matched = 0
    for i, name in enumerate(ch_names):
        hit = lookup.get(name.lower())
        if hit is None:
            ang = 2.0 * np.pi * i / max(len(ch_names), 1)
            xyz[i] = (np.cos(ang), np.sin(ang), 0.2)
        else:
            xyz[i] = np.asarray(hit, dtype=float)
            matched += 1
    return xyz, matched


def class_topographies(ch_names: list[str], n_classes: int, subject_id: int) -> tuple[np.ndarray, np.ndarray]:
    """One spatial weight per class, max-normalized, plus the central-channel mask.

    The bump is rotated per subject and per class so the class-to-place mapping
    is not the same person to person. Channels that do not match the BioSemi
    128 montage fall back to a ring in channel-index order.
    """
    xyz, matched = _electrode_xyz(ch_names)
    norms = np.linalg.norm(xyz, axis=1, keepdims=True)
    unit = xyz / np.clip(norms, 1e-8, None)
    z = unit[:, 2]
    if matched >= 4:
        central = z >= np.quantile(z, 0.55)
    else:
        central = np.ones(len(ch_names), dtype=bool)
    patterns = np.zeros((n_classes, len(ch_names)), dtype=float)
    phase = (int(subject_id) % 10) * 0.7
    for c in range(n_classes):
        ang = phase + c * (2.0 * np.pi / max(n_classes, 1))
        target = np.array([0.45 * np.cos(ang), 0.45 * np.sin(ang), 0.85], dtype=float)
        target /= np.linalg.norm(target)
        weight = np.clip(unit @ target, 0.0, None) ** 2
        weight *= central
        peak = float(weight.max()) if weight.size else 0.0
        if peak > 0.0:
            weight = weight / peak
        patterns[c] = weight
    return patterns, central


def inject_erd(
    X: np.ndarray,
    y: np.ndarray,
    sfreq: float,
    times: np.ndarray,
    ch_names: list[str],
    peak_uv: float,
    tmin: float,
    tmax: float,
    subject_id: int = 0,
    fmin: float = 8.0,
    fmax: float = 30.0,
) -> tuple[np.ndarray, dict]:
    """Return a copy of ``X`` with a class-dependent 8–30 Hz power drop."""
    X = np.asarray(X, dtype=np.float64)
    y = np.asarray(y).astype(int)
    classes = np.unique(y)
    patterns, central = class_topographies(ch_names, int(classes.max()) + 1, subject_id)
    rhythm = bandpass(X, sfreq, fmin, fmax)
    start, end = crop_indices(times, tmin, tmax)
    central_idx = np.flatnonzero(central)
    if central_idx.size == 0:
        central_idx = np.arange(X.shape[1])
    sd = float(rhythm[:, central_idx, start:end].std(axis=-1).mean())
    if peak_uv <= 0.0 or sd <= 0.0:
        depth = 0.0
    else:
        depth = float(min(peak_uv / sd, 0.95))
    scaled = rhythm.copy()
    for trial, cls in enumerate(y):
        weight = patterns[int(cls)]
        scaled[trial] *= 1.0 - depth * weight[:, None]
    out = X - rhythm + scaled
    return out, {
        "peak_uv_requested": float(peak_uv),
        "central_8_30_sd_uv": sd,
        "depth": depth,
        "n_central_channels": int(central_idx.size),
        "n_classes": int(len(classes)),
    }
