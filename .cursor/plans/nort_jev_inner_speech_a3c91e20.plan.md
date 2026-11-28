---
name: NORT Jev Inner Speech
overview: Test TypeSafe's Jev (System One model, via Vercel AI Gateway) as an inner-speech classifier on Nieto ds003626 under the same leave-session-out and permutation discipline as Phase 0, and scope its realistic role as a real-time decision layer. Jev is text-only, frozen, and weak at numeric comparison, so the classification track is framed as a falsification test against FBCSP + LDA (0.541 binary).
todos:
  - id: j0-client
    content: Build the gateway client (retry, JSON cache, latency/usage logging) and a smoke test that records p50/p95 latency.
    status: completed
  - id: j1-zero-shot
    content: Run the zero-shot negative control (bucketed FBCSP features, Choice over classes, no labels in state). Expected at chance; anything else means leakage. Binary sub-01..06 done (mean 0.519, chance); stopped at user request.
    status: in_progress
  - id: j2-prototypes
    content: Run the in-context prototype test (train-fold class prototypes in state) on subjects 01-10 against LDA and code nearest-centroid on identical features, with a within-session permutation null. Binary sub-01..06 done (mean 0.516 vs LDA 0.531); sub-07..10 and 4-class pending.
    status: in_progress
  - id: j2-report
    content: Log J1/J2 results in wiki/logs and results/phase-0/README.md with pinned model version, bal.acc, macro F1, p-values.
    status: pending
  - id: j3-decision-layer
    content: Only after J2 (or with any local decoder) - design the real-time decision layer (execute / ask_confirm / ignore) using decoder confidence buckets, UI context, and artifact flags.
    status: pending
isProject: false
---

# NORT: Jev as an inner-speech classifier

## Context
- Phase 0 (ds003626, subjects 01-08, inner speech, leave-session-out, 1.5-3.5 s window): every method sits at chance. Best is FBCSP + LDA at 0.541 binary (arriba/abajo), ~0.26 4-class. EEGNet 0.486 / 0.250. Berg et al. 2021 (`raw/newsep2026/berg2021.pdf`) report 29.7% 4-class within-subject EEGNet on the same data.
- Derivatives for all 10 subjects are local (`projects/ds003626/derivatives/sub-XX/ses-YY/*_eeg-epo.fif`, `*_events.dat`); subjects 09-10 are unused so far.
- Jev facts that shape the design (docs.typesafe.ai, jev-1.13):
  - Text-only input; 32k tokens for state + longest question. A raw epoch (128 ch x ~512 samples) does not fit.
  - Weak at numeric precision and at judging whether numbers are close; prefers named buckets.
  - Frozen weights, no fine-tuning. Labels can only reach it through the `state`.
  - ~250-450 ms per request through the gateway; $0.042 / M input tokens; 1,200 req/min.

## Access
- Endpoint: `POST https://ai-gateway.vercel.sh/typesafe/v1/systemone`, model `typesafe-ai/jev`.
- Key: `AI_GATEWAY_API_KEY` in `software/.env` (gitignored via `.env*`).
- Client: `software/phase0_decode/jev_client.py` (requests + backoff on 429/529/5xx, on-disk JSON cache, logs returned model version, latency, usage).

## J0 - smoke test
- `software/phase0_decode/scripts/jev_smoke.py`: one Noul + one Choice, N timed calls, p50/p95 latency, pinned model id.

## J1 - zero-shot negative control
- Per leave-session-out fold: fit FBCSP on train sessions only, z-score features against the train distribution, bucket into five named levels with semantic names (band + component).
- State: `{"trial": {...}}` only. Choice over class names. No cue, timing, condition, or file info in the state.
- Expected: chance. Above chance means leakage.

## J2 - in-context prototypes (the real test)
- Same features. Prototypes = per-class median bucket of each feature over the training sessions.
- State: `{"prototypes": {...}, "trial": {...}}`. Choice: which profile in `prototypes` does `trial` most closely match.
- Baselines on identical features in the same run: LDA (shrinkage) and code nearest-centroid on the bucket codes.
- Null: permute labels within session, rebuild prototypes, re-query (cached).
- Pass: Jev beats both baselines and survives the null. Otherwise stop the classification track.
- Cost: ~2,000 trials x ~1.5k tokens is about $0.13; 10 permutations about $1.30.

## J3 - real-time decision layer (where Jev can actually help)
- EEG stream -> 2 s buffer -> local filtering + EXG artifact check -> local decoder (ms) -> Jev Choice {execute, ask_confirm, ignore} + context Noul -> code acts gated on `confidence`.
- Adds ~350 ms plus occasional gateway stalls; needs network; neural data leaves the device (ZDR is enterprise-only). Keep an offline fallback.
- Context gains here are not decoding gains; Nieto's random-cue trials cannot evaluate them.

## Reporting
- Standard `metrics.json` under `results/phase-0/runs/<run_id>/`, pinned model version, bal.acc, macro F1, permutation p, next to FBCSP 0.541.
