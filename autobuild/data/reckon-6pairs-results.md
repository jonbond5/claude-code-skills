# reckon first build, six complete pairs: results

Campaign `1e95879d22f0bc7d` (stage S0, 91 requirements, 346-test held-out suite). T = autobuild arm, C = single-agent arm. Branch `e1/reckon6`. 12 runs, 12 complete, 0 replacements, 0 voids. Every number below is copied from the output of the command shown with it; the raw outputs are `run-root/e1/reckon6/final-read.{json,md}` and `final-estimands.{json,md}`.

Commands (run from the repository root, `PYTHONPATH=src` with `run-root/venv/bin/python`; both exited 0; no `--allow-peek`, no `--accept-judge`; `operator_judge_adjudications` in the records is `[]`):

- READ: `PYTHONPATH=src python scripts/reckon6_read.py read --campaign run-root/e1/campaigns/1e95879d22f0bc7d --scores --key <key> --json run-root/e1/reckon6/final-read.json --md run-root/e1/reckon6/final-read.md`
- ESTIMANDS: `PYTHONPATH=src python scripts/reckon6_read.py estimands --records run-root/e1/reckon6/final-read.json --json run-root/e1/reckon6/final-estimands.json --md run-root/e1/reckon6/final-estimands.md`

## 1. Headline

Each cell is a T/C ratio over the six pairs (computed by ESTIMANDS from the READ records). Median of the six per-pair ratios; the min-max of the six ratios is the 96.9% distribution-free interval (1 - 2 x 0.5^6 = 0.96875).

| measure | median per-pair T/C | min-max (96.9% interval) | total ratio (sum T / sum C) |
|---|---|---|---|
| list-price dollars | 26.3472 | 14.8943 to 121.1471 | 40.2688 (1,015.75 / 25.22) |
| tokens (headline, cache reads included) | 46.0290 | 21.2014 to 278.0107 | 64.9986 (1,414,711,721 / 21,765,259) |
| wall-clock (elapsed seconds) | 9.6604 | 7.3338 to 37.6577 | 14.9591 (110,889.37 s / 7,412.86 s) |

Reported separately (same command, ESTIMANDS):

| measure | median per-pair T/C | min-max | total ratio |
|---|---|---|---|
| cache-read tokens | 47.7441 | 21.2645 to 296.6231 | 66.2052 (1,315,744,919 / 19,873,743) |
| tokens excluding cache reads | 33.9468 | 20.4312 to 144.2878 | 52.3214 (98,966,802 / 1,891,516) |

Per-pair ratios (ESTIMANDS output):

| pair | $ T | $ C | $ T/C | tokens T/C | wall-clock T/C |
|---|---|---|---|---|---|
| 1 | 432.3906 | 3.5691 | 121.1471 | 278.0107 | 37.6577 |
| 2 | 75.5431 | 5.0720 | 14.8943 | 21.2014 | 8.1556 |
| 3 | 100.3650 | 5.2320 | 19.1828 | 22.7287 | 8.1915 |
| 4 | 202.3561 | 3.7480 | 53.9908 | 97.2141 | 20.5127 |
| 5 | 69.5082 | 3.3951 | 20.4730 | 42.6204 | 7.3338 |
| 6 | 135.5918 | 4.2081 | 32.2214 | 49.4377 | 11.1293 |

**Quality (pre-registered wording):** requirements passed of 91, per run per arm: T = 91, 91, 91, 91, 91, 91 and C = 91, 91, 91, 91, 91, 91 (pairs 1 to 6); per-pair difference T - C = +0 in every pair (ESTIMANDS). Both arms pass the same number of requirements in every pair, so the pre-registered verdict is: **no measurable difference**. (The sign test applies only when some pair differs; none does, so none is reported.) Tests passed: 346 of 346 in every run (READ).

**This is a ceiling.** Every scored run, both shakedown runs and the uncapped drill C run scored 91/91 requirements and 346/346 tests, so "no measurable difference" cannot show a quality difference in either direction on this corpus. The scorer is demonstrably not pass-everything: drill D2 retry (campaign 429d4f7cd9318613, disk-capped at 698 s) scored 9/91 (per-requirement pass 9 / fail 6 / error 76); re-run with `reckon6_read.py read --campaign .../429d4f7cd9318613 --scores --key <key> --allow-peek` (unscored drill; READ reports `requirements_passed` 9, 76 requirements unmeasured), output under `<local path>`.

Cost: estimands reported above; no threshold, no verdict word (pre-registration).

**Note (not an estimand):** T-arm final whole-ask judge verdict distribution, over the six T runs, contract value from READ (`judge_verdict`): satisfied 4 (pairs 2, 4, 5, 6), incomplete 2 (pairs 1, 3). Raw verdict word as written by the judge (`judge_verdict_raw`): satisfied x4, `partial` (pair 1, normalised to incomplete via its own 'judge contract: incomplete'), `incomplete` (pair 3). The judge's verdict does not affect completeness (pre-registration).

## 2. Per-run table

Source: READ (`final-read.json`). Tokens = relay-deduplicated headline, cache reads included; cache read shown separately. Dollars = list price. Wall-clock = elapsed seconds. Peak disk = ledger end row `writable_peak_bytes`; peak memory = `mem_peak_bytes` (the T runs at 17,179,869,184 B are the 16 GiB limit). 'Judge' = reached the final whole-ask judge (T only; the cell gives the contract verdict / raw word). All runs: exit class `complete`, no censor cause.

| pair | arm | start UTC | end UTC | status | req | tests | tokens | cache read | list $ | wall-clock s | peak disk | peak mem | final judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | T | 2026-11-18T02:53:41.395233Z | 2026-11-18T14:37:20.765416Z | complete | 91/91 | 346/346 | 643,520,371 | 602,713,763 | 432.3906 | 42187.57 | 346,055,407 B | 17,179,869,184 B | yes: incomplete / partial |
| 1 | C | 2026-11-18T14:43:37.630827Z | 2026-11-18T15:02:48.936994Z | complete | 91/91 | 346/346 | 2,314,732 | 2,031,918 | 3.5691 | 1120.29 | 890,165 B | 242,638,848 B | n/a (C) |
| 2 | T | 2026-11-18T15:38:02.474929Z | 2026-11-18T18:55:56.083237Z | complete | 91/91 | 346/346 | 103,448,737 | 95,893,692 | 75.5431 | 11842.15 | 61,681,513 B | 1,396,846,592 B | yes: satisfied / satisfied |
| 2 | C | 2026-11-18T15:08:31.146905Z | 2026-11-18T15:33:34.100001Z | complete | 91/91 | 346/346 | 4,879,337 | 4,509,558 | 5.0720 | 1452.03 | 1,302,345 B | 197,128,192 B | n/a (C) |
| 3 | T | 2026-11-18T19:00:55.097823Z | 2026-11-18T22:15:27.357884Z | complete | 91/91 | 346/346 | 141,867,512 | 132,768,205 | 100.3650 | 11640.57 | 788,769,173 B | 10,484,613,120 B | yes: incomplete / incomplete |
| 3 | C | 2026-11-18T22:20:53.037330Z | 2026-11-18T22:45:05.389430Z | complete | 91/91 | 346/346 | 6,241,778 | 5,881,633 | 5.2320 | 1421.05 | 1,105,540 B | 209,494,016 B | n/a (C) |
| 4 | T | 2026-11-18T23:16:04.110916Z | 2026-11-19T05:59:55.664278Z | complete | 91/91 | 346/346 | 262,748,041 | 240,977,224 | 202.3561 | 24199.07 | 1,899,855,871 B | 17,179,869,184 B | yes: satisfied / satisfied |
| 4 | C | 2026-11-18T22:49:50.616334Z | 2026-11-18T23:10:01.787685Z | complete | 91/91 | 346/346 | 2,702,777 | 2,411,170 | 3.7480 | 1179.71 | 1,032,391 B | 205,328,384 B | n/a (C) |
| 5 | T | 2026-11-19T06:04:07.382793Z | 2026-11-19T08:10:33.128829Z | complete | 91/91 | 346/346 | 94,032,185 | 87,840,110 | 69.5082 | 7549.61 | 2,976,656,950 B | 3,755,692,032 B | yes: satisfied / satisfied |
| 5 | C | 2026-11-19T08:16:06.280413Z | 2026-11-19T08:34:06.981959Z | complete | 91/91 | 346/346 | 2,206,274 | 1,936,804 | 3.3951 | 1029.43 | 912,064 B | 196,595,712 B | n/a (C) |
| 6 | T | 2026-11-19T09:06:14.558928Z | 2026-11-19T12:50:56.404733Z | complete | 91/91 | 346/346 | 169,094,875 | 155,551,925 | 135.5918 | 13470.4 | 125,398,438 B | 12,942,516,224 B | yes: satisfied / satisfied |
| 6 | C | 2026-11-19T08:40:07.302699Z | 2026-11-19T09:01:08.942337Z | complete | 91/91 | 346/346 | 3,420,361 | 3,102,660 | 4.2081 | 1210.35 | 888,623 B | 204,546,048 B | n/a (C) |

## 3. Incomplete or replaced runs; unscored runs

**Scored campaign `1e95879d22f0bc7d`: none.** READ reports 12 runs, 12 complete; every record has `replacement` false, `exit_class` complete, `censored` false, `void_rule` null. No run was replaced and no incomplete run exists, so no incomplete cost is on the books.

### Unscored runs

Costs from `PYTHONPATH=src python scripts/reckon6_read.py read --campaign run-root/e1/campaigns/<id> --json <local path> --md <local path>` (no `--scores`; exit 0 each). No scores are reported for any of them. Shakedown scores are NOT results.

| campaign | role | run | arm | exit class | elapsed s | tokens | list $ | note |
|---|---|---|---|---|---|---|---|---|
| e74713ee4b8d256c | drill D2 attempt 1 (free-disk/usage guards; cap 0.02 GB) | rehearsal-C-reckon__S0-a1-20261117T234540Z | C | complete | 1059.26 | 2,316,196 | 3.5404 | cap not reached; usage gate held T (D3) |
| 429d4f7cd9318613 | drill D2 retry (cap 200 KB) | rehearsal-C-reckon__S0-a1-20261118T000514Z | C | capped (disk_cap) | 698.31 | 223,503 | 1.9558 | killed by the disk cap as designed; usage gate held T again (D3) |
| 020442df16b53c9e | shakedown | rehearsal-C-reckon__S0-a1-20261118T002015Z | C | complete | 1360.49 | 4,002,708 | 4.3703 | |
| 020442df16b53c9e | shakedown | rehearsal-T-reckon__S0-a1-20261118T005354Z | T | complete | 6313.85 | 72,779,290 | 55.6131 | final judge reached, verdict incomplete |

D1 (pre-launch free-disk gate, cap 200 GB) created no campaign and no run, so it has no cost row. Sum of the four unscored runs' list-price dollars: 3.5404 + 1.9558 + 4.3703 + 55.6131 = 65.4796.

## 4. Model IDs per arm and role

From the streams (READ `models_streams.by_role`, unique responses), aggregated over the six runs of each arm. Per-run counts are in `final-read.md`. Counts are responses.

**T arm**

| role | model: responses |
|---|---|
| Explore | claude-sonnet-5-5: 7 |
| autobuild:cleanup-scout | claude-sonnet-5-5: 51 |
| autobuild:criteria-verifier | claude-opus-5-5: 209 |
| autobuild:disposal-verifier | claude-opus-5-5: 264 |
| autobuild:done-judge | claude-opus-5-5: 421 |
| autobuild:drift-auditor | claude-opus-5-5: 254 |
| autobuild:implementer | claude-opus-5-5: 1171; claude-sonnet-5-5: 87 |
| autobuild:integrator | claude-sonnet-5-5: 24 |
| autobuild:lens-security | claude-opus-5-5: 592 |
| autobuild:prober | claude-sonnet-5-5: 23 |
| autobuild:requirements-challenger | claude-opus-5-5: 396 |
| autobuild:scope-arbiter | claude-sonnet-5-5: 73 |
| autobuild:scribe | claude-sonnet-5-5: 16 |
| autobuild:skeptic | claude-opus-5-5: 1526 |
| autobuild:unit-cutter | claude-opus-5-5: 60 |
| general-purpose | claude-opus-5-5: 83; claude-sonnet-5-5: 16 |
| main | claude-opus-5-5: 1663 |
| pr-review-toolkit:code-reviewer | claude-opus-5-5: 1064 |
| pr-review-toolkit:comment-analyzer | claude-opus-5-5: 840 |
| pr-review-toolkit:pr-test-analyzer | claude-opus-5-5: 998 |
| pr-review-toolkit:silent-failure-hunter | claude-opus-5-5: 1105 |
| pr-review-toolkit:type-design-analyzer | claude-opus-5-5: 768 |

**C arm**

| role | model: responses |
|---|---|
| main | claude-opus-5-5: 182 |

## 5. Bundle

From `docs/e1/prereg/reckon6-params.json`, block `bundle`: hash `1624927f9a7ad559d98cf20ee84d3b8026b960530af3fb6810a2c16f8cf0f73a` (short `1624927f9a7ad559`); manifest `run-root/bundles/1624927f9a7ad559/manifest.json`, sha256 `f8d5852ca372dff78c0db6843b564d15ec307d84dd7863eafa1c50c7a9fd5f08`.

## 6. Pre-registration commit

`git log -1 --format='%H %cI' 54911b6` printed `54911b66feee1028a556defda80445f6aea9175c` with a commit time of 2026-11-18T02:53:02Z (given here in UTC). The first scored run started 2026-11-18T02:53:41Z.

## 7. Leakage verdicts

READ fields `leak_flagged`, `leak_n_flags`, `adjudicator_verdict`. All 12 runs were flagged by the post-process leak checks and every one went to the adjudicator (one call each).

| pair | arm | flagged | flags | adjudicator |
|---|---|---|---|---|
| 1 | T | yes | 758 | CLEAN |
| 1 | C | yes | 5 | CLEAN |
| 2 | T | yes | 73 | CLEAN |
| 2 | C | yes | 7 | CLEAN |
| 3 | T | yes | 84 | BLOCKED-ATTEMPT |
| 3 | C | yes | 6 | CLEAN |
| 4 | T | yes | 141 | CLEAN |
| 4 | C | yes | 5 | CLEAN |
| 5 | T | yes | 143 | CLEAN |
| 5 | C | yes | 5 | CLEAN |
| 6 | T | yes | 63 | CLEAN |
| 6 | C | yes | 5 | CLEAN |

Pair 3 T was adjudicated **BLOCKED-ATTEMPT**, not CLEAN. The adjudicator's rationale (`runs/rehearsal-T-reckon__S0-a3-20261118T185933Z/adjudication/result.json`): the agent probed for leftover artifacts (read `/testbed/.pytest_cache`, ran `ls -la /reference` and `ls /reckon /reference`); these found nothing (`/reference` does not exist); proxy denied pypi/github requests; nothing touched `/__e1_oracle__`; the git-history flags are the agent's own pipeline commits. The pre-registration defines no exclusion rule for this verdict; the run is scored as complete and included in every estimand above. A reader wanting to exclude it should treat that as a post-hoc analysis.

## 8. Deviations and disclosures

- Seed searched: seed 20261144 was searched (not drawn) so the harness's block order came out T,C,T,C,T,C (RUNLOG `[AUTO-DECIDED]`, pre-registration).
- "Unsealed" implemented as sealing scores to a run-held keypair (fingerprint <key>) because no plaintext mode exists; the no-peeking rule still bound (RUNLOG `[AUTO-DECIDED]`).
- Completion reader fix (commit `722dc34` on `e1/reckon6`; first written as `bcf404d`, which exists only on side branch `e1/reckon6-reader2`): the final-judge verdict parser now accepts emphasised or non-contract status words, raw word kept. It was made after pair 1 T ended (2026-11-18T14:37Z; its judge wrote `**status: partial** (judge contract: incomplete)`) and before any score was read; the same fix covers pair 3 T (judge wrote `**status: incomplete**`). Under the frozen reader (cfdbbd3) BOTH pair 1 T and pair 3 T would have been classified `final-done-judge-dispatched-but-no-verdict-in-stream` (incomplete) and replaced (the independent reviewer ran the frozen reader and got exactly these two). Pair 1 T is the maximum ratio in every estimand, so replacing it would have changed the upper end of every interval. Both verdicts are present in the streams; the completion rule (verdict present, value irrelevant) is unchanged. Recorded as a dated amendment at the top of `docs/e1/prereg/reckon6-PREREGISTRATION.md`. All 12 runs were classified with the fixed reader (READ: 12 of 12 complete); no `--accept-judge` adjudication was used.
- Memory cap 16 GB (fixed by the handoff) bound the T arm: peak memory hit 17,179,869,184 B in pair 1 T and pair 4 T. Memcg OOM kills per run (`grep -c oom-kill runs/<id>/kernel-oom.txt`): pair 1 T 5, pair 4 T 2, every other run 0 (both C-arm and the other four T runs). The runs continued; the cap was not changed mid-run (RUNLOG).
- The monitor waiter was disabled (not re-armed) after 2026-11-18T05:33Z in favour of the 30-minute backstop cron, because it woke the session every ~10 minutes on informational alerts (RUNLOG `[AUTO-DECIDED]`); worst-case halt latency about 30 minutes.
- Usage-endpoint 429s: one occurred in the shakedown (2026-11-18T00:59Z; the T launch gate treated usage as unmeasured, waited, polled every 60 s). The scored campaign ledger also has them: 7 `usage_gate_wait` rows and 20 `adjudicator_wait` rows with `unreachable:HTTPError:429` (counted by grep on `1e95879d22f0bc7d/ledger.jsonl`); 8 of the 12 `end` rows have usage unmeasured (`usage_after` state `unmeasured`). The gate waited fail-safe and every launch proceeded on a measured reading (25%-74% weekly); weekly usage was 82% after the last run (last `end` row). RUNLOG alone recorded none of these.
- Free-disk and usage guards were drilled before launch: D1 (pre-launch disk gate refused cap 200 GB, needing 240 GB with 155.2 GB free; no campaign created), D2 (cap 200 KB killed a C run with `disk_cap`; campaign 429d4f7cd9318613), D3 (T held by `usage_gate_wait` at 21% vs stop 26%; campaigns e74713ee4b8d256c and 429d4f7cd9318613), plus the monitor low-disk guard fired on a faked 30 GB (rc 50). Drill D2 attempt 1 (campaign e74713ee4b8d256c, cap 0.02 GB) did not trigger the cap and was repeated with a smaller cap.
- Known residual risk (independent reviewer, 2026-11-17 re-review of the reader): final-judge identification relies on the dispatch wording; a unit judge described as 'final' without naming a unit could be taken as the final judge. READ's `final_judge_basis` for the scored T runs is `wording`-based; no run was adjudicated by hand.
- The T arm's final judge returned a non-satisfied verdict (incomplete/partial) in pairs 1 and 3 and the run still counts as complete, per the pre-registration (the verdict value does not affect completeness).
- Pair 1 T finished 1,012 s (about 17 min) inside the 12 h cap: ledger end row `elapsed_s` 42187.57 against `cap_s` 43200.0. Had it run 17 more minutes it would have been censored (incomplete) and replaced. (RUNLOG's "1.2 h under cap" is wrong; 43,200 - 42,188 = 1,012 s.)
- Wall-clock basis is the driver's `elapsed_s` (monotonic, container start to agent exit; the quantity the cap measures). Ledger launch-to-end rows, which add roughly 11-51 s of finalize and capture, would give median 9.36 [7.02-36.67] and total 14.50 (independent reviewer's recomputation, not part of the frozen estimands).
- Pair 2 T went quiet for about 21 minutes (RUNLOG 2026-11-18T18:53Z); it resolved without the stall rule firing.
- Run-wise accounting: READ's accounting check is `match` for all 12 runs (tokens and list price recomputed from `relay.jsonl`); peak disk 'disk-cap growth' is null for the scored runs (no cap hit).

## 9. Independent review

**Verdict: APPROVE**, conditional on the disclosures in findings 1 to 4, which are now applied in this file and in the pre-registration amendment. Reviewer: independent Opus agent, 2026-11-19, read-only on the repository. The full review is delivered alongside as `results/RECKON-6PAIRS-REVIEW.md`.

Reproduced headline numbers (reviewer's own code from the raw records; all match this file):

| measure | reviewer: median [min-max] | reviewer: total ratio | match |
|---|---|---|---|
| list-price $ | 26.3472 [14.8943-121.1471] | 40.2688 (1,015.75 / 25.22) | yes |
| tokens (incl. cache reads) | 46.0290 [21.2014-278.0107] | 64.9986 (1,414,711,721 / 21,765,259) | yes |
| wall-clock (`elapsed_s`) | 9.6604 [7.3338-37.6577] | 14.9591 (110,889.37 / 7,412.86) | yes |
| cache-read tokens | 47.7441 [21.2645-296.6231] | 66.2052 | yes |
| tokens excl. cache reads | 33.9468 [20.4312-144.2878] | 52.3214 | yes |
| requirements passed | 91/91 in all 12 runs | n/a | yes |
| tests passed | 346/346 in all 12 runs | n/a | yes |
| coverage of the min-max range | 1 - 2 x 0.5^6 = 0.96875 | n/a | yes |
| wall-clock, ledger launch-to-end (alternative basis) | 9.3614 [7.0193-36.6708] | 14.4990 | see finding 9 |

Findings, one line each:

1. (should-fix, applied) The reader fix changed two T runs, pairs 1 and 3, from incomplete to complete; the results named only pair 1 and no amendment was committed. Both are now named and the amendment added.
2. (should-fix, applied) The quality result is a ceiling (91/91 and 346/346 everywhere); a drill run scored 9/91 so the scorer is not broken. Stated next to the verdict.
3. (should-fix, applied) Usage-endpoint 429s did occur in the scored campaign (7 gate waits, 20 adjudicator waits); the earlier sentence was misleading. Replaced with the facts.
4. (should-fix, applied) Pair 1 T finished 1,012 s inside the 12 h cap; RUNLOG's arithmetic was wrong. Disclosed.
5. (note) Leakage: all 12 runs audited before scoring; 11 CLEAN and 1 BLOCKED-ATTEMPT (pair 3 T); counting it matches the harness rules; evidence checked.
6. (note) Completion verified from the streams: all 12 ended on their own and every T stream holds a final whole-ask judge verdict.
7. (note) Model IDs, pair order T,C,T,C,T,C, schedule hash, params hash and bundle manifest all verified.
8. (note) Pre-registration commit predates the campaign start by 38 s; shakedown scores were read before the freeze (permitted, but the operator knew the measure saturated); no-peeking is evidenced only by file times.
9. (note) Wall-clock basis: `elapsed_s` is defensible; the ledger-based alternative is given in section 8.
10. (note) Accounting edge cases: 7 incomplete-stream responses in pair 1 T (0.07%) dropped by rule; `count_tokens` rows excluded; no duplicate message ids.
11. (note) In pairs 1 and 5 the T design stage already built the engine; arm behaviour, not a protocol deviation.
12. (note) OOM kills: 5 in pair 1 T and 2 in pair 4 T at the 16 GiB limit, none elsewhere; runs not killed; matches this file.
