"""Phase 0 / Jev track: TypeSafe Jev as an inner-speech classifier on FBCSP features.

Per leave-session-out fold (per subject):
  FBCSP fit on train sessions -> SelectKBest -> z-score -> 5 named buckets.
  z-scoring is per session by default (label-free; removes session drift, the same
  thing a running baseline does online) or against the train fold (--norm train).

Classifiers compared on identical features:
  jev_zero_shot   J1 negative control: only the trial's buckets, Choice over the words.
  jev_prototypes  J2: for each feature, how each class mean ranks against the other
                  classes (train sessions only), Choice over neutral profile names.
  lda             shrinkage LDA on the continuous z-scored features.
  centroid_codes  nearest class-median bucket profile (L1).
  rank_vote       code version of the J2 rule: each feature's signed bucket votes for
                  the class ranked highest (positive) or lowest (negative).

Null: labels permuted within session, full fold pipeline re-run. Baselines use
--n-permutations; Jev methods use --jev-permutations (each costs one request per trial,
and gateway throughput is ~1 request/s). Every method also gets an exact one-sided
binomial test of accuracy against chance.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

_PKG = Path(__file__).resolve().parents[1]
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

import mne
import numpy as np
from scipy.stats import binomtest

from nort_eval.stats import permutation_p
from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
from sklearn.feature_selection import SelectKBest, f_classif
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    confusion_matrix,
    f1_score,
)
from sklearn.utils import check_random_state

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS.parents[1]))

import run_fbcsp_lda as fb  # noqa: E402
from phase0_decode.jev_client import JevClient  # noqa: E402

LEVELS = ["very low", "low", "typical", "high", "very high"]
LEVEL_EDGES = np.array([-1.5, -0.5, 0.5, 1.5])
BAND_NAMES = {
    (4.0, 8.0): "theta 4-8 Hz",
    (8.0, 12.0): "alpha 8-12 Hz",
    (12.0, 16.0): "low beta 12-16 Hz",
    (16.0, 20.0): "beta 16-20 Hz",
    (20.0, 24.0): "beta 20-24 Hz",
    (24.0, 28.0): "high beta 24-28 Hz",
    (28.0, 32.0): "high beta 28-32 Hz",
}
WORD_GLOSS = {"arriba": "up", "abajo": "down", "derecha": "right", "izquierda": "left"}
METHODS = ("jev_zero_shot", "jev_prototypes", "lda", "centroid_codes", "rank_vote")
RANK_LEVELS = {
    2: ["lower", "higher"],
    4: ["lowest", "second lowest", "second highest", "highest"],
}

ZERO_SHOT_INSTRUCTIONS = (
    "`trial` describes one EEG trial recorded while a person silently said one Spanish "
    "direction word in their head (inner speech, no movement). Each entry is the log-power "
    "of one spatially filtered EEG component in one frequency band, relative to that "
    "person's typical level. Which word was the person thinking?"
)
PROTOTYPE_INSTRUCTIONS = (
    "`profiles` says, for each feature, whether that class of EEG trial averages higher or "
    "lower on the feature than the other classes. `trial` gives one new trial's level on "
    "the same features, relative to the typical level. A high level on a feature supports "
    "the profile that ranks highest on it; a low level supports the profile that ranks "
    "lowest; a typical level supports none. Which profile in `profiles` does `trial` "
    "support most overall?"
)


@dataclass
class RunConfig:
    data_root: str
    subjects: list
    condition: str
    task: str
    tmin: float
    tmax: float
    n_components: int
    n_features: int
    norm: str
    methods: list
    n_permutations: int
    jev_permutations: int
    workers: int
    seed: int
    run_id: str


def feature_names(bands, n_components, n_classes):
    names = []
    per_model = n_components
    n_models = 1 if n_classes == 2 else n_classes
    for band in bands:
        band_name = BAND_NAMES.get(tuple(band), f"{band[0]:g}-{band[1]:g} Hz")
        for m in range(n_models):
            for c in range(per_model):
                suffix = f"filter {c + 1}" if n_models == 1 else f"filter {m + 1}.{c + 1}"
                names.append(f"{band_name}, {suffix}")
    return names


def bucketize(z):
    return np.digitize(z, LEVEL_EDGES)


def describe(codes, names):
    return {name: LEVELS[int(code)] for name, code in zip(names, codes)}


def _zscore(F, groups):
    Z = np.empty_like(F)
    for g in np.unique(groups):
        rows = groups == g
        Z[rows] = (F[rows] - F[rows].mean(axis=0)) / (F[rows].std(axis=0) + 1e-12)
    return Z


def build_fold_features(X_banks, y, meta, train_mask, test_mask, cfg, names_all):
    n_classes = len(np.unique(y))
    fbcsp = fb.FilterBankCSP(n_components=cfg.n_components, n_classes=n_classes)
    f_train = fbcsp.fit_transform(fb.index_banks(X_banks, train_mask), y[train_mask])
    f_test = fbcsp.transform(fb.index_banks(X_banks, test_mask))
    if cfg.norm == "session":
        f_train = _zscore(f_train, meta[train_mask, 1])
        f_test = _zscore(f_test, meta[test_mask, 1])
    selector = SelectKBest(f_classif, k=min(cfg.n_features, f_train.shape[1]))
    selector.fit(f_train, y[train_mask])
    idx = selector.get_support(indices=True)
    mu = f_train[:, idx].mean(axis=0)
    sd = f_train[:, idx].std(axis=0) + 1e-12
    z_train = (f_train[:, idx] - mu) / sd
    z_test = (f_test[:, idx] - mu) / sd
    return z_train, z_test, [names_all[i] for i in idx]


def class_prototypes(codes_train, y_train, classes):
    return {c: np.round(np.median(codes_train[y_train == c], axis=0)).astype(int) for c in classes}


def class_ranks(z_train, y_train, classes):
    """rank[c][f] in 0..n_classes-1: position of class c's mean on feature f (0 = lowest)."""
    means = np.stack([z_train[y_train == c].mean(axis=0) for c in classes])
    order = means.argsort(axis=0).argsort(axis=0)
    return {c: order[i] for i, c in enumerate(classes)}


def describe_ranks(ranks, names, n_classes):
    levels = RANK_LEVELS[n_classes]
    return {name: levels[int(r)] for name, r in zip(names, ranks)}


def jev_predict(client, cfg, codes_test, names, ranks, classes, label_names, profile_ids, pool):
    """Return {method: (pred, proba, confidence)} for the Jev methods requested."""
    out = {}
    if "jev_zero_shot" in cfg.methods:
        criteria = {label_names[c]: f'the word "{label_names[c]}" ({WORD_GLOSS[label_names[c]]})' for c in classes}
        question = {"type": "choice", "instructions": ZERO_SHOT_INSTRUCTIONS, "criteria": criteria}

        def ask_zero(codes):
            return client.system_one({"trial": describe(codes, names)}, {"label": question})["answers"]["label"]

        answers = list(pool.map(ask_zero, codes_test))
        name_to_class = {label_names[c]: c for c in classes}
        out["jev_zero_shot"] = _collect(answers, name_to_class, classes, label_names)

    if "jev_prototypes" in cfg.methods:
        profiles = {profile_ids[c]: describe_ranks(ranks[c], names, len(classes)) for c in classes}
        question = {
            "type": "choice",
            "instructions": PROTOTYPE_INSTRUCTIONS,
            "criteria": {profile_ids[c]: None for c in classes},
        }

        def ask_proto(codes):
            state = {"profiles": profiles, "trial": describe(codes, names)}
            return client.system_one(state, {"profile": question})["answers"]["profile"]

        answers = list(pool.map(ask_proto, codes_test))
        id_to_class = {profile_ids[c]: c for c in classes}
        out["jev_prototypes"] = _collect(answers, id_to_class, classes, profile_ids)
    return out


def _collect(answers, key_to_class, classes, key_of):
    pred = np.array([key_to_class[a["choice"]] for a in answers], dtype=int)
    proba = np.array([[float(a["probabilities"].get(key_of[c], 0.0)) for c in classes] for a in answers])
    conf = np.array([float(a.get("confidence", np.nan)) for a in answers])
    return pred, proba, conf


def baseline_predict(cfg, z_train, y_train, z_test, codes_test, protos, ranks, classes):
    out = {}
    if "rank_vote" in cfg.methods:
        centered = np.stack([ranks[c] for c in classes]) - (len(classes) - 1) / 2.0
        votes = (codes_test - 2) @ centered.T
        out["rank_vote"] = (np.asarray(classes)[votes.argmax(axis=1)], None, None)
    if "lda" in cfg.methods:
        lda = LinearDiscriminantAnalysis(solver="lsqr", shrinkage="auto").fit(z_train, y_train)
        out["lda"] = (lda.predict(z_test), lda.predict_proba(z_test), None)
    if "centroid_codes" in cfg.methods:
        P = np.stack([protos[c] for c in classes])
        dist = np.abs(codes_test[:, None, :] - P[None, :, :]).sum(axis=-1)
        out["centroid_codes"] = (np.asarray(classes)[dist.argmin(axis=1)], None, None)
    return out


def leave_session_out(X_banks, y, meta, cfg, client, label_names, names_all, pool, record=None):
    classes = sorted(np.unique(y).tolist())
    profile_ids = {c: f"profile_{chr(ord('A') + i)}" for i, c in enumerate(classes)}
    preds = {m: [] for m in cfg.methods}
    y_true, conf_all, proba_all = [], {m: [] for m in cfg.methods}, {m: [] for m in cfg.methods}
    for test_ses in sorted(np.unique(meta[:, 1]).tolist()):
        test_mask = meta[:, 1] == test_ses
        train_mask = ~test_mask
        if len(np.unique(y[train_mask])) < len(classes) or test_mask.sum() == 0:
            continue
        z_train, z_test, names = build_fold_features(X_banks, y, meta, train_mask, test_mask, cfg, names_all)
        codes_train, codes_test = bucketize(z_train), bucketize(z_test)
        protos = class_prototypes(codes_train, y[train_mask], classes)
        ranks = class_ranks(z_train, y[train_mask], classes)
        results = baseline_predict(cfg, z_train, y[train_mask], z_test, codes_test, protos, ranks, classes)
        results.update(jev_predict(client, cfg, codes_test, names, ranks, classes, label_names, profile_ids, pool))
        for m in cfg.methods:
            p, proba, conf = results[m]
            preds[m].append(p)
            proba_all[m].append(proba if proba is not None else np.full((len(p), len(classes)), np.nan))
            conf_all[m].append(conf if conf is not None else np.full(len(p), np.nan))
        y_true.append(y[test_mask])
        if record is not None and not record:
            record.append(
                {
                    "test_session": int(test_ses),
                    "selected_features": names,
                    "profiles": {profile_ids[c]: describe_ranks(ranks[c], names, len(classes)) for c in classes},
                    "example_trial": describe(codes_test[0], names),
                    "example_true_class": label_names[int(y[test_mask][0])],
                    "profile_ids": {profile_ids[c]: label_names[c] for c in classes},
                }
            )
    y_true = np.concatenate(y_true)
    return (
        y_true,
        {m: np.concatenate(preds[m]) for m in cfg.methods},
        {m: np.concatenate(proba_all[m]) for m in cfg.methods},
        {m: np.concatenate(conf_all[m]) for m in cfg.methods},
    )


def scores(y_true, y_pred, chance):
    correct = int(np.sum(y_true == y_pred))
    return {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "binomial_p_vs_chance": float(binomtest(correct, len(y_true), chance, alternative="greater").pvalue),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
        "macro_f1": float(f1_score(y_true, y_pred, average="macro")),
        "confusion_matrix": confusion_matrix(y_true, y_pred).tolist(),
        "n_trials": int(len(y_true)),
    }


def confidence_gating(y_true, y_pred, conf, thresholds=(0.3, 0.5, 0.7)):
    rows = []
    for t in thresholds:
        keep = conf >= t
        rows.append(
            {
                "threshold": t,
                "coverage": float(keep.mean()),
                "accuracy": float(accuracy_score(y_true[keep], y_pred[keep])) if keep.any() else None,
            }
        )
    return rows


def main():
    mne.set_log_level("ERROR")
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", default=str(SCRIPTS.parents[2] / "projects" / "ds003626"))
    parser.add_argument("--subjects", default="1,2,3,4,5,6,7,8,9,10")
    parser.add_argument("--condition", default="inner", choices=["inner", "pronounced", "visualized"])
    parser.add_argument("--task", default="binary_up_down", choices=["binary_up_down", "4class"])
    parser.add_argument("--tmin", type=float, default=1.5)
    parser.add_argument("--tmax", type=float, default=3.5)
    parser.add_argument("--n-components", type=int, default=4)
    parser.add_argument("--n-features", type=int, default=None, help="Default 10 binary / 16 4-class")
    parser.add_argument("--norm", default="session", choices=["session", "train"])
    parser.add_argument("--methods", default=",".join(METHODS))
    parser.add_argument("--n-permutations", type=int, default=10, help="Null permutations for code baselines")
    parser.add_argument("--jev-permutations", type=int, default=0, help="Null permutations for Jev methods")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out-dir", default=str(SCRIPTS.parents[2] / "results" / "phase-0" / "runs"))
    args = parser.parse_args()

    subjects = [int(s) for s in args.subjects.split(",") if s.strip()]
    methods = [m.strip() for m in args.methods.split(",") if m.strip()]
    unknown = set(methods) - set(METHODS)
    if unknown:
        parser.error(f"unknown methods: {sorted(unknown)}")
    n_features = args.n_features or (10 if args.task == "binary_up_down" else 16)
    run_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + f"_jev_fbcsp_{args.norm}norm_{args.condition}_{args.task}_sub{'-'.join(map(str, subjects))}"
    )
    cfg = RunConfig(
        data_root=args.data_root,
        subjects=subjects,
        condition=args.condition,
        task=args.task,
        tmin=args.tmin,
        tmax=args.tmax,
        n_components=args.n_components,
        n_features=n_features,
        norm=args.norm,
        methods=methods,
        n_permutations=args.n_permutations,
        jev_permutations=args.jev_permutations,
        workers=args.workers,
        seed=args.seed,
        run_id=run_id,
    )
    out_dir = Path(args.out_dir) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[jev] run_id={run_id} methods={methods}", flush=True)

    client = JevClient()
    bands = [list(b) for b in fb.DEFAULT_BANDS]
    rng = check_random_state(cfg.seed)
    subject_rows, pooled_true, pooled_pred, pooled_conf, all_meta = [], [], {m: [] for m in methods}, {m: [] for m in methods}, []
    examples = {}
    label_names = None

    with ThreadPoolExecutor(max_workers=cfg.workers) as pool:
        for subject in subjects:
            print(f"[jev] loading subject {subject:02d}", flush=True)
            X, Y, meta, sfreq, times = fb.load_subject_sessions(Path(cfg.data_root), subject)
            X, y, meta, label_names = fb.filter_trials(X, Y, meta, cfg.condition, cfg.task)
            X_banks = fb.build_filter_bank(X, sfreq, fb.DEFAULT_BANDS)
            X_banks = [fb.crop_epochs(bank, times, cfg.tmin, cfg.tmax) for bank in X_banks]
            del X
            names_all = feature_names(bands, cfg.n_components, len(np.unique(y)))
            record = []
            y_true, preds, probas, confs = leave_session_out(
                X_banks, y, meta, cfg, client, label_names, names_all, pool, record
            )
            examples[f"sub-{subject:02d}"] = record[0] if record else None

            null = {m: [] for m in methods}
            chance = 1.0 / len(label_names)
            for i in range(max(cfg.n_permutations, cfg.jev_permutations)):
                y_perm = y.copy()
                for ses in np.unique(meta[:, 1]):
                    idx = np.where(meta[:, 1] == ses)[0]
                    y_perm[idx] = rng.permutation(y_perm[idx])
                perm_methods = [
                    m for m in methods
                    if (m.startswith("jev") and i < cfg.jev_permutations)
                    or (not m.startswith("jev") and i < cfg.n_permutations)
                ]
                perm_cfg = replace(cfg, methods=perm_methods)
                yt_p, preds_p, _, _ = leave_session_out(X_banks, y_perm, meta, perm_cfg, client, label_names, names_all, pool)
                for m in perm_methods:
                    null[m].append(float(balanced_accuracy_score(yt_p, preds_p[m])))
                print(f"[jev]   perm {i + 1} " + " ".join(f"{m}={null[m][-1]:.3f}" for m in perm_methods), flush=True)

            row = {"subject": subject, "methods": {}}
            for m in methods:
                s = scores(y_true, preds[m], chance)
                perm = permutation_p(s["balanced_accuracy"], null[m])
                p_value = perm["p_value_ge_observed"]
                entry = {
                    "overall": s,
                    "null_scores": null[m],
                    "p_value_ge_observed": p_value,
                    "permutation": perm,
                }
                if m.startswith("jev"):
                    entry["mean_confidence"] = float(np.nanmean(confs[m]))
                    entry["confidence_gating"] = confidence_gating(y_true, preds[m], confs[m])
                    entry["predicted_class_counts"] = np.bincount(preds[m], minlength=len(label_names)).tolist()
                row["methods"][m] = entry
                pooled_pred[m].append(preds[m])
                pooled_conf[m].append(confs[m])
            subject_rows.append(row)
            pooled_true.append(y_true)
            all_meta.append(np.full(len(y_true), subject))
            print(
                f"[jev] sub-{subject:02d} n={len(y_true)} "
                + " ".join(
                    f"{m}={row['methods'][m]['overall']['balanced_accuracy']:.3f}"
                    f"(perm_p={row['methods'][m]['p_value_ge_observed']},"
                    f" binom_p={row['methods'][m]['overall']['binomial_p_vs_chance']:.3f})"
                    for m in methods
                ),
                flush=True,
            )
            print(f"[jev]   usage so far {client.summary()}", flush=True)
            del X_banks

    y_all = np.concatenate(pooled_true)
    chance = 1.0 / len(label_names)
    summary_methods = {}
    for m in methods:
        per_subj = [r["methods"][m]["overall"]["balanced_accuracy"] for r in subject_rows]
        summary_methods[m] = {
            "mean_subject_balanced_accuracy": float(np.mean(per_subj)),
            "std_subject_balanced_accuracy": float(np.std(per_subj)),
            "pooled": scores(y_all, np.concatenate(pooled_pred[m]), chance),
        }

    report = {
        "run_id": run_id,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "method": "jev_fbcsp",
        "config": asdict(cfg),
        "jev_model_requested": client.model,
        "jev_usage": client.summary(),
        "label_names": label_names,
        "chance_balanced_accuracy": chance,
        "reference_fbcsp_lda_binary_mean": 0.541,
        "summary": summary_methods,
        "subject_results": subject_rows,
        "notes": [
            "FBCSP (7 x 4 Hz bands, 4-32 Hz) fit on train sessions only; SelectKBest(f_classif) on train.",
            f"Features z-scored ({cfg.norm}), bucketed at +/-0.5, +/-1.5 SD into five named levels.",
            "jev_prototypes uses neutral profile names; per-feature class-mean ranks from train sessions only.",
            "Gateway reports model 'typesafe-ai/jev' without a version; results are not version-pinned.",
        ],
    }
    (out_dir / "metrics.json").write_text(json.dumps(report, indent=2))
    (out_dir / "example_states.json").write_text(json.dumps(examples, indent=2, ensure_ascii=False))
    np.savez_compressed(
        out_dir / "predictions.npz",
        y_true=y_all,
        subject=np.concatenate(all_meta),
        **{f"pred_{m}": np.concatenate(pooled_pred[m]) for m in methods},
        **{f"conf_{m}": np.concatenate(pooled_conf[m]) for m in methods},
    )
    lines = [f"run_id={run_id}", f"task={cfg.task} condition={cfg.condition} subjects={subjects} chance={chance:.3f}"]
    for m in methods:
        s = summary_methods[m]
        lines.append(
            f"{m}: mean_subject_bal_acc={s['mean_subject_balanced_accuracy']:.4f} "
            f"+/- {s['std_subject_balanced_accuracy']:.4f} pooled={s['pooled']['balanced_accuracy']:.4f}"
        )
    lines.append(f"jev_usage={client.summary()}")
    lines.append(f"metrics={out_dir / 'metrics.json'}")
    summary = "\n".join(lines) + "\n"
    (out_dir / "summary.txt").write_text(summary)
    print(summary, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
