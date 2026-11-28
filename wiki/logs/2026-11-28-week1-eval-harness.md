# Week 1: shared evaluation harness

**Date:** 2026-11-28  
**Scope:** evaluation code only. No decoder was retrained. The July accuracy tables are unchanged.

---

## What was reported

The 20 July findings log (`2026-07-20-phase-0-fbcsp-findings.md`) says leave-session-out inner speech stays near chance, and that **no subject reaches a significant permutation result**. The best binary FBCSP subject is listed as sub-01 = 0.600 with **p≈0.09**. The same 0.09 appears on other best-subject cells (CSP binary sub-03, Riemannian binary sub-08, Riemannian 4-class sub-02). EEGNet binary used 5 permutations. EEGNet 4-class recorded the observed score only.

The same log's FBCSP subject table, which this note re-tests and does not replace:

| Task | Published balanced accuracies, subjects 01–08 | Chance |
|---|---|---:|
| Binary | 0.600, 0.550, 0.567, 0.467, 0.508, 0.546, 0.558, 0.530 | 0.50 |
| 4-class | 0.265, 0.296, 0.278, 0.263, 0.221, 0.241, 0.267, 0.245 | 0.25 |

Band-power was already marked "pooled only" in that log: binary 0.476, 4-class 0.243. Those two numbers are one model across subjects 01–08, not a mean of eight subject models.

---

## What was found

**The 0.09 is the permutation floor.** The runners computed

`p = (1 + count of shuffles at least as high as the real score) / (1 + number of shuffles)`.

With 10 shuffles the smallest printable p is 1/11 ≈ 0.0909. sub-01 binary 0.600 beat all 10 shuffles, so the log's 0.09 means "beat every shuffle," not "failed at alpha 0.05." A test whose floor sits above 0.05 cannot come out significant. Five EEGNet shuffles floor at 1/6 ≈ 0.167. Zero shuffles produce no permutation p at all. This is the formula. It does not depend on how many subjects were downloaded.

The other FBCSP binary p-values in that table (0.27 to 0.82) are not on the floor. Those subjects did not beat every shuffle.

**Filtering ran after the crop.** CSP, Riemannian, and EEGNet cut the epoch to 1.5–3.5 s and then band-passed that short segment. FBCSP cropped first and then built the filter bank. A filter needs samples on both sides of the window it is estimating. Cropping first throws those samples away. Band-power and SVD do not use that filter call. They take a Fourier transform of the crop. That path was left as it was.

**Condition blocks are not 40/80/80 in every local session.** Class codes on subjects 01–10 are 0–3, which is release 2.1.2. Most sessions are one block of 40 pronounced, then 80 inner, then 80 visualized. These sessions are not:

| Session | Pronounced | Inner | Visualized |
|---|---:|---:|---:|
| sub-01 ses-03 | 20 | 40 | 40 |
| sub-03 ses-01 | 40 | 40 | 120 |
| sub-03 ses-03 | 20 | 60 | 20 |
| sub-06 ses-03 | 28 | 56 | 56 |
| sub-08 ses-03 | 20 | 40 | 40 |

The order is still pronounced, then inner, then visualized. A contrast between conditions is still a contrast in time. The block lengths are not the same session to session. sub-01 loads as 500 epochs (200 + 200 + 100), 128 channels, 256 Hz.

**The downloader only asked for EEG.** `download_derivatives_capped.py` kept `*_eeg-epo.fif` and `*_events.dat`. Lip and other external channels live in `*_exg-epo.fif`. The 5 GB cap counted bytes already on disk, so a later EXG pass could not start once the EEG tree had filled the budget. sub-01 ses-01 already has an EXG file locally. The flag is for a pass that does not depend on that accident.

**Two captions that should not be reused.** The binary EXG figure near 0.74 is a within-subject 5-fold EEGNet (F1=16, D=4) on overt speech, not this leave-session-out inner-speech setup. The phrase "ten decoder families (Suva et al.)" points at the wrong paper. The five-model comparison is Khanday et al., arXiv:2607.27268.

---

## What the fix is

Shared code in `software/phase0_decode/nort_eval/`:

- `stats.py` keeps the permutation p and adds the floor flag. When the floor is above 0.05 the note says it is not a test at that alpha. The binomial threshold uses the trial count (Combrisson & Jerbi). The group test is an exact sign-flip of the subject scores for up to 16 subjects. It does not retrain.
- `preprocess.bandpass_then_crop` filters the full epoch, then crops. CSP, Riemannian, and EEGNet call it. EEGNet still casts to float32. FBCSP builds the filter bank on the full epoch, then crops each band.
- `labels.assert_session_blocks` rejects class codes outside 0–3 and rejects a condition order that is not one pronounced block, then one inner block, then one visualized block. A full 40/80/80 session is marked canonical. A shorter block in that same order is loaded and printed.
- `download_derivatives_capped.py` takes `--include-exg` and `--budget-mode increment`. `increment` charges only files this run will fetch, so an existing EEG tree does not consume the EXG budget. Default mode is still `total`.
- `scripts/run_detection_floor.py` injects a class-dependent 8–30 Hz desynchronization into real inner-speech epochs and scores band-power logistic regression (C=0.1) under leave-session-out. The detection rule is fixed: mean accuracy at the mean binomial threshold, at least 8 subjects each clear their own threshold, and group p < 0.05. EEGNet is not in that sweep. The sweep was not launched.

The existing runners call the shared inference. Permutation counts are unchanged: 10 for the classical scripts, 5 for EEGNet, 50 for the pooled band-power script. Each subject row now carries the permutation floor flag and the binomial threshold. The summary adds the group sign-flip. Band-power has one pooled score, so it gets the binomial threshold and no group test. The Jev runner records the same permutation-floor fields, still uses its own binomial test, and now filters each band on the full epoch before cropping.

`scripts/test_nort_eval.py` checks the floor, the binomial threshold, the block rule, filter-then-crop, and the injection, without needing the dataset. It also re-tests the published FBCSP vector:

| Published vector | Mean balanced accuracy | Exact sign-flip p | Draws |
|---|---:|---:|---:|
| FBCSP binary | 0.541 | 0.015625 (4/256) | 256 |
| FBCSP 4-class | 0.259 | 0.14453125 (37/256) | 256 |

Seven of the eight binary scores are above 0.50. The binary group p clears 0.05. The 4-class group p does not. Neither number is 1/11.

That binary result is a re-test of eight numbers already in the July log. It is not a new decode. It does not undo the crop-then-filter bug in the models that produced those numbers, and it was computed after FBCSP had already been picked as the best of the ladder. The per-subject shuffle p-values other than sub-01 stayed between 0.27 and 0.82. The July verdict that these pipelines are not a usable inner-speech decoder still stands. What changed is the significance call: "p≈0.09, therefore not significant" was the floor speaking.

---

## What was not run

No CSP, FBCSP, Riemannian, SVD, EEGNet, or band-power model was fit again. The detection-floor grid was not run. Subjects 01–10 and an EXG epoch for sub-01 ses-01 are on disk under `projects/ds003626`, so both of those runs can be started without another download.
