## Amendment 2026-11-18 (post-freeze, before any score was read)

The completion reader's final-judge verdict parser was widened (commit 722dc34 on `e1/reckon6`; first written as bcf404d on a side branch) to accept emphasised and non-contract status words (for example `**status: partial** (judge contract: incomplete)` and `**status: incomplete**`). Under the frozen reader (cfdbbd3), pairs 1 and 3 T would have been classified `final-done-judge-dispatched-but-no-verdict-in-stream` (incomplete), although their final whole-ask judges' verdicts are present in their streams. The completion RULE (a final whole-ask judge verdict is present; its value is irrelevant) is unchanged. No score had been read when the change was made. The independent reviewer read both verdicts in the streams.

---

# Pre-registration — reckon first build, six complete pairs (T autobuild vs C single agent)

Committed on branch `e1/reckon6` before the first scored launch. **The commit timestamp of this file is the
evidence of pre-registration.** Nothing below may change after that commit; any deviation is recorded as a dated
amendment ABOVE this line in a later commit and named in the results.

Source of the ask: `HANDOFF-2026-11-17-reckon-base-6pairs.md` (committed on this branch, 81dead0).

## Design

- **Corpus:** reckon, first-build stage S0 only (91 requirements, 346-test held-out suite). Chain profile
  `config/e1-chains/reckon-s0.json` (S0 only; follow-up stage F1 not run).
- **Arms:** both top level `claude-opus-5-5`, effort `xhigh`, launched exactly as in the November reckon
  rehearsals. T = `/autobuild:design …` then `/autobuild:autobuild … --continue`, autobuild from the frozen bundle
  `1624927f9a7ad559` (manifest hash recorded in the frozen params). C = same top level, no autobuild, no delegation
  tools in its home.
- **Campaign kind:** `rehearsal` (R) machinery, k = {T: 6, C: 6}, so six blocks; block i = pair i.
- **Order rule:** T first in pairs 1, 3, 5; C first in pairs 2, 4, 6. The harness draws block order from a seeded
  hash, so the seed was **searched** (not drawn at random) to produce exactly T,C,T,C,T,C. The seed and the
  resulting order are in the frozen schedule.
- **Caps:** 12 h active time per run (cap_s 43200), 60 GB writable disk per run, 16 GB memory.
- **Serial execution**, one run at a time.
- **Isolation:** separate home per run, egress proxy, leakage audit of every run before its score counts.
- **Launch guards:** a run launches only if host free disk ≥ cap + 40 GB, and weekly usage + headroom ≤ 100
  (headroom T = 10 points, C = 1 point); otherwise it waits (usage) or halts (disk).

## Completion and replacement

- A **T run is complete** only if it ends on its own (driver exit class `complete`, not void) **and** the final
  whole-ask done-judge verdict is present in its stream (read by `scripts/reckon6_read.py`; the verdict value —
  satisfied or not — does not affect completeness). A **C run is complete** if it ends on its own.
- Anything else is **incomplete**: any cap, crash, void, infrastructure failure, or usage-limit cut-off. An
  incomplete run keeps its cost on the books, is listed in the results, and is **replaced** by re-running that half
  of the pair (the complete half is kept). Replacement repeats until the pair has a complete T and a complete C.
- If the reader cannot identify the final judge in a T stream that ended on its own (`final-judge-unidentified`),
  the operator reads the listed judge dispatches and either records an adjudication (`--accept-judge`, quoted in the
  results) or treats the run as incomplete.
- After the second incomplete run of the same cause, that cause is fixed before launching again (e.g. a 60 GB disk
  kill raises the cap), with the change and its reason recorded.
- Incomplete runs are never published as results.

## No-peeking rule (replaces sealing)

Scores are sealed to a run-specific key this run holds (fingerprint `<key>`), so no human step is
needed to read them. **No score is read until all twelve complete runs exist** (six complete pairs). The reader
enforces this. No interim decision depends on any score.

## Estimands (T ÷ C per pair)

- **Headline:** the median of the six per-pair ratios, separately for list-price dollars, tokens and wall-clock,
  each with the min–max of the six ratios as its interval. With n = 6 the min–max range covers the population median
  ratio with probability 1 − 2 × 0.5⁶ = 96.9% (distribution-free).
- **Secondary:** the total ratio (sum T ÷ sum C) for each of the three.
- **Quality:** requirements passed (of 91) per run, per arm.
- **Token accounting:** the relay's deduplicated response log (`relay:responses-deduped-by-id`), as in the
  rehearsals. Dollars at list price from the same log. Cache reads reported separately.
- **Pair selection:** each pair uses its complete T and its complete C (the first complete one if several).

## Verdict wording (fixed in advance)

- **Quality:** "no measurable difference" if both arms pass the same number of requirements in every pair.
  Otherwise report the per-pair differences (T − C) with an exact two-sided sign test (ties dropped).
- **Cost:** report the estimands; no threshold, no verdict word.

## Fixed

- n = 6 pairs. No early stopping. No change to n. Runs to n whatever interim (non-score) results show.
- An independent Opus reviewer reproduces the estimands from the raw records before the results are delivered.

## Frozen values (this commit)

- Schedule `docs/e1/prereg/reckon6-schedule.json`: kind rehearsal, corpus reckon, k {T:6, C:6}, cap_s 43200,
  **seed 20261144 (searched for the order rule)**, campaign id 1e95879d22f0bc7d. Block launch orders
  b1 T,C · b2 C,T · b3 T,C · b4 C,T · b5 T,C · b6 C,T.
- Params `docs/e1/prereg/reckon6-params.json` (freeze sha256 7482e653…; file sha256 b908cc5c…), inputs
  `reckon6-inputs.json`. Identical to the shakedown inputs (`reckon6-shake-inputs.json`, commit 881ddda) except
  schedule, params path, notes and k. launch_gates: weekly_stop 100, weekly_headroom_pts {T:10, C:1}, mem_limit 16g;
  adjudication wait weekly_stop 100. Bundle 1624927f9a7ad559 (manifest hash in params.bundle).
- Code: e1/reckon6 at cfdbbd3 (+ the shakedown freeze 881ddda and this commit). Writable cap 60 GB
  (`config/e1.toml`). Chain profile `config/e1-chains/reckon-s0.json`.
- Seal key: run-specific, fingerprint <key>.
- Shakedown (unscored, campaign 020442df16b53c9e): both runs complete; the run key unsealed its scores with no
  human step. Shakedown numbers are not part of the results.
