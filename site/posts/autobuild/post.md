# On a build Opus 5.5 aces alone, my multi-agent pipeline matched a single agent at about 26 times the cost



*December 19, 2026*

*`autobuild` is a multi-agent Claude Code harness plugin I built to add reviewing agents that catch the errors one agent ships. In six pre-registered pairs on an application build, a single Opus 5.5 agent matched it on every requirement at a median of about a twenty-sixth of its list-price cost.*



**Disclosure:** These findings are AI-assisted and human-reviewed. Claude, working in Claude Code, wrote all of `autobuild`'s code and designed, built and ran the experiments. I directed the work and reviewed it. Claude also drafted this post from my interviews and the run records; I edited and approved it. 

> **Timeline**

<picture><source media="(max-width: 600px)" srcset="figures/timeline-narrow.svg"><img src="figures/timeline.svg" alt="Timeline: first planning-and-review skills May 29; autobuild built July 31 to September 8; September experiments September 8 to 19 on Opus 5; Opus 5.5 re-run planned November 3; FeatureBench rehearsal and pilot November 4; reckon rehearsals and quarry pilot November 13 to 15."></picture>







`autobuild`, a Claude Code plugin that grew out of skills I first built on Opus 4.7, handed a request like "build me a feature that does X" to critics, builders, reviewers and a judge. Watching it run, I kept seeing reviewers report "found X errors in the design, spawning an architect agent to fix them," and assumed a single agent would have built those errors in.



To test that, I ran six pre-registered pairs on Opus 5.5, each building reckon, a 91-requirement application, once with `autobuild` and once with a single agent. All twelve runs passed every requirement, so the pre-registered verdict is "no measurable difference," at a ceiling that left review nothing to prevent. `autobuild` cost a median of 26 times as much in list-price dollars (15 to 121 times across pairs), 46 times the tokens and 9.7 times the time. Its own final judge still rated two of its runs incomplete.



Two harder tasks were chosen so that a single agent could not max them out, yet the single agent alone scored 99.6% and 100%. Neither got a paired run.



## Why I built it

In May 2026, in my experience, Claude Opus 4.7 struggled with builds that ran for hours: the original ask got diluted until requirements were lost, which I came to call context rot. My first answer, planning-and-review skills whose critics attacked a plan before anything was built, didn't scale, so at the end of July I asked an Opus 5 session to edit them "to grant you more autonomy." The next day it replaced them with `autobuild`.[^sf]



## How `autobuild` works

An optional design stage sets critics on the plan. Builders work in parallel, each on its own copy of the code, and review lenses and a skeptic per acceptance criterion try to break the result. Last, an independent judge holding the original request word for word decides whether the run is done, my answer to context rot (Figure 1).

> **Figure 1 — A single agent vs `autobuild`** The single agent works a request in one loop. `autobuild` spreads it across design critics, parallel builders, reviewers and an independent judge, and each stacked stage is a place its extra tokens go. No September run used the design stage, and my harness began every Opus 5.5 build with it.





> **Table 1 — How `autobuild` grew** `autobuild` went from four agents to sixteen in five and a half weeks. Two days after a commit said prose could not enforce its recipe, the code that did enforce it was deleted.

| Date | Change |
|---|---|
| July 31 | Replaces the planning skills, with four agents |
| August 7 | Verification step moved into code after two documented steps were found never to have run ("Recipe prose is not an enforcement surface") |
| August 9 | About 2,600 lines of code enforcing the recipe deleted, after they blocked other sessions |
| September 8–9 | Version 0.2.0 with sixteen agents, plus three cleanup commits: the version I tested |



## First look: September (Opus 5 and Sonnet 5)

In September, with one run per arm, quality tied on five composite SWE-bench tasks (Table 2).[^composite] On reckon, described below, the single agent missed one requirement, R61, where the experiment's notes judged the specification ambiguous. Cost did not tie: `autobuild`'s multiple swung widely from task to task (Table 3, Figure 2).[^tokens]



> **Table 2 — Quality, September** Both arms scored the same on every SWE-bench task, whether or not `autobuild` ran its review stage. `autobuild`'s only edge was one requirement of 91 on reckon. One run per arm per task. SWE-bench scores are the fraction of a task's required tests that pass; on the 0.75 task the same test failed in both arms, and the reference fix passes all four. reckon scores are requirements passed on held-out tests, reported raw.

| Task | `autobuild` | Single agent | `autobuild` subagents | Did review, skeptics and judge run? |
|---|---|---|---|---|
| SWE-bench: pytest 6aa6188a41 | 1.00 | 1.00 | 2 | No |
| SWE-bench: django 23ec619534 | 1.00 | 1.00 | 23 | Yes, with general-purpose stand-ins for some lenses |
| SWE-bench: django 70695700fc | 1.00 | 1.00 | 27 | Yes, with general-purpose stand-ins for some lenses |
| SWE-bench: django 8873e8db88 | 1.00 | 1.00 | 2 | No |
| SWE-bench: sympy 4ce41a2657 | 0.75 | 0.75 | 2 | No |
| reckon, 91 requirements | 91/91 (346/346 tests) | 90/91 (345/346 tests; missed R61) | 52 | Yes, security lens only |





> **Table 3 — Cost, September** `autobuild` cost more on every measure, 57.1× in SWE-bench tokens but 14.6× in dollars. Four `autobuild` attempts lost to bugs in my harness cost more than the five measured runs combined. Ratios are `autobuild` ÷ single agent.

| Measure | SWE-bench, five tasks | reckon |
|---|---|---|
| Tokens, total | 57.1× | 64.6× |
| List-price dollars, total | 14.6× ($71.35 vs $4.88) | Not available; the single agent's figures survive only as one transcript line, with no dollars |
| Tokens, median pair | 12.55× | n/a, one run per arm |
| List-price dollars, median pair | 3.5× | n/a |
| Tokens, range across pairs | 4.2× to 162× | n/a |
| List-price dollars, range across pairs | 1.35× to 38.6× | n/a |
| Largest task's share of `autobuild`'s tokens | 85% | n/a |
| Wall-clock time | 7.2× in total (91 vs 13 minutes); median pair 8.2× | 16.1× (2 h 42 min vs 10 min) |
| Four `autobuild` attempts lost to harness bugs, not counted above | 249.9M tokens, about $99 | |



> **Figure 2 — Per-task cost, September SWE-bench (log scale)** Every task scored the same in both arms, yet `autobuild` cost 4.2× to 162× the single agent in tokens and 1.35× to 38.6× in dollars. The multiple is noisy. Three runs of one task gave 12.55× to 116.5× in tokens (3.5× to 32.7× in dollars). Review ran in two of those three runs and not in the third.





## The six-pair comparison on Opus 5.5

In November, three small rehearsals on reckon, not pre-registered, showed the same tie at about 32 times the cost in dollars, but a 10 GB disk limit cut off three of `autobuild`'s five runs before its pipeline finished, and single-agent pilots on two harder tasks left no room for a gain (below). The six pairs were built to fix the disk problem.



reckon is a spreadsheet-style calculation engine specified by 91 numbered requirements, several of which depart on purpose from familiar spreadsheets so that recalling one doesn't help. Each arm saw the specification and 13 of its 346 acceptance tests; the rest never entered the run. It is a fair, fully automatic test of building to a specification, though not a hard one.



The plan, including the quality verdict's wording, was committed before the first scored run (Table 4). Both arms ran Opus 5.5 at xhigh effort at the top level, with 12 hours, 60 GB of disk and 16 GB of memory per run. An `autobuild` run counted only once its final judge had ruled. All twelve finished on their own; none was replaced.



> **Table 4 — September and the six pairs, as run** The six pairs put both arms on the same top-level model and the same caps, fixed their rules before the first scored run, and every run finished. They ran only reckon's first build, which the single agent maxes out, and no harder task.

| | September (Opus 5 and Sonnet 5) | Six pairs (Opus 5.5) |
|---|---|---|
| Design | Five SWE-bench pairs and one reckon pair, one run per arm; stopped at five pairs with no stopping rule set in advance | Six pairs on reckon's first build, one run at a time, `autobuild` first in alternate pairs; six pairs fixed in advance, no early stopping |
| Rules fixed in advance | SWE-bench: a plan fixed in advance, with no stopping rule. reckon: a pass bar committed shortly before the first run and not applied as written; its blinded judge never ran | A plan committed before the first scored run: caps, rules for finishing and replacing a run, target measures and the quality verdict's wording. One amendment: the change was made before any score was read, and written into the plan after an independent reviewer flagged it |
| Top-level model | `autobuild`: Sonnet orchestrator. Single agent: Opus | Opus 5.5 for both |
| Effort | Medium for both | Single agent: xhigh throughout. `autobuild`: xhigh at the top level; its own agents a mix of xhigh and high, with medium or low for a few helpers |
| Caps | `autobuild` 3 h; single agent 1 h on SWE-bench and 2 h on reckon, where `autobuild` took 2.7 h | 12 h, 60 GB of disk and 16 GB of memory per run, the same for both. No run reached the time or disk cap; the costliest `autobuild` run finished 17 minutes inside the time cap and hit its memory limit five times, losing a Python process each time but not the run |
| Did `autobuild` run as designed? | No design stage in any run. Review skipped in 3 of 5 SWE-bench pairs, and my harness checked only that some subagent ran. Five of six review lenses missing | My harness ran the design stage before every build, a default carried over from November, whose plan flagged it as its most debatable choice. The real review plugin. Every run reached the final judge, which rated the work incomplete in two |
| Isolation | FeatureBench leaked through my setup | Each run in its own home behind an egress proxy, audited for leaks before scoring: eleven clean, and one `autobuild` run an attempted leak that found nothing |
| Failed runs | Four lost attempts excluded | None: twelve of twelve finished, none replaced |
| Cost | Tokens and dollars for SWE-bench; reckon's single-agent cost survives only in a transcript | List-price dollars beside tokens for every run |
| Harder tasks | FeatureBench voided; no harder task run | None paired. November single-agent pilots: quarry 99.6%, FeatureBench 100% (Table 6) |



### Results

Quality tied at the ceiling (Table 5). Every run passed all 91 requirements and all 346 held-out tests, so the pre-registered verdict, "no measurable difference," cannot show a difference either way. The scorer can fail a build: a drill run cut short by a tiny disk limit scored 9 of 91. The tie was no surprise.[^shake]



Cost did not tie. An `autobuild` build took 2.1 to 11.7 hours and $70 to $432 at list price; the single agent took 17 to 24 minutes and $3 to $5 (Table 5, Figure 3).[^usd] That does not make design review worthless: on reckon the tests left review nothing to catch, and `autobuild` paid about 26 times the dollars to find that out.



The pipeline also disagreed with itself. Its final judge, holding my request word for word, rated the work incomplete in two runs that the held-out tests passed in full, calling one "partial." In both, the judge called the engine itself finished or in good shape. Most of its objections were about the pipeline's own housekeeping, such as commits left on side branches and missing trace records, plus one narrow, partly unconfirmed edge case in the code per run that the tests did not cover.



Four disclosures belong beside the numbers. First, one rule changed after the freeze, before any score was read: the harness's check that a run had finished was widened to recognise the final judge's verdict when it was formatted differently. Under the frozen check, two `autobuild` runs would have been re-run, including the costliest, which sets the top of every range; replacing either could also have moved the median. Second, that run finished about 17 minutes inside the 12-hour cap and hit its 16 GB memory limit five times; each time the kernel killed a Python process inside it, but the run carried on. Third, in five of the six `autobuild` runs the design stage had already built the engine before the build stage began. Fourth, a leak audit rated eleven runs clean and one `autobuild` run an attempted leak, a look for leftover files that found nothing; by the rules, its score counts.



> **Table 5 — The six pairs: reckon's first build, Opus 5.5** Every run of both arms passed all 91 requirements and all 346 held-out tests. `autobuild` cost more in every pair on every measure, and its own final judge rated two of its six runs incomplete. Ratios are `autobuild` ÷ single agent; with six pairs, the range of the ratios is a 96.9% confidence interval for the median ratio.

| Pair | Requirements, `autobuild` / single | List-price $, `autobuild` / single | Tokens, `autobuild` / single | Time, `autobuild` / single | `autobuild`'s final judge | $ ratio | Token ratio | Time ratio |
|---|---|---|---|---|---|---|---|---|
| 1 | 91 / 91 | 432.39 / 3.57 | 643.5M / 2.31M | 11 h 43 min / 19 min | Incomplete ("partial") | 121.1× | 278.0× | 37.7× |
| 2 | 91 / 91 | 75.54 / 5.07 | 103.4M / 4.88M | 3 h 17 min / 24 min | Satisfied | 14.9× | 21.2× | 8.2× |
| 3 | 91 / 91 | 100.37 / 5.23 | 141.9M / 6.24M | 3 h 14 min / 24 min | Incomplete | 19.2× | 22.7× | 8.2× |
| 4 | 91 / 91 | 202.36 / 3.75 | 262.7M / 2.70M | 6 h 43 min / 20 min | Satisfied | 54.0× | 97.2× | 20.5× |
| 5 | 91 / 91 | 69.51 / 3.40 | 94.0M / 2.21M | 2 h 6 min / 17 min | Satisfied | 20.5× | 42.6× | 7.3× |
| 6 | 91 / 91 | 135.59 / 4.21 | 169.1M / 3.42M | 3 h 45 min / 20 min | Satisfied | 32.2× | 49.4× | 11.1× |
| Median of pair ratios | | | | | | 26.3× | 46.0× | 9.7× |
| Range of pair ratios | | | | | | 14.9× to 121.1× | 21.2× to 278.0× | 7.3× to 37.7× |
| Total | | 1,015.75 / 25.22 | 1,414.7M / 21.8M | 30 h 48 min / 2 h 4 min | | 40.3× | 65.0× | 15.0× |



> **Figure 3 — Cost multiples per pair, reckon's first build (log scale)** At the same score, 91 of 91 in every run, `autobuild` cost more than the single agent in every pair on every measure: a median of 26× in list-price dollars, 46× in tokens and 9.7× in time. The spread is wide, and one run, which finished 17 minutes inside the time cap, sets the top of all three ranges.



### The harder tasks

quarry is a relational query engine built in four chained stages. In a November pilot the single agent passed all but two of its requirements in both attempts, far above the range the plan had set in advance for a paired run, so under the plan's rule none was run (Table 6). On FeatureBench, a benchmark of complex feature tasks where my own setup leaked answers in September, the single agent alone passed all three November pilot tasks, and I parked it. Isolation has limits there too: one September single-agent file came within about 15 lines of the upstream code from the specification alone, possibly from memory.



> **Table 6 — quarry, single agent only, Opus 5.5 pilot** The single agent passed 477 of 479 requirements in both attempts, far above the 77% limit the plan set so that a task could show a gain. Both attempts missed the same two base requirements, on whether a keyword token keeps its source spelling, which the specification may not settle.

| Stage | Requirements scored | Attempt 1 | Attempt 2 |
|---|---|---|---|
| Base engine | 192 | 190 | 190 |
| Feature 1 | 92 | 92 | 92 |
| Feature 2 | 95 | 95 | 95 |
| Feature 3 | 100 | 100 | 100 |
| All four stages | 479 | 477 (99.6%) | 477 (99.6%) |



## What this does and doesn't show

1. **The task was too easy.** A tie at the ceiling cannot separate a better model from an easy task. September's SWE-bench pool needed a median of 9 added lines, a cannon to kill a fly.
2. **The sample is small.** Six pairs on one task, with wide cost ranges.
3. **One rule changed after the freeze,** as described above, and the top of every range rests on it.
4. **Nothing harder was compared.** The single agent left neither harder task room for a quality gain.
5. **The dollars are list price.** I paid by subscription.
6. **Effort differed below the top level.** September's arms also differed in model and time cap, so September is background (Table 4).



None of this shows that `autobuild` was a waste of time, or that multi-agent pipelines don't work. My unmeasured impression is that recent Claude models and the Claude Code harness have stopped acting "lazy", and Opus 5.5 seems to keep working rather than stop for a go-ahead.

## What I'd do differently

I would design the experiments myself instead of delegating that to Claude, since the mismatched models, the blinded judge that never ran and the uneven caps were failures of design and of following it. I would also build from what the labs publish. Anthropic's "Building effective agents" (December 2024) describes evaluator-optimizer and orchestrator-workers patterns: one call generating while another evaluates in a loop, and a central model delegating parts of a task. That post came first, and I reached similar shapes by intuition. It also advises considering "adding complexity only when it demonstrably improves outcomes," the test `autobuild` has not yet passed. "How we built our multi-agent research system" (June 2025) reports multi-agent systems using about 15× more tokens than chats, and notes that "most coding tasks involve fewer truly parallelizable tasks than research." That overlap suggests my intuition was on the right track, and it is part of why I'll try again.

## What's next?

This version of `autobuild` is retired, and its last published version is 0.2.0. The six pairs tested the version I used for my own building into October. The next iteration will start from published guidance and enforce its mandatory stages in code, and I will design its experiments for Claude to build and run. Since a single Opus 5.5 agent maxed out or nearly maxed out every task it was given, the first job is finding tasks that fit `autobuild`'s purpose and that a single agent cannot max out.



---

### Footnotes

[^sf]: The software factory was an earlier multi-agent prototype for a different problem; it inspired `autobuild`.

[^composite]: Each composite task bundled two SWE-bench issues from the same repository into one request, and was scored with the SWE-bench evaluator. A task's score is the fraction of its required tests that pass after the agent's patch.

[^tokens]: "Tokens" means input plus output plus cache writes plus cache reads, summed across every model and every subagent, from the per-model usage that Claude Code reports at the end of a session. An independent review re-summed per-message usage to confirm that subagent tokens are included and, for the application build, checked the total against the container's own session transcripts, which agreed to 99.998%. Dollars are the list-price cost Claude Code recorded, not an invoice. On Opus 5.5, tokens and dollars are summed from the harness's log of every API response, deduplicated by message ID; in November this equalled Claude Code's own per-model totals exactly for every run that finished, and for the six pairs an independent reviewer re-derived every figure from the log. Cache reads, context re-read from a prompt cache, are billed at a fraction of the normal input rate; in September they were about 99% of `autobuild`'s SWE-bench tokens and 95% of the single agent's, and in the six pairs 92–94% of `autobuild`'s and 88–94% of the single agent's.

[^usd]: The six pairs were billed to my Claude subscription, not to the API, so their dollars are what the same usage would cost at API list prices, not money I spent. Seven responses cut off mid-stream in the costliest run were dropped by rule, 0.07% of its tokens.

[^shake]: The November rehearsals had scored 91 of 91 in every run, so I expected quality to saturate. Before the plan was frozen, an unscored shakedown pair also scored 91 of 91 in both arms, and the session running the experiment read those scores before freezing the plan. The quality measure and its verdict wording had been written down before that shakedown ran.



### Links

- Run data: [LINK: run data]
- `autobuild` plugin, retired; last published version 0.2.0: [LINK: tag v0.2.0 of https://github.com/jonbond5/claude-code-skills; note the three September 9 cleanup commits]
- Anthropic, "Building effective agents" (published December 19, 2024): https://www.anthropic.com/engineering/building-effective-agents
- Anthropic, "How we built our multi-agent research system" (published June 13, 2025): https://www.anthropic.com/engineering/multi-agent-research-system
- FeatureBench: arXiv 2602.10975, https://github.com/LiberCoders/FeatureBench

### Acknowledgements

Claude, working in Claude Code, wrote `autobuild` and the experiment harness, designed, built and ran the experiments, and drafted this post. I directed the work, reviewed it, and edited the post.

