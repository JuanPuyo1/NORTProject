"""ds003626 label conventions, v2.1.2.

Condition codes are 0 = pronounced, 1 = inner, 2 = visualized.
Class codes are 0–3: arriba, abajo, derecha, izquierda.
The intended acquisition order is one block of pronounced, then inner, then
visualized. The full block is 40 / 80 / 80. Several local sessions are shorter
or split differently, but they stay in that order, so a contrast between
conditions is still a contrast in time.
"""

from __future__ import annotations

import numpy as np

CLASS_NAMES = {0: "arriba", 1: "abajo", 2: "derecha", 3: "izquierda"}
CONDITION_NAMES = {0: "pronounced", 1: "inner", 2: "visualized"}
CONDITION_CODES = {name: code for code, name in CONDITION_NAMES.items()}

# Full session in the Nieto protocol. Local files are not all this long.
BLOCK_COUNTS = (("pronounced", 40), ("inner", 80), ("visualized", 80))


def filter_trials(X, Y, meta, condition: str, task: str):
    if condition not in CONDITION_CODES:
        raise ValueError(f"Unknown condition {condition}")
    mask = Y[:, 2] == CONDITION_CODES[condition]
    if task == "binary_up_down":
        mask &= np.isin(Y[:, 1], [0, 1])
        labels = Y[mask, 1].astype(int)
        label_names = [CLASS_NAMES[0], CLASS_NAMES[1]]
    elif task == "4class":
        labels = Y[mask, 1].astype(int)
        label_names = [CLASS_NAMES[i] for i in range(4)]
    else:
        raise ValueError(f"Unknown task {task}")
    return X[mask], labels, meta[mask], label_names


def condition_runs(cond: np.ndarray) -> list[tuple[int, int]]:
    cond = np.asarray(cond, dtype=int)
    if cond.size == 0:
        return []
    changes = np.flatnonzero(np.diff(cond)) + 1
    bounds = np.concatenate(([0], changes, [cond.size]))
    return [(int(cond[start]), int(bounds[i + 1] - start)) for i, start in enumerate(bounds[:-1])]


def assert_session_blocks(events: np.ndarray, session_name: str) -> dict:
    """Fail if class ids leave 0–3 or conditions are not one block each, in order.

    A full session is 40 pronounced, 80 inner, 80 visualized. Shorter or uneven
    blocks are returned with ``canonical`` false. They are still usable for a
    within-condition decode. An interleaved or reversed order is rejected,
    because condition would no longer be a single time block.
    """
    events = np.asarray(events)
    if events.ndim != 2 or events.shape[1] < 3:
        raise AssertionError(
            f"{session_name}: events must be (n_trials, >=3) with class in column 1 "
            f"and condition in column 2, got shape {events.shape}"
        )
    classes = events[:, 1].astype(int)
    cond = events[:, 2].astype(int)
    unknown_classes = sorted(set(classes.tolist()) - set(CLASS_NAMES))
    if unknown_classes:
        raise AssertionError(
            f"{session_name}: class codes {unknown_classes} are outside 0–3. "
            "Release 1.0.0 used 1–4; release 2.1.2 uses 0–3."
        )
    runs = condition_runs(cond)
    expected_order = [CONDITION_CODES[name] for name, _n in BLOCK_COUNTS]
    order = [code for code, _n in runs]
    if order != expected_order or any(n <= 0 for _code, n in runs):
        counts = {CONDITION_NAMES.get(int(c), str(int(c))): int(np.sum(cond == c)) for c in np.unique(cond)}
        raise AssertionError(
            f"{session_name}: conditions are not one pronounced block, then one inner "
            f"block, then one visualized block. Runs={runs}, counts={counts}. "
            "Condition is collinear with time inside a session, so a broken block "
            "order changes what a between-condition contrast measures."
        )
    counts = {CONDITION_NAMES[code]: n for code, n in runs}
    canonical = counts["pronounced"] == 40 and counts["inner"] == 80 and counts["visualized"] == 80
    return {
        "session": session_name,
        "counts": counts,
        "n_trials": int(cond.size),
        "canonical": bool(canonical),
    }
