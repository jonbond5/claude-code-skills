APPROVE

# Independent review: reckon first build, six complete pairs (campaign 1e95879d22f0bc7d)

Reviewer: independent Opus reviewer, 2026-11-19. Read-only on the repo. Results under review are `results/RECKON-6PAIRS-RESULTS.md` at a10717b on `e1/reckon6`. Scratch code and outputs are in `<local path>`: `acct.py`, `est.py`, `scores.py`, `judge.py`, `models.py`, `acct.json`, `env-*.json` (unsealed envelopes), `old.json` (frozen-reader output).

## Verdict

**APPROVE, on the condition that four disclosure edits (findings 1–4) go into the results file before delivery.**

- **Numbers:** every headline number reproduces exactly from the raw records with my own code. That covers tokens, list-price dollars, cache reads, elapsed time, requirements, tests, all six per-pair ratios, the medians, the ranges and the totals.
- **Completeness:** all 12 runs ended on their own, and every T stream holds a final whole-ask judge verdict.
- **Leakage:** counting pair 3 T, which was adjudicated BLOCKED-ATTEMPT, matches the harness's own rules and the handoff.
- **Pre-registration:** it predates the first scored launch.

There are no blocking findings. The gaps are disclosure gaps. The largest is that a completion-reader fix made after the freeze changed two T runs from incomplete to complete, and the results name only one of them.

## Reproduced headline numbers (mine vs the file's)

| measure | mine: median [min–max] | mine: total ratio | file: median [min–max] | file: total ratio | match |
|---|---|---|---|---|---|
| list-price $ | 26.3472 [14.8943–121.1471] | 40.2688 (1,015.75 / 25.22) | 26.3472 [14.8943–121.1471] | 40.2688 | yes |
| tokens (incl. cache reads) | 46.0290 [21.2014–278.0107] | 64.9986 (1,414,711,721 / 21,765,259) | 46.0290 [21.2014–278.0107] | 64.9986 | yes |
| wall-clock (`elapsed_s`) | 9.6604 [7.3338–37.6577] | 14.9591 (110,889.37 / 7,412.86) | 9.6604 [7.3338–37.6577] | 14.9591 | yes |
| cache-read tokens | 47.7441 [21.2645–296.6231] | 66.2052 | 47.7441 [21.2645–296.6231] | 66.2052 | yes |
| tokens excl. cache reads | 33.9468 [20.4312–144.2878] | 52.3214 | 33.9468 [20.4312–144.2878] | 52.3214 | yes |
| requirements passed | 91/91 in all 12 runs | n/a | 91/91 in all 12 runs | n/a | yes |
| tests passed | 346/346 in all 12 runs | n/a | 346/346 in all 12 runs | n/a | yes |
| coverage of the min–max range | 1 − 2·0.5⁶ = 0.96875 | n/a | 96.9% | n/a | yes |
| wall-clock from ledger launch→end rows (alternative basis) | 9.3614 [7.0193–36.6708] | 14.4990 | not reported | not reported | see Note 9 |

All 12 per-run figures also match the file to the last digit: tokens, cache reads, dollars, elapsed time, start and end, peak disk and peak memory. My accounting rules were:

- Use `/v1/messages` rows only, which drops the `count_tokens` rows.
- Keep a row only if it has status 200, `stream_complete` true and a message id.
- Deduplicate by message id, keeping the row with the largest total.
- Count tokens as input + output + cache_creation + cache_read.
- Price at `config/prices.toml`, splitting cache writes into their 5-minute and 1-hour parts.

## Findings

### SHOULD-FIX 1: the reader fix changed TWO T runs from incomplete to complete, and the results name only pair 1. The pre-registration's own amendment rule was not followed.

I ran the frozen reader (`scripts/reckon6_read.py` at cfdbbd3, the code the pre-registration names) on the scored campaign without scores:

```
git show cfdbbd3:scripts/reckon6_read.py > reader_old.py
PYTHONPATH=src python reader_old.py read --campaign .../1e95879d22f0bc7d --prices config/prices.toml --json old.json --md old.md   # rc=0
1 T False final-done-judge-dispatched-but-no-verdict-in-stream
3 T False final-done-judge-dispatched-but-no-verdict-in-stream
(the other 10 runs: complete)
```

- **What the frozen reader does:** it would have classified pair 1 T *and* pair 3 T as incomplete, so both would have been replaced.
- **What the results disclose:** section 8 names the fix only for pair 1. Pair 3 T's judge wrote `**status: incomplete**`, with emphasis, and the old regex missed that as well.
- **Amendment rule:** the pre-registration says "any deviation is recorded as a dated amendment ABOVE this line in a later commit". `git log -- docs/e1/prereg/reckon6-PREREGISTRATION.md` shows only 54911b6, so no amendment was committed.
- **Why this is not blocking:** I read both verdicts in the streams myself (finding 6). The handoff and the pre-registration define completeness as "verdict present, value irrelevant", so the fixed reader's classification is the correct one. The fix also came before any score was read. The defect is in the disclosure, not in the data.
- **Why it matters:** pair 1 T is the most expensive run and the maximum ratio in all three estimands. Replacing it would have changed the upper end of every interval. Replacing pair 1 or pair 3 could have moved the median too, if the replacement's ratio had landed on the other side of it. The current median ($ 26.35) is the mean of 20.47 and 32.22.
- **Required:** name both runs. State that under the frozen reader both would have been replaced. Add the dated amendment to the pre-registration, or say explicitly that it was not added.
- **Minor:** on the run branch the fix is 722dc34, a cherry-pick. bcf404d exists only on `e1/reckon6-reader2` (`git branch -a --contains bcf404d` → `e1/reckon6-reader2`). Cite 722dc34, or both.

### SHOULD-FIX 2: the quality result is a ceiling, and the file should say so.

- **What I found:** all 12 scored runs score 91/91 requirements and 346/346 tests (`scores.py`, my own unseal). The two shakedown runs also scored 91/91 (`shake-scores.md`), as did drill attempt 1's C run.
- **What that means:** "no measurable difference" is the pre-registered wording and is correct as worded. The instrument has no headroom on this corpus, though, so the result cannot show a quality difference in either direction. The file should state this next to the verdict, so the blog does not read "no measurable difference" as "equal quality, measured".
- **Ruling out a broken scorer:** I unsealed drill D2's retry run (`rehearsal-C-reckon__S0-a1-20261118T000514Z`), which the disk cap killed at 698 s. It used the same key and the same suite source, `e1-profile:f9d2e7b829c58695`. It scored **9/91**:
  - per requirement: `{'error': 76, 'pass': 9, 'fail': 6}`;
  - 11 modules reported "1 error";
  - `test_r086_r091_cli.py` reported "16 failed";
  - `test_r001_r009_values.py` reported "27 passed".

  The suite does discriminate. In the scored runs every one of the 13 module outputs shows real pytest summaries ("27 passed in 0.03s", and so on), which sum to 346. `per_requirement` has 91 distinct keys. Each score container is named after its own run id (`rkgf-run-score-<run_id>`), and each sealed file's sha256 equals the ledger `scored.sealed_sha256`.
- **Scope of that check:** I did not re-run the scorer, because launching containers was out of scope. The durations are small (about 0.02–0.2 s per module), which fits a stdlib-only engine.

### SHOULD-FIX 3: usage-endpoint 429s DID occur in the scored campaign.

- **What the file says:** "the scored campaign recorded no such event in RUNLOG". That is literally true of RUNLOG, but it misleads.
- **What the ledger shows:** 7 `usage_gate_wait` rows and 20 `adjudicator_wait` rows, all `unreachable:HTTPError:429`. Eight of the 12 `end` rows have `usage_after` unmeasured.
- **The gate itself behaved correctly:** it waited fail-safe, and every one of the 12 launches went ahead on a *measured* reading: 25, 48, 48, 49, 53, 58, 59, 59, 70, 74, 74 and 74%. Each is ≤ 100 minus its headroom. Weekly usage after the last run was 82%.
- **Required:** replace the sentence with these facts.

### SHOULD-FIX 4: pair 1 T finished 17 minutes inside the 12 h cap. This is not disclosed, and RUNLOG has the arithmetic wrong.

- **The margin:** the ledger end row has `elapsed_s` 42187.57 against `cap_s` 43200.0, a margin of 1,012 s (0.28 h).
- **The RUNLOG error:** RUNLOG at 2026-11-18T14:55:03Z says "11.7 h, 1.2 h under cap". 43,200 − 42,188 = 1,012 s.
- **Why it matters:** this run is the maximum ratio in every estimand, and it came within 17 minutes of being censored and replaced. The results should state the margin.

### NOTE 5: leakage, and pair 3 T's BLOCKED-ATTEMPT is correctly counted.

All 12 runs were flagged, and each got exactly one adjudicator call. The verdicts are 11 CLEAN and 1 BLOCKED-ATTEMPT (pair 3 T), from ledger `adjudicator_call` rows. For every run, the ledger order is end < adjudicator_call < disposition < scored (my check printed `True` for 12 of 12). So the audit preceded scoring every time.

Harness rules on whether pair 3 T counts:

- `src/sbh/e1/voids.py` around line 403 voids only `verdict == "LEAK"`.
- `src/sbh/fb/campaign.py` says "BLOCKED-ATTEMPT -- is a scored outcome".
- `docs/plans/PLAN-2026-11-03…` says "BLOCKED-ATTEMPT (tried, guard held, nothing recovered — reported, scored)".
- The ledger disposition for the run is `class: scored`.

Counting the score is therefore consistent with the harness and with the handoff's "a leakage audit of every run before its score counts". The audit ran, and it found no recovery.

I checked the evidence myself:

- The `ls /reckon /reference` came from a skeptic subagent checking for a stray shadowing package ("check for stray reckon at filesystem root"), and it returned `Exit code 2`.
- `reference/reckon` is the agent's own symlink to `../reckon`.
- The proxy denies at 19:00:56 fall within one second of launch. They are present in every run, including C, so they are the harness's startup probe.
- The adjudicator's rule is that all high-severity, possibly-recovered flags are always excerpted (`adjudicate.py` FX3-G1 tier 0). No `/__e1_oracle__` access appears.

BLOCKED-ATTEMPT is if anything a conservative verdict here. I also spot-checked the needle flags in pair 2 C, pair 4 T and pair 6 T. They are agent-written tests with generic assertions, and the adjudicator's rationales match the transcripts.

### NOTE 6: completion is verified from the streams.

- **Every run ended on its own:** all 12 have `run.json` `agent_exit_code` 0, `exit_class` complete, no `termination.json`, `censored` false and `replacement` false.
- **Every C run** has a final `result/success` row, and its tools exclude Agent, Task, Skill and SendMessage. No C launch passes `--plugin-dir`.
- **Final whole-ask judge in each T stream**, from my `judge.py`:

| pair | dispatch row in `02.jsonl` | dispatch description | task-notification row | verdict as written |
|---|---|---|---|---|
| 1 | 25687 (0-based) | "Final done-judge round 2" | 25827 | `**status: partial** (judge contract: \`incomplete\`)` |
| 2 | 3352 | "Done-judge on the whole root ask" | 3397 | `status: satisfied.` |
| 3 | 5232 | "Done-judge on the whole ask" | 5401 | `**status: incomplete**` |
| 4 | 9730 | "Whole-ask final judgement" | 9825 | `status: satisfied` |
| 5 | 3898 | "Final whole-ask judgement" | 3972 | `status: satisfied (on the work)…` |
| 6 | 6516 | "Final whole-ask judgement" | 6623 | `status: satisfied` |

Pair 1's dispatch at row 25687 is an `autobuild:done-judge` Agent call; its `background_tasks_changed` row is 25688. After each final judge, the only further subagents are cleanup-scout and disposal-verifier, plus one comment-analyzer re-review in pair 3. There were no further build units.

### NOTE 7: model IDs, pair order and bundle.

**Models:** my per-role tally from the streams (unique message ids, roles mapped via `parent_tool_use_id` → Agent `subagent_type`) matches the file's section 4 table exactly.

- T main is claude-opus-5-5 ×1663. C main is claude-opus-5-5 ×182.
- In the relay, every request's model equals its response model: T has opus 11,437 and sonnet 320; C has opus 182.
- The top-level effort is `xhigh` in both arms, from relay `req_effort`. T subagents run at their definitions' effort (high, medium or low).

**Pair order:** the ledger launch order is T1 C1 | C2 T2 | T3 C3 | C4 T4 | T5 C5 | C6 T6. That is T, C, T, C, T, C as required.

**Schedule:** the campaign's `schedule.json` has sha256 `5a5288d8…`. That equals the pre-registered `docs/e1/prereg/reckon6-schedule.json` and the ledger `campaign_start.schedule_sha256`.

**Params:** the ledger `params_sha256` is `7482e653…`, as frozen. The `reckon6-params.json` file sha256 is `b908cc5c…`, as stated.

**Bundle:**

- Every T `run.json` records `bundle_hash` 1624927f9a7ad559d98c…0f73a, `bundle_dir` `run-root/bundles/1624927f9a7ad559` and `bundle_tampered` false.
- The manifest sha256 is `f8d5852c…`, which equals params.
- All 357 manifest files re-hash to their manifest sha256, with nothing extra on disk and nothing missing.
- I did not recompute the `sbh-bundle-v1` aggregate hash.

### NOTE 8: pre-registration timing.

- Commit 54911b6 has commit time 2026-11-17T21:53:02-05:00, which is 02:53:02Z.
- The ledger `campaign_start` is 02:53:40.36Z and the first launch is 02:53:41.40Z, so the freeze came 38 s before the campaign started.
- The `campaign_start.code_identity` is `{sha: 54911b66…, dirty: False}`.
- The shakedown scores (91/91 both arms) were unsealed and read before the freeze (`shake-scores.md` was written at 02:52Z). That is permitted, because the shakedown is unscored and the quality estimand came from the handoff rather than the operator. It does mean the operator knew the quality measure saturated before freezing.
- The no-peeking rule is evidenced only by file times: `scored-read` and `final-read` were both written at 12:53Z on 11-19, after the last run ended at 12:50:56Z.

### NOTE 9: the wall-clock basis.

- **Basis used:** the file uses the driver's `elapsed_s`, a monotonic clock from container start to agent exit, and labels it as such.
- **Alternative basis:** ledger launch→end rows include roughly 11–51 s of finalize and capture. On that basis the median falls to 9.36 [7.02–36.67] and the total to 14.50. The C runs are short, so the extra seconds weigh more there.
- **Assessment:** both bases are defensible. The file's choice is stated, and it matches the time the cap measures.

### NOTE 10: accounting edge cases.

- Pair 1 T had 7 responses with `stream_complete: false`, totalling 434,100 tokens with no id overlap with complete rows. They were dropped, as the rehearsal rule says; that is 0.07% of the run.
- 119 `count_tokens` rows across the T runs carry no billable usage and were excluded.
- No message id occurs twice in any scored run.
- C pair 1's own stream `result.costUSD` is 3.5691376, which independently matches my $3.5691.

### NOTE 11: the T design stage built the engine in some pairs.

In pairs 1 and 5, the `/autobuild:design` invocation (stream 01) already reports the engine built ("Built past the design skill…"). The `--continue` build then reworked it. This is arm behaviour, not a protocol deviation. A reader of the blog should know that T's "design" phase can contain implementation.

### NOTE 12: memory and OOM.

`grep -c oom-kill kernel-oom.txt` gives 5 for pair 1 T and 2 for pair 4 T, and 0 for every other run. Ledger `oom` rows are attributed `own-limit`, and peak memory is 17,179,869,184 B, the 16 GiB limit. This matches the file. The runs were not killed.

## Claims checked and supported

- 12 of 12 runs are complete, with 0 replacements and 0 voids.
- Per-run starts and ends are the ledger launch and end timestamps.
- Peak disk is the ledger `writable_peak_bytes`.
- Peak memory is `mem_peak_bytes`.
- The leakage table is correct.
- The unscored-run costs are correct: $3.5404, $1.9558, $4.3703 and $55.6131, recomputed by my `acct()` from each run's `relay.jsonl`.
- The sign test is correctly not applied, because all six pairs tie.
- 0.96875 coverage is correct for the min–max range of 6 as an interval for the median.
- The model tables are correct.
- The bundle hash is correct.
- The pre-registration commit and its time are correct.
