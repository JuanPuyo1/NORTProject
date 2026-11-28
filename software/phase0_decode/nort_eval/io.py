"""Load ds003626 derivative epochs.

EEG files are ``*_eeg-epo.fif``. External channels, including the lip pair, are
``*_exg-epo.fif`` and are not part of the default download.
"""

from __future__ import annotations

from pathlib import Path

import mne
import numpy as np

from nort_eval.labels import assert_session_blocks

SESSIONS = (1, 2, 3)


def epoch_path(data_root: Path, subject: int, session: int, kind: str) -> Path:
    sub = f"sub-{subject:02d}"
    ses = f"ses-{session:02d}"
    if kind not in {"eeg", "exg"}:
        raise ValueError(f"kind must be eeg or exg, got {kind}")
    return data_root / "derivatives" / sub / ses / f"{sub}_{ses}_{kind}-epo.fif"


def events_path(data_root: Path, subject: int, session: int) -> Path:
    sub = f"sub-{subject:02d}"
    ses = f"ses-{session:02d}"
    return data_root / "derivatives" / sub / ses / f"{sub}_{ses}_events.dat"


def load_subject_epochs(
    data_root: Path,
    subject: int,
    kind: str = "eeg",
    check_blocks: bool = True,
):
    """Return X, events, meta, sfreq, times, channel names.

    ``meta`` rows are (subject, session). Events keep the file layout:
    column 1 is the word class and column 2 is the condition.
    """
    data_root = Path(data_root)
    X_list, y_list, meta, ch_names = [], [], [], None
    sfreq = times = None
    for session in SESSIONS:
        eeg_file = epoch_path(data_root, subject, session, kind)
        evt_file = events_path(data_root, subject, session)
        if not eeg_file.exists() or not evt_file.exists():
            raise FileNotFoundError(
                f"Missing {eeg_file.name} or {evt_file.name} under {data_root}. "
                "EXG epochs are a separate download: "
                "download_derivatives_capped.py --include-exg --budget-mode increment"
            )
        epochs = mne.read_epochs(eeg_file, preload=True, verbose="ERROR")
        events = np.load(evt_file, allow_pickle=True)
        session_name = f"sub-{subject:02d} ses-{session:02d}"
        if check_blocks:
            blocks = assert_session_blocks(events, session_name)
            if not blocks["canonical"]:
                print(
                    f"[nort_eval] {session_name} condition blocks {blocks['counts']} "
                    "(full session is pronounced 40, inner 80, visualized 80)",
                    flush=True,
                )
        if len(events) != len(epochs):
            raise AssertionError(
                f"{session_name}: {len(epochs)} {kind} epochs but {len(events)} event rows"
            )
        X_list.append(epochs.get_data(copy=True))
        y_list.append(np.asarray(events))
        meta.extend([(subject, session)] * len(events))
        sfreq = float(epochs.info["sfreq"])
        times = epochs.times.copy()
        ch_names = list(epochs.ch_names)
    return (
        np.concatenate(X_list, axis=0),
        np.concatenate(y_list, axis=0),
        np.asarray(meta, dtype=int),
        sfreq,
        times,
        ch_names,
    )
