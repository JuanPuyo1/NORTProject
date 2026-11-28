# Log: 2026-09-25 — Jev (TypeSafe System One) as inner-speech classifier (partial)

**Plan:** `.cursor/plans/nort_jev_inner_speech_a3c91e20.plan.md`  
**Scripts:** `software/phase0_decode/jev_client.py`, `scripts/jev_smoke.py`, `scripts/run_jev_fbcsp.py`  
**Status:** binary arriba/abajo, subjects 01–06 complete; run stopped at user request before 07–10 and 4-class. No `metrics.json` was written (written only at run end); numbers below are from the console log.

## Setup

- Jev via Vercel AI Gateway: `POST https://ai-gateway.vercel.sh/typesafe/v1/systemone`, model `typesafe-ai/jev`. Gateway reports no version, so results are not pinned to `jev-1.13.0`.
- Per leave-session-out fold: FBCSP (7 × 4 Hz bands) fit on train sessions → per-session z-score (label-free) → SelectKBest(10) → five named buckets ("very low" … "very high").
- `jev_zero_shot` (J1): trial buckets only, Choice over the words. `jev_prototypes` (J2): per-feature class-mean ranks ("higher"/"lower") from train sessions, neutral profile names.
- Code baselines on identical features: LDA, nearest class-median buckets, `rank_vote` (code version of the J2 rule). 10 within-session permutations for baselines; exact binomial test vs chance for all.

## Results — binary, inner speech, subjects 01–06 (balanced accuracy, chance 0.50)

| Subject | n | Jev zero-shot | Jev prototypes | LDA | centroid | rank_vote |
|---|---:|---:|---:|---:|---:|---:|
| 01 | 100 | 0.540 | 0.570 | 0.580 | 0.510 | 0.610 |
| 02 | 120 | 0.533 | 0.517 | 0.542 | 0.475 | 0.583 |
| 03 | 90 | 0.500 | 0.567 | 0.578 | 0.522 | 0.567 |
| 04 | 120 | 0.533 | 0.483 | 0.475 | 0.517 | 0.467 |
| 05 | 120 | 0.517 | 0.475 | 0.467 | 0.500 | 0.450 |
| 06 | 108 | 0.491 | 0.481 | 0.546 | 0.500 | 0.509 |
| **Mean** | 658 | **0.519** | **0.516** | **0.531** | 0.504 | 0.531 |

- No Jev result reaches p < 0.05 on the binomial test for any subject (best: prototypes sub-01, p = 0.097).
- `rank_vote` has binomial p = 0.018 (sub-01) and 0.041 (sub-02), but the permutation null gives 0.09 and 0.18, and there is no multiple-comparison correction — not a real effect.
- Jev prototypes does not beat either code equivalent (LDA or rank_vote), so the J2 pass condition fails on the completed subjects.

## Operational findings

- Latency p50 0.29 s, p95 0.61 s per request.
- Throughput is the constraint: the upstream returned frequent 429 "high demand" (702 retries for 1,116 calls). One worker gets ~1 call/s; three workers got less because of backoff.
- Cost for everything run: ~0.9 M input tokens ≈ $0.04.

## Resume

Cached calls replay free (`results/phase-0/runs/_jev_cache.jsonl`); subjects 01–06 will not call the API again.

```powershell
$env:PYTHONUNBUFFERED=1
.venv\Scripts\python.exe software\phase0_decode\scripts\run_jev_fbcsp.py --task binary_up_down
.venv\Scripts\python.exe software\phase0_decode\scripts\run_jev_fbcsp.py --task 4class
```
