"""Detection floor on real ds003626 epochs.

Inject a class-dependent 8–30 Hz desynchronization of known amplitude and score
it with the same leave-session-out split as Phase 0. The detection rule is
fixed: mean accuracy at the mean binomial threshold, at least 8 subjects clear
their own threshold, and the group sign-flip p is below 0.05.

Default decoder is band-power logistic regression, which is the one Adeika and
Osuagwu found able to see a 0.54 μV effect. EEGNet-8,2 is optional and slow;
their result says that configuration stays near chance up to 4.31 μV.

Example:
  python software/phase0_decode/scripts/run_detection_floor.py --subjects 1,2,3,4,5,6,7,8,9,10
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

_PKG = Path(__file__).resolve().parents[1]
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from nort_eval.inject import inject_erd
from nort_eval.io import load_subject_epochs
from nort_eval.labels import filter_trials
from nort_eval.linear import leave_session_out_bandpower
from nort_eval.preprocess import crop_time
from nort_eval.stats import detection_decision, group_inference, subject_inference

WINDOWS = {
    "phase0": (1.5, 3.5),
    "adeika": (1.0, 3.5),
}
DEFAULT_PEAKS = (0.0, 0.27, 0.54, 1.08, 2.16, 4.31)


def _parse_subjects(text: str) -> list[int]:
    return [int(part) for part in text.split(",") if part.strip()]


def _parse_peaks(text: str) -> list[float]:
    return [float(part) for part in text.split(",") if part.strip()]


def score_subject(X, y, meta, sfreq, times, ch_names, peak_uv, tmin, tmax, subject, seed):
    injected, info = inject_erd(
        X,
        y,
        sfreq=sfreq,
        times=times,
        ch_names=ch_names,
        peak_uv=peak_uv,
        tmin=tmin,
        tmax=tmax,
        subject_id=subject,
    )
    window = crop_time(injected, times, tmin, tmax)
    _folds, overall, y_true, y_pred = leave_session_out_bandpower(
        window, y, meta, sfreq, seed=seed
    )
    infer = subject_inference(
        y_true,
        y_pred,
        balanced_accuracy=overall["balanced_accuracy"],
        null_scores=None,
        n_classes=len(np.unique(y)),
    )
    return {
        "subject": int(subject),
        "injection": info,
        "overall": overall,
        "inference": infer,
    }


def main():
    parser = argparse.ArgumentParser(description="Measure the detection floor on ds003626 inner speech")
    parser.add_argument(
        "--data-root",
        default=str(Path(__file__).resolve().parents[3] / "projects" / "ds003626"),
    )
    parser.add_argument("--subjects", default="1,2,3,4,5,6,7,8,9,10")
    parser.add_argument("--condition", default="inner", choices=["inner", "pronounced", "visualized"])
    parser.add_argument("--task", default="4class", choices=["4class", "binary_up_down"])
    parser.add_argument("--window", default="adeika", choices=sorted(WINDOWS))
    parser.add_argument("--peaks", default=",".join(str(p) for p in DEFAULT_PEAKS))
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parents[3] / "results" / "phase-0" / "runs"),
    )
    args = parser.parse_args()

    subjects = _parse_subjects(args.subjects)
    peaks = _parse_peaks(args.peaks)
    tmin, tmax = WINDOWS[args.window]
    run_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + f"_detection_floor_bandpower_{args.condition}_{args.task}_{args.window}"
    )
    out_dir = Path(args.out_dir) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[floor] run_id={run_id} window={tmin}-{tmax}s peaks={peaks}", flush=True)

    loaded = []
    for subject in subjects:
        print(f"[floor] loading subject {subject:02d}", flush=True)
        X, Y, meta, sfreq, times, ch_names = load_subject_epochs(Path(args.data_root), subject, kind="eeg")
        X, y, meta, label_names = filter_trials(X, Y, meta, args.condition, args.task)
        loaded.append((subject, X, y, meta, sfreq, times, ch_names, label_names))
        print(f"[floor] subject={subject:02d} trials={len(y)} channels={len(ch_names)}", flush=True)

    n_classes = len(loaded[0][7])
    chance = 1.0 / n_classes
    cells = []
    for peak in peaks:
        rows = []
        for subject, X, y, meta, sfreq, times, ch_names, _names in loaded:
            row = score_subject(X, y, meta, sfreq, times, ch_names, peak, tmin, tmax, subject, args.seed)
            rows.append(row)
            print(
                f"[floor] peak={peak:.2f} sub-{subject:02d} "
                f"acc={row['overall']['accuracy']:.3f} "
                f"thr={row['inference']['binomial']['threshold_accuracy']:.3f} "
                f"depth={row['injection']['depth']:.3f}",
                flush=True,
            )
        accuracies = [r["overall"]["accuracy"] for r in rows]
        thresholds = [r["inference"]["binomial"]["threshold_accuracy"] for r in rows]
        balanced = [r["overall"]["balanced_accuracy"] for r in rows]
        group = group_inference(balanced, chance)
        decision = detection_decision(accuracies, thresholds, group["signflip_p_greater"])
        cells.append(
            {
                "peak_uv": float(peak),
                "subjects": rows,
                "group": group,
                "decision": decision,
            }
        )
        print(
            f"[floor] peak={peak:.2f} mean_acc={decision['mean_accuracy']:.3f} "
            f"n_clear={decision['n_clear']}/{decision['n_subjects']} "
            f"group_p={group['signflip_p_greater']:.4f} detected={decision['detected']}",
            flush=True,
        )

    detected_peaks = [c["peak_uv"] for c in cells if c["decision"]["detected"]]
    floor_uv = min(detected_peaks) if detected_peaks else None
    report = {
        "run_id": run_id,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "method": "bandpower_logreg_C0.1",
        "condition": args.condition,
        "task": args.task,
        "window_s": [tmin, tmax],
        "chance_accuracy": chance,
        "n_classes": n_classes,
        "subjects": subjects,
        "detection_floor_uv": floor_uv,
        "cells": cells,
        "notes": [
            "Injection scales the trial's own 8-30 Hz rhythm. It does not add a sine.",
            "Detection requires mean accuracy >= mean binomial threshold, >=8 subjects clear, group sign-flip p<0.05.",
            "EEGNet-8,2 is not in this default sweep. Adeika & Osuagwu found that configuration blind up to 4.31 uV.",
            "A floor measured here bounds this decoder and this effect, not every possible inner-speech feature.",
        ],
    }
    path = out_dir / "metrics.json"
    path.write_text(json.dumps(report, indent=2))
    summary = (
        f"run_id={run_id}\n"
        f"decoder=bandpower_logreg window={tmin}-{tmax}s condition={args.condition} task={args.task}\n"
        f"detection_floor_uv={floor_uv}\n"
        f"metrics={path}\n"
    )
    (out_dir / "summary.txt").write_text(summary)
    print(summary, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
