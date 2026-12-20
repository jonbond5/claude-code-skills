# Introducing the bug ledger: bug status from tests, not from agents' notes

*December 20, 2026*

*A Claude Code plugin that derives a bug's status from its own reproducer test instead of from prose in memory notes. In a project where agents write both the code and the notes, a note that says a bug is open or fixed can go stale while later sessions keep believing it. This post covers what the ledger does, why it exists, how it was tested, and what is still unmeasured: I have not yet measured whether it reduces harm.*

**Disclosure:** These findings are AI-assisted and human-reviewed. Claude, working in Claude Code, wrote the ledger's code, ran the measurements and the reviews, and drafted this post from the project's written record. I directed the work, made the shipping decision and edited and approved the text. Every figure below comes from that record. Codes such as N1.1 point to entries in the project's private findings record; readers cannot open it, and the codes let the figures be traced. The orchestrating session (the main Claude session that dispatched the builder and reviewer agents) measured or checked most build-stage figures itself rather than by an independent review, and that part of the findings record has had no separate accuracy review. I say "measured" only where the record does.

## The problem: a note that says "fixed"

In a project where agents write all the code, the agents also write the notes. After a bug is found, a session records "bug X is open" in a memory file. Later sessions read the file and believe it. When the bug has since been fixed, an agent can spend real work on a problem that no longer exists. When the note says "fixed" and it is not, the bug gets ignored.

I wanted to know how bad this was before building anything. The project in question is a private data project, so I will describe it only by its shape: a large codebase, written almost entirely by agents over several months, with bug status scattered across memory notes, handoff files and plan backlogs.

## What the baseline measured

Before the tool was built, I asked for a baseline of how the existing approach behaved. It was frozen and reviewed independently. (Throughout, "independent reviewers" are separate Claude agents, not human reviewers; each was started fresh to attack work it had not built.) The headline: of 109 claims that a bug was open, 36 were stale (33.0%, 95% range 24.3% to 42.7%; measured, N1.1). Those are claims counted at one fixed moment. By surface the stale rate ranged widely, but the samples per surface were small (for example 7 of 13 in handoff files; N1.5).

Whether those stale claims cost much is a separate question, and the baseline was modest about it. Ten incidents showed an agent acting as if a stale claim were true (95% exact range about 4.8 to 18.4; N1.14). They came from five independent episodes (N1.15). In nine of the ten the agent only restated the stale claim. In one it did work premised on it (N1.16). The attributable cost was 46 tool calls, 40 of them in that one incident (N1.17).

The baseline was also corrected by its reviewers. A cost definition had been changed 48 seconds after the freeze, once the outcome was visible, and the change moved the headline cost about 50 times. It was moved into a labelled amendment, and the earlier larger figure was relabelled an upper bound.

A second, much larger study read the project's agent transcripts for waste and for cases where an agent's claim steered a decision and was later corrected. It verified 501 silent-waste incidents (N2.1). It also found that a ledger of the kind that had been designed could reach only a minority of the false beliefs behind them, about 13% to 28% depending on the labeller (reasoned from measured labels; N2.43). Most false beliefs were about things a bug ledger does not touch: numbers without provenance, premises passed to subagents, experiment verdicts.

That is a real limit, and I chose to build the ledger anyway, as the first tool of a planned set, with that number in front of me. It means that even a perfect result for this tool would leave most of the underlying problem in place.

## Why a replay benchmark

The obvious test is before and after: count stale claims or wasted calls for a month without the tool, a month with it. The second study showed that cannot see the effect at this project's pace. Decisions per 1,000 tool calls fell about ninefold from July to September (3.17 to 0.34) and reached 0.14 in November (N2.36), while decisions per 100 owner prompts rose from July to September (17.4 to 24.0) before falling to 10.7 in November (N2.37). No denominator gave a stable trend.

So a replay benchmark was built. It takes a transcript up to just before a past mistake, resumes the agent in a sandbox with and without the tool, stops it at its first intended action, and has a judge that does not know which arm it is looking at decide whether the agent avoided the mistake. The cases split into 256 practice cases and 587 sealed test cases (N2.59).

The instrument needed repeated repair, and it kept failing in instructive ways. The first pilot hit a usage limit partway through. All 144 judge calls errored and were stored as "unclear", 60 of 144 replays were refusals stored as "ok", and the run exited 0 with zero measured noise (N3.3, N3.4). An exit code of zero only says the process finished; the check that matters is on what the run produced and what is left over. A later review found that the test set's identifiers had leaked through hashes: hashing 35,742 candidates took 0.03 seconds and recovered all eight ids (seven of them test-split; N3.31). The audit added to catch such leaks then fired 38,467 times on correct input, so it could never have gated anything (N3.33).

The result is a frozen "before" measurement: agents replayed without the ledger repeated the original mistake in 30 of 57 bug-type clusters (N4.1). That count sits exactly on the threshold pre-registered for running the planned analysis, and three of the pre-registered alternative views fall below it (26, 29 and 20; N4.4). Of the 30 clusters, 12 rest on exactly 2 of 3 fails (N4.6). I report it as a baseline with a thin margin, not a comfortable one. The "after" arm, with the ledger present, has not been run. I come back to this at the end.

## The design

The ledger is a small Python command-line tool plus a few hooks. Its core idea is that nobody, human or agent, can assert that a bug is open. Each bug has a reproducer: normally one pytest test in its own file (a shell command with an expected failure message is also allowed), which fails exactly while the bug exists. The tool runs the test and derives the status. An entry is open while its reproducer fails. If the reproducer passes, the entry is flagged as stale. If a fixed entry's reproducer fails again, that is flagged as a regression. A reproducer that cannot be judged (a setup error, a skip, a different kind of failure) is "cannot judge", never a pass.

Two pieces sit on top of that:

- **A consistency check** copied into the project as an ordinary test, so a normal test run notices a ledger that disagrees with the code.
- **A guard on memory writes.** A hook inspects what an agent is about to write into its memory notes and refuses text that asserts a bug's status, pointing the agent at the ledger instead. It has a pattern layer and a small-model classifier layer. A session-start brief lists what the ledger currently derives as open. The brief is time-budgeted and can show cached states, each labelled with its age; the `check` command is the authoritative answer. The hooks act only in a project that has adopted the ledger, meaning a `.ledger/` folder at the git top level, and an environment switch (`BUG_LEDGER_GUARD=all`) overrides that.

The ledger is designed to resist honest mistakes and the shortcuts an agent under pressure plausibly takes: weakening a test, re-recording a reproducer, retiring a bug, hand-editing a status. It is not a security boundary, and the documentation says so. Someone who rewrites the whole git history defeats it. A fix that fakes a pass by changing `conftest.py`, a test-support module or the pytest configuration raises only a warning, not a failed check, and one made through a data helper or a fixture elsewhere raises nothing; only someone reviewing the commit catches it.

## Thirteen reviews, thirteen rejections

The builder's reports were not trusted, so each of the first thirteen build rounds was attacked by a fresh, independent reviewer instead. Across the build, every one of the thirteen reviews returned REJECT (N6.10). The orchestrating session reproduced each blocking finding itself before accepting it.

> **Figure 1 - Blocking findings per review** The classes of blocker narrowed over the thirteen reviews, from verdict semantics and the memory guard, to the reproducer fingerprint, to retirement handling. The count per review did not fall: 33 in all (N6.12). From review 8 on, only findings inside a stated threat model counted as blockers, so the later bars are not strictly comparable with the earlier ones. In review 12 the orchestrating session promoted one further finding that is not counted.

The narrowing is of classes, not of counts. The orchestrating session's own notes said the blockers were narrowing each round; the reports' headings say otherwise, and this post follows the reports. One caution on the picture: part of why the chain was long is that each fix closed the form of the problem a reviewer had reported, and the next reviewer found the next form. That reading is reasoned, not measured.

The builder's own mutation tests (deliberately broken variants of the code that the test suite should catch) were a weak instrument. They grew from 12 to 274 anchors (each anchor marks one place where the code is deliberately broken), and every full run through round six caught all of them (the orchestrating session's own runs in rounds two to five, the builder's in rounds one and six). On round nine, the orchestrating session's run left 21 of 201 alive (N6.15). The reviewers' own mutants were caught between 22% and 89% of the time, and never all of them:

| Review | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Reviewer mutants caught | 2/9 | 16/18 | 17/26 | 13/23 | 14/25 | 9/14 | 10/16 | 13/24 | 20/23 | 11/24 | 16/20 | 14/21 | 21/29 |

(Measured by each reviewer; N6.16. Review 10's figure comes from the project log rather than its report. For review 8 the report says 13 of 24 and the log 13 of 21; I use the report, and the difference is unresolved.)

### Lessons the reviews taught

**A verdict is not an exit code.** Review 1 showed that a database setup error was recorded as "reproduced", and that a skipped test counted as a pass. The verdict now comes only from exactly one test's call phase plus its failure signature.

**Held-out data, not the builder's data.** The first memory guard scored 19 of 19 on the lines its builder had used, and 15 of 40 on held-out lines (37.5%; N6.3). Later the rebuilt guard scored 40 of 40 on the builder's development set and 18 of 60 on a first held-out corpus (N6.18). The cause was ordinary: the classifier's model call inherited the operator's whole environment, including global rules and an output style, and answered "no claim" to a plain status line. The fix isolated the call.

> **Figure 2 - Memory guard recall, own lines versus held-out lines** The builder's own lines gave full marks twice. Held-out lines gave 15 of 40 and 18 of 60 on earlier builds, and 79 of 80 for the isolated-classifier guard in a pre-registered run on a second corpus written by an independent agent with no access to the detector (95% range 93.3% to 99.8%; N6.23). The release re-measure also gave 79 of 80 on new notes (N6.25). The first held-out corpus was later contaminated, because one of its lines reached the builder's development set through the orchestrating session's own fix brief, so it counts as diagnostic only (N6.19).

That contamination is worth stating plainly: the orchestrating session is itself a leak path. The second corpus (160 lines: 80 status claims and 80 harmless lines, with 36 of the status lines naming the bug only by its mechanism) was found in the builder's tree zero times on every version checked (N6.20), and a blind label audit agreed with the writers' labels on 159 of 160 lines (N6.21). The thresholds for the final run were set before running it, by the orchestrating session, and it flagged them as its most overturnable decision (N6.22).

**Measure each layer on its own.** A structure rule added to catch status lists built by edits blocked 28 of 36 harmless notes (78%, 95% range 62% to 88%; N6.26). The classifier alone, on the same notes, blocked none (0 of 36). The deterministic layer added to support the classifier was worse than the statistical layer it was meant to support.

**Fix the class, not the instance.** Reviews 2 to 5 each defeated the reproducer fingerprint in a new form: a shadowed definition, module-level code, sibling tests, and pytest's implicit setup. Each fix kept the reported form closed and left the next open. At round six the orchestrating session inverted the design: fingerprint the whole file minus parts provably inert, and fail closed. That is "start from what is provably irrelevant" instead of enumerating what counts.

The same lesson applied to retirement. Reviews 4 to 13 kept finding that a remedy the tool itself named was a laundering route: a command meant to re-record a weakened reproducer, a hand-written tombstone, a removal exit, a duplicate close. Every exit a tool names is an attack surface, and an error message that names an exit is an invitation to use it.

**A field written into a ledger file is evidence to re-derive, never a fact.** Review 13's four blockers shared one class: a ledger file's fields were trusted without being re-derived. One hand-edited field of a re-recorded event removed its flag. A hand-edited environment field turned a red into a note. That principle became the trust model for the last round: a field-by-field table of what each stored value is re-derived from, and an edit-every-field fuzz test. The fuzz test was shown failing before it was shown passing: on the previous code 9 of 10 scenarios failed (54 of 72 single-field edits to a removal tombstone went unflagged), and on the new code 10 of 10 passed (N6.34). That is builder-reported, spot-confirmed by the orchestrating session's suite run, and the original failing run was lost in a system shutdown and regenerated. No attack-style review has examined that table, so whether it is complete is untested.

**Honest use has a cost, and it is measurable.** A reviewer measured the reproducer fingerprint against the first project's real history and found it flipped on 76.9% of 1,276 commit pairs (N6.29). A closed bug would have gone red on about four of five later commits. The fix, a dedicated one-test file per reproducer, brought the measured rate to 0.18 flips per file-month (range 0.11 to 0.28; N6.30). A tool can survive every attack and still be unusable on the repository it was built for. Only a measurement on real history showed that.

## Deciding to stop

The chain did not end in an approval. It ended because I decided the weekly usage I was spending on hardening the ledger had become too high. I told the orchestrating session to finish the round in progress and prepare a release. It read that as: stop iterating towards an approval, run one bounded release-readiness review limited to blockers (leaks, broken install or upgrade, data loss, false alarms in honest use, documentation promising what the code does not do), do one fix pass, and publish everything else as documented limits.

I could have kept going. More rounds would probably have found more defects, and the record does not support any claim that the next round would have been the last. The classes had narrowed, the core idea (status derived from a test) had held up from mid-chain onward, and almost all of the remaining findings concerned how retirements are handled, which has its own written section of known limitations. I chose to ship with those limits stated, rather than spend more of that weekly usage on another round.

## The review that found what thirteen had not

The release-readiness review blocked the release with three blockers, all of which the orchestrating session confirmed in the code (N6.35):

1. **A leak.** Test data paraphrased my private memory notes almost word for word, and about 50 test, documentation and classifier-prompt lines used the private project's domain nouns. The automated leak gate passed all of it. A pattern-based gate misses paraphrase. A reviewer reading as a person would read caught it. The nouns were removed, five patterns were added to the gate with tests in both directions (61 checks, 0 failed), and a scan of the exact public copy for 30 identifying terms found none (N6.37).
2. **A broken install and upgrade path.** The install command told users to paste hook configuration into their settings. Under the plugin, which registers its own hooks, that paste would have registered them a second time and pinned a versioned path that disappears on the next plugin update. After that update, the hook would exit with an error that blocks every tool call in every project. The install message is now plugin-aware and prints no hook configuration. The worst failure of a guard is the one that disables its host.
3. **Documentation against code.** The shell-write backstop snapshotted every project's memory rather than only the current project's, while the documentation said "this project's".

The orchestrating session also made one product decision of its own at this stage, which it self-ratified and flagged as the most overturnable choice in the release: the guard and the session brief now act only in projects that have adopted the ledger (a `.ledger/` folder at the repository top). As built, the guard made three classifier calls per judged write in every project a user opened, which for someone who installs it casually is a reason to switch it off. An environment switch restores the every-project behaviour.

That change had its own quiet consequence. The attack-regression runner stripped the ledger's environment and ran in scratch directories that had not adopted the ledger, so the guard sat out, and scripts that checked for "no false block" would have passed for the wrong reason. Only a crash and four attacks getting through exposed it. The runner now forces the guard on, the final run was 40 of 40 scripts as expected, and a known-bad demonstration run exits 1, so the runner is shown able to fail (N6.36).

## The classifier moved on unchanged inputs

After the fix pass the orchestrating session re-measured the memory guard's classifier on the same 160 held-out lines it had been tested on in round 13. The false blocks rose:

> **Figure 3 - Classifier false blocks on the same lines** On a new note, the classifier wrongly blocked 0 of 80 harmless lines in round 13 and 5 of 80 at release (95% ranges 0% to 4.6%, and about 3% to 14%). On an edit it was 1 of 80, then 4 of 80 (95% Wilson ranges computed from the counts: about 0.2% to 6.7%, and 2.0% to 12.2%). Panel B runs the previous and the shipped prompt side by side, three runs each, on the 12 lines that quote status words: 4, 3 and 7 blocked against 2, 3 and 3 (N6.25, N6.23).

Every false block was a harmless note that quoted status words, specifically a lesson that quotes status words (5 of 12 such lines). The pattern layer blocked none. The bar, set in advance by the orchestrating session, was at most 4 of 80 false blocks, and the new-note path missed it with 5. The same-day comparison of old and new prompt (three runs each, over those 12 lines) shows the shipped prompt behaving no worse than the old one, so the rise points to the classifier model's behaviour, not to the last prompt edit. If the model is the cause, the model behind a fixed prompt is not a fixed instrument. The miss was accepted for release under my direction to ship with the limits written down, and the figures are published with their ranges; any figure for this classifier needs a date and a warning that it moves. The catch rate stayed close: 79 of 80 on new notes, and 78 of 80 on edits (about 91% to 99%). In a directory that has not adopted the ledger, 0 of 80 lines were blocked, as designed.

One more honesty point: the 160-line corpus is no longer pristine. It was re-measured every round, the orchestrating session looked at which lines differed between runs, and at release it tagged the false blocks by style. The builder never saw it. But the series is a tracked measurement on a corpus the orchestrating session has partly read, and the follow-up the record asks for is a fresh held-out set.

## What I have not measured

This is the part that matters most, so I will say it directly.

- **I have not run the before-and-after comparison.** The benchmark's "ledger present" arm has not been run, and the sealed test set has not been unsealed. I make no claim that the ledger reduces harm. What exists is a frozen baseline of agents without it, and a tool that survived thirteen attacks only in the sense that it was fixed after each.
- **The last round was never attacked.** The trust model and its fuzz test were not examined by an attack-style review, and no mutation run was made on the shipped code after the fix pass. A mutation run on the last hardening round caught 274 of 274 variants and left none alive (N6.33), but the fix pass changed code afterwards.
- **No test count is tied to the shipped code.** 694 passed is recorded for the last hardening round (N6.14); the fix pass added tests.
- **The ledger could reach only a minority of the problem**: about 13% to 28% of verified false beliefs, a range reasoned from one study's labels (N2.43).
- **The tool's own check is slow on some projects.** On the first adopting project's tests, checking 10 entries took about 16 seconds and checking 30 about 47 (N6.31), and its reproducers need per-run database isolation before adoption there. Migrating that project's existing notes was never done.
- **The classifier's false blocks on lessons quoting status words** are open: tune on a development set, then measure on fresh lines.

The documented limits also cover things the build could not remove: retirement is a checked claim and not a proof, with visibility as the backstop; a retired bug is no longer watched; environment-caused reds need an explicit `reattest`; and bugs with no runnable reproducer stay candidates, since the ledger does not pretend to know their status.

## Trying it

The plugin is published in the same public repository as this site, under its `plugins` folder, at version 0.1.0. To install it, add that repository as a plugin marketplace in Claude Code (`/plugin marketplace add` followed by the repository's owner and name), run `/plugin install bug-ledger`, and start a new session so the hooks load. Then adopt each repository once with the plugin's `install` command (`python3 -m bug_ledger install <repo>`, run with the plugin's `skills/bug-ledger` folder on `PYTHONPATH`), which writes a consistency test and a `.ledger/` folder; commit both. Its documentation includes the full list of known limitations, a design note and a page listing what each stored field is re-derived from. It requires Python 3.11 or later, git and pytest, and its hooks act only in projects that contain a `.ledger/` folder.

If you use it, treat my numbers as measured on one project's test corpus at the time stated, and treat the guard as a consistency tool. It will not stop a determined forger, and I do not yet know whether it makes agents waste less.
