"""Filter the full epoch, then crop.

The derivatives already span about −0.5 s to 4.0 s. Band-passing the 2 s
analysis crop distorts the edges because the filter has no padding left.
"""

from __future__ import annotations

import warnings

import mne
import numpy as np


def crop_indices(times: np.ndarray, tmin: float, tmax: float) -> tuple[int, int]:
    start = int(np.searchsorted(times, tmin))
    end = int(np.searchsorted(times, tmax))
    if end <= start:
        raise ValueError(
            f"Empty crop [{tmin}, {tmax}] for times {float(times[0]):.3f}..{float(times[-1]):.3f}"
        )
    return start, end


def crop_time(X: np.ndarray, times: np.ndarray, tmin: float, tmax: float) -> np.ndarray:
    start, end = crop_indices(times, tmin, tmax)
    return X[..., start:end]


def bandpass(X: np.ndarray, sfreq: float, fmin: float, fmax: float) -> np.ndarray:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        filtered = mne.filter.filter_data(
            X, sfreq=sfreq, l_freq=fmin, h_freq=fmax, verbose="ERROR"
        )
    return filtered


def bandpass_then_crop(
    X: np.ndarray,
    sfreq: float,
    times: np.ndarray,
    tmin: float,
    tmax: float,
    fmin: float,
    fmax: float,
    dtype=np.float64,
) -> np.ndarray:
    filtered = bandpass(X, sfreq, fmin, fmax)
    return crop_time(filtered, times, tmin, tmax).astype(dtype, copy=False)
