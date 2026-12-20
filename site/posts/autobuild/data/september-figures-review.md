# Independent review of the figures audit (figures.md)

Reviewer scripts (my own; none of the worker's code reused):
`<local path>`
- `stream_audit.py` — parses every `stream.ndjson`: last `result.modelUsage` per model (4 fields), `costUSD`, `total_cost_usd`, AND an independent sum of per-assistant-message `usage` (dedup by message id) split main/subagent thread; init models; timestamps; spawn info.
- `exp1_figures.py` — joins stream totals to `store.jsonl` (asserts stream total == store total for every measured run) and computes paired/all-run estimands for tokens, wall-clock and list-price USD.
- `session_usage.py` — sums usage from the container's own Claude Code session transcripts (main + `subagents/*.jsonl`), a second source independent of the stream.
- `failed_costs.py` — cost of the non-measured attempts and of replicate runs.
- Outputs: `exp1_streams.jsonl`, `exp2_stream.json`, `fsck.txt`.

All commands were read-only (file reads, `git show/log/ls-tree/grep/diff`, `git fsck --unreachable --no-reflogs` without `--lost-found`, `docker ps -a` listing). Nothing was checked out, committed, run or deleted.

**Overall: the eight load-bearing numbers reproduce exactly. But three things the worker missed or got wrong change what the post may say:** (1) the four "failed/excluded" autobuild attempts DID run to completion and their streams are on disk: 249.9M tokens, more than all five measured pipeline runs combined; (2) replicate runs of the campaign's median pair exist on disk and give 38.9x and 116.5x instead of 12.55x; (3) in 3 of the 5 measured pairs the "pipeline" spawned only two implementer subagents and no reviewer, skeptic or judge. Also: the token ratio is not a dollar ratio. The stream's own list-price cost gives 14.6x paired total, against 57.1x in tokens.

---

## Item 1 — Exp 1 paired token figures: **APPROVE** (numbers), with required context

Command: `python3 -I review/stream_audit.py <INT>/data/runs/*/stream.ndjson > exp1_streams.jsonl; python3 -I review/exp1_figures.py exp1_streams.jsonl`

| pair | pipeline tokens | single tokens | ratio |
|---|---|---|---|
| pytest 6aa6188a41 | 4,488,709 | 911,886 | 4.92 |
| django 23ec619534 | 205,808,283 | 1,271,343 | 161.88 |
| django 70695700fc | 22,753,104 | 557,078 | 40.84 |
| django 8873e8db88 | 4,013,466 | 319,794 | 12.55 |
| sympy 4ce41a2657 | 4,893,990 | 1,173,995 | 4.17 |

- Paired total 241,957,552 / 4,234,096 = **57.145x**. Median of pair ratios **12.550x**, min 4.169x, max 161.883x. Largest task 205,808,283 / 241,957,552 = **85.06%**. All match.
- All-run totals: 241,957,552 / 4,468,057 = **54.153x**. The single-arm side includes the unpaired scikit-learn run (233,961). Pooled medians 4,893,990 / 734,482 = **6.663x**. PARKED.md (3d88702) line 18 reads "Pipeline median 4.9M tokens / 7.3 min; single agent median 0.7M / 2.3 min", so the "~7x median" is indeed a ratio of pooled medians. Confirmed.
- My stream recomputation equals the store's `total_tokens` for all 11 measured runs (asserted in the script).

Required context (new findings, see "Selection" below): the median pair (django 8873) has two same-prompt replicates on disk at 38.9x and 116.5x. Four completed-but-unrecorded pipeline attempts cost 249.9M tokens. Tokens are not dollars: list-price USD paired total is **14.63x**, the median pair **3.54x**, the range 1.35x–38.64x.

## Item 2 — Exp 1 wall-clock: **APPROVE**

Same script. Paired total 5,482.50 s / 758.08 s = **7.232x**. Median pair **8.222x**. Range **1.186x–18.083x** (pair ratios 1.19, 15.14, 18.08, 8.22, 2.01). Store `wall_clock_s` equals `metrics.json` `wall_clock_s` for every run. It agrees with stream first/last timestamps to within about 3 s (e.g. django 8873 pipeline: 305 s span vs 307.6 s recorded). All-run total 6.99x. Pooled medians 3.17x.
Context: the arms had different time caps (pipeline 10,800 s, single 3,600 s, from `metrics.json` `agent_timeout_s`). No measured run hit either cap. Two of the three failed 5d5c723891 pipeline attempts ran longer than the single arm's cap (4,207 s and 4,065 s).

## Item 3 — Exp 1 design facts: **APPROVE**, with one correction to the worker's wording

- Composite of 2 issues: `data/composites/corpus_final_capped.json` has `bundle_size: 2` and 11 `composite_ids`. Instance ids are `...__n2__...`.
- n=1 per cell in the campaign: every store record is `attempt: 1`; `attempts_planned` is 2 (autobuild) and 5 (opus_single). Confirmed.
- 0.75: both arms' `report.json` show FAIL_TO_PASS 3 passed / 1 failed with the same failing test, `['test_zero_matrix_add']`. The gold-patch control for that composite passes 4/4 (`composite_gold_control__...4ce41a2657.../report.json`). Confirmed.
- Stopping: transcript `624ddfb5...jsonl` line 6916, 2026-09-18T22:00:31.531Z, user: "I don't need the cost finding for simple tasks. You said we've done about 2/11 runs, after 5 runs stop the campaign." The frozen pre-registration (`<local path>`) has no early-stopping rule. The instruction said "5 runs" and was executed as 5 pairs. Confirmed.
- **Correction:** the worker writes "there is no within-arm repeat". That is true of the campaign store only. On disk, django 8873e8db88 was also run in both arms in a scored "readiness comparison" (2026-09-18 15:53–16:25Z, separate store since deleted; run dirs, metrics and report.json survive) and in a 2026-09-10 pilot. All six runs use byte-identical prompts per arm (md5 391ff875… pipeline, de427000… single), the same image, the same `arm_expectations` and the same timeouts. All resolved. See the Selection section.

## Item 4 — Model mismatch: **APPROVE** (the bars-file claim is wrong; the worker caught it)

Source: `system/init` `model` and final `result.modelUsage` per run (my `stream_audit.py`). Exp 2 is cross-checked against the container's own session transcripts.

Exp 1 measured runs (token share / list-price USD share):

| run | init model | modelUsage |
|---|---|---|
| pipeline pytest 6aa6 | claude-sonnet-5 | sonnet-5 100% |
| pipeline django 23ec | claude-sonnet-5 | sonnet-5 98.15% tok (83.7% $); **opus-5[1m] 1.85% tok (16.3% $)** |
| pipeline django 7069 | claude-sonnet-5 | sonnet-5 86.94% tok (51.5% $); **opus-5[1m] 13.06% tok (48.5% $)** |
| pipeline django 8873 | claude-sonnet-5 | sonnet-5 100% |
| pipeline sympy 4ce4 | claude-sonnet-5 | sonnet-5 100% |
| single (all 6) | claude-opus-5 | opus-5 98.98–100%, plus haiku-4-5 helper 0–1.02% in 4 of 6 |

- Opus subagents appear in 2 of 5 measured pipeline runs. Confirmed. (Among all completed pipeline attempts in the campaign, Opus appears in 5 of 9, because all three failed 5d5c attempts used it.)
- In Exp 1 the mismatch is **by design and documented**: `src/sbh/arms/autobuild.py` docstring says "the model flag differs from the control by design". The pre-registration names "Sonnet implementers, Opus on decomposition … skeptics and the termination judge".
- Exp 2 pipeline: init claude-sonnet-5 (all 40 init events). modelUsage sonnet-5 65,474,905 (**74.35%** tok, $19.57 = 33.7% $) and opus-5[1m] 22,582,558 (**25.65%** tok, $38.59 = **66.3%** of list-price $). The main thread is sonnet only; Opus appears only in subagents. Independent session-transcript sum: main sonnet 55,446,154; sub opus 22,581,712; sub sonnet 10,027,534.
- Exp 2 control: `model = opus` (transcript echo of the destroyed metrics.json, line 2370). The resolution to `claude-opus-5` is REASONED (same CLI alias, which resolved to claude-opus-5 in every Exp 1 run), not measured.
- BARS-FROZEN-2026-09-19.md §1, lines 21–24: "Treatment — the multi-agent pipeline, orchestrated by Opus" and "Same model, same permission posture…". **Contradicted by the executed run.** The RESULT doc (§"Three things", item 3) concedes the arms differ in model.

## Item 5 — Exp 2 figures: **APPROVE**

- Scores (`docs/plans/evidence-score-{control,treatment}-S0.json`, byte-identical to `<local path>`): treatment 91/91 pass (`resolved: True`, 346 passed). Control 90 pass / 1 fail, failing requirement `61` (`required_fraction 0.989010989`, `resolved: False`, stdout "1 failed, 345 passed", `test_r061_display_out_of_bounds_address_renders_ref_rather_than_raising`). Scores are raw and unadjusted. The held-out suite is 346 `def test_` across 91 requirement ids. The oracle and the scorer are identical between the two scoring commits (`git diff --stat cba0fb9 609de9d -- corpus/reckon/oracle` is empty; the staged `greenfield_scoring.py` is byte-identical to both commits).
- Pipeline: `metrics.json` wall_clock_s **9,690.66** and total_tokens **88,057,463**. My stream re-sum is 88,057,463. The independent container session transcripts (1 main + 52 subagent files) sum to 88,055,400 (99.998%). Subagents: `subagent_stats.spawned` **52**, and 52 subagent transcript files. Subagent tool calls **1,093** from the stream and 1,093 from the session transcripts (deduped by tool_use id). List-price cost $58.17.
- Control: 602.53 s, 1,363,571 tokens, 0 subagents survive only as the transcript echo (`71e271df...jsonl` line 2370, 2026-09-19T23:17:49Z) and in prose docs. **No primary artifact survives.** I searched: (a) `grep -rl` for `5a22405e33|1363571|1,363,571` over `claude-home/jobs`, `harness`, `<local path>` and `<local path>` (hits: score_control.json, which holds scores only and no cost, plus docs and unrelated wayback JSON); (b) `git log --all -S1363571` and `-S5a22405e33` (only a3c1258, the doc recording the destruction); (c) `git fsck --unreachable --no-reflogs` (4 blobs, 64 trees, 28 commits) with `git grep` over each, no hits; (d) `docker ps -a` and `docker volume ls` (no rkgf containers or volumes); (e) the session's background-task outputs and `rehearse_real_control2.txt` are gone. The control's scratch HOME, which would have held its session transcript, was inside the destroyed run dir. (The treatment's survived, which is how I cross-checked it.)
- Additional comparability fact: control `agent_timeout_s` 7,200 (echo) vs treatment 10,800 (`metrics.json`). The pipeline's 9,690 s would have exceeded the control's cap.

## Item 6 — The bar: **APPROVE**

- `git log --format='%h %cI %ct' -- docs/plans/BARS-FROZEN-2026-09-19.md` → `6632610 1789857267` (the commit time as epoch seconds; the local-offset ISO form is omitted here). `date -u -d @1789857267` gives **22:34:27Z**. It is the only commit that touches the file; `git diff 6632610 HEAD` on it is empty.
- First experimental arm launch: transcript line 2245, **2026-09-19T23:06:12.496Z**, `rehearse.sh real opus_single` (failed in seconds; run 8ac2238413). The scored control was launched 23:07:28Z and the treatment 23:18:49Z. Earlier runs 6693bcf889, 94d5c96341, c8e3138030 and 0c3495aa9c were `rehearse.sh stub`. Nuance: real-model calls did happen earlier, but none were runs on the task: `claude -p` token-rollup probes at 21:43–22:10Z (before the bar) and a container connectivity smoke at about 22:52Z (after the bar). The post should say "before the first experimental run", not "before any agent ran".
- Verbatim (lines 112–115): "If the coverage difference at the project stage is **under five percentage points** while the median cost ratio is **above 10x**, the pipeline is not earning its cost on this class of work." Lines 35–36 define coverage difference as "from the blinded judge". No judge output exists: no judge files in the job dir, and no tool call after 23:18Z references JUDGE-PROTOCOL or a judge. RESULT line 63 applies "Coverage difference: 1.1 percentage points", which is 1/91 = 1.0989 pp of held-out pass rate. "Median" is a single ratio (n=1). All confirmed.
- Additional facts a careful reader would want: (i) the bar text itself quotes Exp 1's range ("ratios span 4x to 162x", line 89) and calls the cost-ratio half "near-certain and therefore not interesting" (line 86). The 10x cost half was expected to be met, so the decision hinged on coverage. (ii) GATES-2026-09-19.md lines 256–264 declare the discrimination gate "fires anyway" although "the literal bar is not tripped" (the control did not get a full pass). That is a post-hoc judgement against the frozen wording. It is conservative in direction, but it depends on calling R61 a spec defect. (iii) The job summary (`<local path>`) says "agent 90/90", a drifted figure.

## Item 7 — Token accounting: **APPROVE**

- Code: `src/sbh/stream_metrics.py:400–428`. `_model_usage_total` sums `inputTokens + outputTokens + cacheCreationInputTokens + cacheReadInputTokens` over every `modelUsage` entry of the terminal result. Every Exp 1 store record and both Exp 2 metrics files carry `total_tokens_source = result.modelUsage`.
- **Subagents are included.** I checked this two ways, so a sum that silently omitted them would have shown up:
  1. Exp 1: summing per-message usage in the stream gives main-thread plus subagent-thread messages (`parent_tool_use_id` set) at 98.6–99.8% of modelUsage for pipeline runs (98.1–99.2% for single runs; the residue includes haiku helper calls that are not streamed). The main thread alone is far below it, e.g. django 23ec: main 197.88M + sub 7.56M = 205.43M vs modelUsage 205.81M; django 8873: main 2.05M + sub 1.93M = 3.98M vs 4.01M. modelUsage is the larger figure, not the smaller.
  2. Exp 2: the container's own session transcripts (`scratch/claude-home/projects/-workspace/77ef6d25…/` main + 52 `subagents/*.jsonl`) sum to 88,055,400 vs modelUsage 88,057,463. The Exp 2 session's own rollup probe (transcript line 551) also concluded "nested subagent tokens do roll up".
  - modelUsage is session-cumulative: every result event within a stream carries the identical modelUsage. `subagent_stats.completed == spawned` with `failed 0` for every measured pipeline run.
- Cache-read share: pipeline **98.82%** (5 runs), single **94.91%** (6 runs; 94.88% paired-only). Exp 2 pipeline 95.87%.

## Item 8 — Quarry corpus: **APPROVE**

From `git show worktree-experiment-design-greenfield:...`:
- `corpus/quarry/reference/quarry/**/*.py` = **7,408** lines (14,294 for all of `reference/`).
- Oracle: 6 test files with 115+182+192+261+113+78 = **941** `def test_`.
- Requirement definitions (`^\*\*R[0-9]{4}`): S0-A..F = 23+30+39+50+30+20 = **192**. F1/F2/F3 = 89+94+98 = **281**. The oracle references all 192 S0 ids and **0** feature-stage ids (R12xx–R14xx). Feature stages have no tests.
- No scored run: no quarry run dir or score file anywhere under the job dirs or repos, and no tool call in the Exp 2 transcript ran or scored quarry. Commit e2a100f's message: "The suite has never been run against the implementation."

---

## Method attack: comparability and selection

**Comparable in:** same per-task image, same task prompt (the pipeline prompt differs only by the `/autobuild:autobuild` prefix; arm system-prompt appendix 707 vs 321 chars), same SWE-bench evaluator and `report.json` scoring, `--effort medium` on both, interleaved arm order, and identical token code.
**Not comparable in:** model (by design in Exp 1, contrary to the frozen bar in Exp 2); time caps (Exp 1 10,800 vs 3,600 s; Exp 2 10,800 vs 7,200 s); and attrition (all harness failures fell on the pipeline arm).

**Correction to the worker: "the 4 failed/excluded records have NO run directory (NODIR)" is wrong in substance.** The store writes its own run_id on failure records (b6bd39…, ba57af…, 1c946d…, 9af535…), but the actual runs exist under the ids named in each failure's error text. They match by container name in the `reason` field and by timestamp (stream mtimes in local time; last event within 2 s of `recorded_at`). The transcript at line 6409/6414 links 271e63… to the first campaign item. In every case **the agent finished its work** and the harness crashed afterwards: post-run scan (UnicodeDecodeError) or patch capture (`git add` refusing gitignored `.claude/worktrees`/`.pipeline`, which are the pipeline's own artifacts). A failure record carries no token figure, a fact the harness's own commit d4fbf09 states.

| non-measured pipeline attempt | tokens | list $ | agent time | subagents |
|---|---|---|---|---|
| pytest 6aa6 (271e63…, then retried OK) | 6,213,375 | 2.31 | 574 s | 3 |
| pytest 5d5c attempt a (f43bd6…) | 38,890,633 | 23.99 | 4,207 s | 28 |
| pytest 5d5c attempt b (564113…) | 37,416,630 | 22.89 | 3,532 s | 35 |
| pytest 5d5c attempt c, excluded (53622d…) | 167,330,541 | 49.73 | 4,065 s | 30 |
| **sum** | **249,851,179** | **98.93** | **12,379 s** | |
| astropy, killed at halt (no result; lower bound) | 43,287 | — | 8 s logged | |

- All-in pipeline spend for the campaign = 491,852,018 tokens ($170.28 list). **50.8% of the tokens (58.1% of the dollars) went to attempts that appear in no figure.** The single arm had no harness failures. Its only extra run is scikit-learn 786fd3…, a completed run whose record a kill destroyed (234,269 tokens, $0.38), re-run as fa47ae….
- Dropping these does not bias the *paired* ratios: the failures were harness bugs, not outcome-based, and 5d5c has no single-agent run. But a reader would count the excluded task's three full attempts (243.6M tokens) as real pipeline cost. Pipeline attrition was 4 of 9 completed attempts (44%). Exp 2's own frozen bar treats more than 1 in 4 as disqualifying for quality claims; Exp 1 had no such rule. Note also that d4fbf09 cites the 6aa6 failed attempt as "~6.7M tokens"; the stream says 6,213,375.
- Had the first 6aa6 attempt been recorded, that pair's ratio would be 6.81x rather than 4.92x.

**Replicates the worker missed (django 8873e8db88, identical prompts and config, all resolved):**

| run | pipeline tokens | single tokens | token ratio | pipeline subagents |
|---|---|---|---|---|
| 2026-09-10 pilot (93e00ad / caa24d23) | 115,012,639 | 987,638 | 116.5x | 31 |
| 2026-09-18 15:53Z readiness (05d97cc / b00e00fd) | 14,869,095 | 381,976 | 38.9x | 16 |
| campaign (de216115 / a1a25718) | 4,013,466 | 319,794 | **12.55x** | 2 |

The campaign's median pair is the cheapest of three observations of that task. The pipeline's own tokens on one task span 28.7x across identical prompts. The readiness run used the same harness code (the only intervening commit, d4fbf09, fixes failure handling, not the arms) and the same day's skill; the pilot predates harness changes. The 12.55x median rests on n=1 cells with very large within-cell variance.

**What "autobuild" did in the cheap pairs:** in pytest 6aa6, django 8873 and sympy 4ce4 the pipeline spawned exactly 2 subagents, both `autobuild:implementer` (`subagent_stats.by_type`). The orchestrator verified and "judged" inline, with no unit-cutter, criteria-verifier, skeptic, done-judge or drift-auditor. The two expensive pairs ran the full set (23 and 27 subagents). Cost tracks whether the pipeline engaged its verification stages, and the pre-registration's "autobuild as it ships" (Opus decomposition, skeptics, judge) ran in only 2 of 5 measured pairs.

---

## What the post may and may not say

### Exp 1 (SWE-bench composites): may say
- Each task bundled two real SWE-bench issues. Five tasks were measured in both arms, one run per arm per task. The campaign stopped at five pairs on the owner's instruction, with no pre-set stopping rule. The planned repeat attempts never ran.
- Both arms scored identically on all five: four at 1.00, and one at 0.75 (3 of 4 required tests, the same test failing in both arms; the reference fix passes all 4). The experiment could not distinguish quality.
- Tokens per pair as tabled above. The pipeline used 57.1x the tokens in total across the five pairs. The median per-pair ratio was 12.5x and the range 4.2x–162x. One task accounts for 85% of the pipeline's tokens.
- "Tokens" means input + output + cache writes + cache reads, across all models including subagents. About 99% (pipeline) and 95% (single) are cache reads. It is not a dollar figure.
- At Claude Code's recorded list-price cost, the pipeline cost 14.6x in total ($71.35 vs $4.88); the median pair was 3.5x and the range 1.3x–39x.
- Wall-clock: 7.2x in total, median pair 8.2x, range 1.2x–18x.
- The arms differed in model by design: single agent claude-opus-5; pipeline orchestrated by claude-sonnet-5, with Opus subagents in 2 of the 5 measured runs (1.9% and 13.1% of those runs' tokens).
- In 3 of the 5 pairs the pipeline ran only two implementer subagents and none of its reviewer or judge agents. Those are the three cheapest pairs.
- Four further pipeline attempts finished their work but were lost to harness bugs. They used 249.9M tokens (about $99), more than all five measured pipeline runs combined, and appear in none of the figures. The single agent had no such losses.
- The same task, rerun with identical prompts, cost the pipeline 4.0M, 14.9M and 115.0M tokens (pair ratios 12.5x, 38.9x, 116x), so single-run ratios are noisy.

### Exp 1: must not say
- "~7x median" or "54x" as a paired result. The first is a ratio of pooled medians; the second includes an unpaired run.
- "Costs 57x more" or "57x the cost" without saying *tokens*. In list-price dollars it is 14.6x.
- "Same model", "Opus vs Opus", or that the pipeline was "orchestrated by Opus".
- That the 12.5x median is a stable estimate, or that no repeat data exist.
- That the three cheap pairs measured "the full autobuild pipeline".
- Any claim that autobuild improved quality.

### Exp 2 (greenfield, 91-requirement spec): may say
- One run per arm. The pipeline passed 91 of 91 requirements (346/346 held-out tests). The single agent passed 90 of 91 (345/346), missing R61: displaying an out-of-bounds cell address, where the test expects "#REF" and the agent returned blank. The authors consider the spec ambiguous on this point. Scores are reported raw, with no adjustment.
- Pipeline: 9,691 s, 88,057,463 tokens, 52 subagents and 1,093 subagent tool calls, about $58 at list price. A Sonnet orchestrator with Opus subagents; Opus was 26% of the tokens and 66% of the list-price cost.
- Single agent: 603 s, 1,363,571 tokens, no subagents. These figures come from the run's metrics file as printed in the session log; the raw trace and the file itself were destroyed and cannot be re-derived.
- Ratios, with the control side resting on that log: 16.1x wall-clock, 64.6x tokens.
- The decision bar was committed at 22:34:27Z, about 32 minutes before the first experimental run (verbatim text above). It defined coverage by a blinded judge that was never run. The 1.1-point difference used instead is the held-out pass-rate gap (1 of 91). With one run per arm, the "median" cost ratio is a single ratio.
- The time caps differed: 2 h for the single agent, 3 h for the pipeline. The pipeline needed 2.7 h.

### Exp 2: must not say
- "Same model", or "orchestrated by Opus".
- That the bar was applied exactly as pre-registered. The coverage measure was substituted, and the median is n=1.
- "90/90" or "91/91" for the single agent, or any adjusted score.
- That the control's cost was "measured from saved data".
- An Exp 2 *dollar* ratio as measured. The control's dollar cost was never recorded and is unrecoverable.
- "With the models held equal the gap would be larger" as a finding. It is reasoning, not a measurement.
- That the corpus "ceilinged" as a mechanical result of the frozen gate. The literal gate was not tripped (the control did not get a full pass); the authors judged it fired because they read R61 as a spec defect. Say it was their judgement.

### Harder ("quarry") corpus: may say
It was built but never verified: a 7,408-line reference implementation and 941 held-out tests, which reference every one of the 192 base-stage requirements. The 281 feature-stage requirements have no tests. It has never been run or scored. Nothing about autobuild may be claimed from it.
