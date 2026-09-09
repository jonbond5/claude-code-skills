# Job: build a feature

The main recipe. Everything here runs on git, the task list, and subagents. There is no CLI to call
and no state to register — if a step below reads like bookkeeping, it is a git command.

## 1. Anchor the ask

Open the run note (`SKILL.md` step 4) and record the user's ask **verbatim**. Pick a `<slug>` — two
or three words from the ask plus four random characters, e.g. `retry-backoff-k7f2`. That slug is your
branch namespace and your run note's filename, and its uniqueness is the only thing separating you
from another session building in this same repository.

Derive **1–5 binary, observable** acceptance criteria — "done when the endpoint returns 200 for a
valid payload", never "improve the API".

If the ask is too vague to yield a single observable criterion, that is the one question worth asking
— see the asking rule at the top of `SKILL.md`, which owns it. Otherwise derive the criteria, state
the assumption you made, and carry on.

Then record the base:

```
git -C <repo> rev-parse HEAD
```

Every later diff is against that SHA. Write it in the run note. **Do not re-derive it later from
`HEAD`** — another session may have committed in the meantime, and a moving base silently shrinks
every diff you are about to inspect.

## 2. Scout, once

One `Explore` subagent, `model: sonnet`, thoroughness `medium`. Ask for, in one brief:

- where this lands (1–3 files);
- what already does part of it (with `file:line`, labelled use-as-is / extend / avoid);
- the test files nearest the change;
- anything that makes the feature impossible as scoped;
- **how this project's code is EXECUTED** — is there a running service container, and does it
  bind-mount the checkout? Ask for the container name and the output of
  `docker inspect -f '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}' <name>`.
  A container that mounts the main checkout and not `.claude/worktrees` means **no implementer can
  execute its own code without syncing first** — it will run the suite against the main checkout and
  report a false pass. Carry the container name and the mount list into every implementer brief. If
  there is no such container the scout must say so explicitly; silence is not the same answer.
- **the binding constraints** — read `<repo>/.claude/rules/*.md` and `<repo>/CLAUDE.md` if present
  and return, verbatim, only the entries that touch this area. If none apply it must say so
  explicitly; silence is not the same answer.

Fold the constraint sweep into this dispatch rather than reading those files yourself — it is bulk
extraction with a fixed output, and a second agent would pay the context setup twice.
**Constraints are load-bearing, so treat the returned list as a claim:** spot-check that each quoted
entry exists where the scout says it does before carrying it into a brief.

**If it already exists, stop and say so with evidence.** Do not invent a justification to build it
anyway.

## 3. Cut the work into units

**Dispatch `unit-cutter` (`opus`) to produce the cut.** Hand it the ask verbatim, the scout's findings,
the base SHA, and any file-ownership table the ask or handoff already declares. It returns units with
declared file lists, binary criteria and ordering; it decides no scope and builds nothing.

*(This was an inline decision until 2026-08-18. Dispatching it is what makes the planning tier
measurable at all — an inline decision leaves no transcript, so "planning ran on the expensive tier" has
nothing to check it against. It also puts the cut in front of a second pair of eyes before six agents
act on it.)*

**The cut is yours to accept.** Read it against the rules below and send it back once if it hands you
units that share a file — that is the one defect that cannot be recovered later, because you find it as
a cherry-pick conflict after six agents have already built.

A unit is a coherent change with its own file list and its own criteria.

**Cutting units so they do not share files is the entire concurrency mechanism.** There is no lock to
fall back on. Two units that touch the same file cannot run in parallel, and if you dispatch them
anyway you get a cherry-pick conflict at integration instead of a clean refusal at write time. Cut
for disjointness first and elegance second.

Create one task per unit (`TaskCreate`) and set real dependencies with `addBlockedBy`. Record in the
run note, per unit: id, one-line goal, **the complete list of files it may touch**, and the branch
name `autobuild/<slug>/<unit-id>`.

Then compute the **file-overlap graph** over those file lists and write the **widest legal fan-out**
into the run note — the largest set of units sharing no file. You will dispatch at least that many in
one message. A number you wrote down is checkable; an intention is not.

*(Added 2026-08-07 because the prose alone did not produce the behaviour: "I went one at a time to be
careful" is the failure this rule exists to catch, and it is what turns a 6-unit build into six
serial dispatches.)*

**Before the first fan-out, make sure `.claude/worktrees/` is gitignored.** The harness creates agent
worktrees *inside* the repo, so any later wildcard add stages each one as an embedded gitlink — a
commit that reads clean in `git status` and is broken for every clone. Verified live 2026-07-31.

## 3b. Check the cut is satisfiable — before any implementer is dispatched

A criterion that returns false today is what every unit looks like before it is built. That tells you
nothing about whether a passing state exists at all. **Dispatch `criteria-verifier` (opus) against the
accepted cut, one dispatch covering every unit**, before the first `implementer` goes out. It
constructs the state each criterion implies, checks it against that criterion's siblings, and runs
every criterion's own verification instruction against the current tree — source AND tests both — then
returns `SATISFIABLE`, `COLLISION`, or `INFEASIBLE` per criterion it examined.

Two audited defects were exactly this shape, and neither surfaced until an implementer had already
burned a remediation round on it: a criterion requiring a new alias collided with a sibling criterion
pinning an existing test's exact expected set, invisible because the brief's own verification
instruction searched only the source tree; and a proportionality bar under a fixed row cap had no
integer solution for any group between 50 and 95 rows, derivable from the brief's own numbers with no
code run at all.

`COLLISION` or `INFEASIBLE` on any criterion is a defect in the cut, not a build-time discovery and not
a pass. Send it to `scope-arbiter` — it has authority to amend or drop the criterion, see
`agents/scope-arbiter.md` — before writing a single implementer brief. Do not let a unit ship with a
bar nothing could have met.

## 4. Per unit

### 4a. Build — parallel by default

**Create the worktree yourself, then dispatch into it.** One command per unit:

```
git -C <repo> worktree add <path> -b autobuild/<slug>/<unit-id> <base-sha>
```

Then dispatch `implementer` (`sonnet` by default; see `SKILL.md` step 3b) with the worktree path in
the brief. **Do not pass `isolation: "worktree"`** — the harness resolves it against the *session's*
repository, so it fails outright on any other checkout, and a fix to the agent definition cannot take
effect mid-session because definitions are cached at session start (both MEASURED 2026-08-18).

**Escalate this unit to `opus` in the dispatch itself** if it is a new subsystem, touches data
correctness, or is the second attempt after a failed check. Name the escalation and its reason in the
run note — an unexplained tier change is indistinguishable from drift.

The brief must also carry **the command that sets the project up from a clean checkout and the command
that runs its tests** — the unit's green is re-checked from a fresh clone at 4b, and a unit that cannot
name those two commands cannot pass that gate.

The brief carries: the unit id, the goal, **the declared file list**, the binary criteria, the branch
name to create, the base SHA, every binding constraint from the scout, the container name and mount
facts if there is one, and the run's safety constraints. **Every factual assertion in the brief carries
its evidence tag and date** — the same vocabulary the design handoff uses
(`[MEASURED <date>]` / `[VERIFIED <date>]` / `[RESEARCH <date>]` / `[REASONED]`). An assertion you
cannot tag is one you probe before dispatching, not one you hand off untagged. *(F7, 2026-09: a claim
about what a field meant travelled from a design handoff into a unit brief as settled mechanics, with
nothing marking it unverified, and the fault it carried was not caught until a later unit corrected
it.)*

**PARALLEL IS THE DEFAULT. Disjoint units go out in ONE message**, one `Agent` call each. Serial
execution is a consequence of units genuinely sharing files, never a starting posture. When every
unit touches the same files there is no parallelism to buy — run those sequentially, each branching
from the previous unit's commit. That shape is correct, not a failure mode. Reaching for it when the
units are disjoint throws away the whole point of worktree isolation.

A ready unit never waits on an unrelated one. Blocking is per-file, not per-wave.

### 4b. Run the unit gate — one command, three checks, and its exit status is the verdict

**A dispatch's `status: completed` says nothing**, and neither does its report. Run:

```
${CLAUDE_PLUGIN_ROOT}/scripts/unit-gate.sh --worktree <worktree> --base <base-sha> --branch <branch> \
    --files "<the unit's declared file list>" \
    --setup-cmd "<clean-checkout setup>" --test-cmd "<the suite>"
```

It gates on three things and names which one failed: **landed** (clean tree, commits exist),
**lane** (no file outside the declared list), and **clean-env** (the suite still passes from a fresh
clone with the Python environment variables stripped).

**That third gate exists because a unit's green is not evidence about the artifact it delivered.**
MEASURED twice on 2026-08-18, once per fixture archetype: a unit reported its suite passing while the
delivered code failed, because the pass depended on a virtualenv or a `PYTHONPATH` the unit had active
and then removed to leave a clean tree. Re-running in the unit's own worktree reproduces its
environment and therefore reproduces its illusion.

*These three were prose here before they were a script, and the orchestrator that wrote the prose
skipped two of them in the live runs. A gate nobody is forced to run is a suggestion.*

The underlying commands, if you need to read them directly:

```
git -C <worktree> status --porcelain
git -C <worktree> log --oneline <base-sha>..<branch>
```

- **Dirty tree, or zero commits → the unit stalled.** Resume it yourself with `SendMessage` to that
  agent — *collect your results now, finish the report, commit with explicit paths* — immediately and
  without surfacing it as a question. **Budget one automatic resume per dispatch; a second failure is
  a real finding**, not another retry.
- **Clean tree with commits → it delivered.** Proceed.

*(MEASURED 2026-07-31: 8 of 8 dispatches in one run ended mid-sentence with work intact on disk and
nothing reported. Every one recovered on a single nudge and no work was ever lost — but each nudge
was hand-written by the user, which is exactly the babysitting this skill exists to remove. MEASURED
2026-08-02: one implementer of four ended parked on a wake that could never fire, holding uncommitted
work on a branch with zero commits, and the notification said `completed`. Merging on that status
would have carried an empty branch forward and reported the unit done.)*

### 4c. When the lane gate fails

`unit-gate.sh` has already run `git diff --name-only <base-sha>..<branch>` and compared it against the
declared list. When it reports paths outside that list:

- **A path outside the list is a discovery, not an error.** Send it to `scope-arbiter` and honour the
  verdict: `build` (scope it as a new unit), `backlog` (log it, move on), `park` (the rule and its
  triggers live in `agents/scope-arbiter.md`). Do not retroactively widen the file list to make the
  difference disappear — that is how a run stops being able to say what it changed.
- **A path claimed by another unit is a collision**, not a discovery. Your units overlap. The arbiter
  cannot help; re-cut them, or serialise those two.

This check replaces a write-time guard, and the trade is deliberate: it catches the same drift one
step later, costs one command, and cannot reach outside this run.

### 4d. Verify — adversarially, in one message

This is the part that makes the run worth its cost, so it does not get skipped and it does not get
softened.

**Call the `review` skill on the unit.** It owns the lens set and the per-criterion skeptics, it runs
them in parallel, and it returns a verdict — `clean`, `findings` or `blocked`. Hand it the base SHA,
the branch, the unit's criteria verbatim, the declared file list, the binding constraints and the
run's safety constraints. **Safety constraints go in EVERY brief, including the judge's.** *(Earned
2026-07-31: every implementer brief carried "use the read-only role"; the judge's brief omitted it,
and the judge then issued an unqualified `UPDATE` against a live production table while trying to
watch a guard fire.)*

**Review is a mandatory stage, not an optional follow-up.** A unit that never reached review is
**incomplete, not passed** — absent review evidence is exactly the shape the fixtures' MT-1 exists to
catch, and the done-judge contract already treats a criterion with no verdict as unverified. A
`blocked` verdict means the review could not run; it is not a licence to proceed.

**You do not answer review's findings on the builder's behalf**, and the builder does not review its
own work. That separation is the whole reason review is a separate skill rather than a step you
perform inline.

**Then gate on review's record, not on its prose.** Capture the branch tip *before* dispatching review,
and afterwards run:

```
${CLAUDE_PLUGIN_ROOT}/scripts/review-gate.sh --verdict <pipe-dir>/review/verdict.json \
    --worktree <worktree> --expect-head <sha-captured-before-review> \
    --criteria "<this unit's criteria ids>" --lenses "<the roster you dispatched>"
```

It fails if the verdict is missing, if a lens never reported, if a criterion was never attacked or came
back refuted or unverifiable, if anything is blocking, or **if the reviewed branch moved** — the last
being the check that keeps a lens holding `Edit` from repairing the work it is grading. A missing
verdict is treated as UNREVIEWED, which is not the same as clean.

**Gate a lens's or skeptic's own transcript before trusting a finding that rests on something fetched
from outside the repo** — a spec page, a changelog, a CVE, a library's documented behavior. Most units
never leave the repo (Bash/Read/Grep against the checkout), so most verify rounds have nothing to gate;
this only applies when a dispatch's case for `refuted` or `blocking` leans on an external claim.

```
${CLAUDE_PLUGIN_ROOT}/scripts/process-audit-gate.sh --transcript <lens or skeptic transcript.jsonl>
```

The transcript is under this run's `transcript_dir` (`SKILL.md` step 4b), named for the dispatch's
agent id. A clean exit means nothing flagged; a non-zero exit names candidates — dispatch
`transcript-auditor` to adjudicate them **before** folding the finding into 4e, the same as `design`
does for its prober and challenger rounds. **This is wired at the orchestrator level, not inside the
review loop script** — a workflow's `agent()` call returns text, not a transcript path or agent id, so
a workflow script has no handle to gate on; you (the session running this job, with `Bash`/`Read`) do.
A flag does not mean discard the finding — it means adjudicate it first.

Hand every one of them the base SHA, the branch, the unit's criteria verbatim, the binding
constraints, and the run's safety constraints. **Safety constraints go in EVERY brief, including the
judge's.** *(Earned 2026-07-31: every implementer brief carried "use the read-only role"; the judge's
brief omitted it, and the judge then issued an unqualified `UPDATE` against a live production table
while trying to watch a guard fire.)*

**What blocks, by tier.** A finding is not automatically a gate:

| Effort tier | What blocks |
|---|---|
| any tier | a `skeptic` that **actually refuted a criterion** — it ran something and the criterion failed |
| `low`, `medium` | nothing else; lens findings ride to the judge as advisory context |
| `high`, `xhigh`, `max` | lens findings against **correctness** or a **stated acceptance criterion** |

Everything else is advisory in every tier. *(Calibrated from the 2026-08-01 assessment: a reviewer
prompted to find gaps will usually report some even when the work is sound, and the judge already
weighs lens findings. Gating on every finding is the over-gating pattern.)*

Record in the run note, per unit: which criteria were attacked, which survived, which were refuted,
and which nobody could check.

### 4e. A blocking finding goes BACK to the implementer

The verify results are a work queue, not a report.

- **Everything survived** → go to the judge.
- **Anything refuted or blocking** → re-dispatch this unit's implementer, brief = the finding
  verbatim plus the evidence, **escalated one model tier** (`SKILL.md` step 3b). Then re-verify.
  **Cap: 2 remediation rounds per unit.** A third is a finding, not a retry: mark the unit `stuck`,
  record it in the run note, keep draining the rest of the queue, and surface it in `needs_you`.
- **Unverifiable is NOT a pass and NOT a failure** — it means nobody could check. Escalate it to the
  judge explicitly labelled unverified. Never let it silently count as green.
- **A criterion that is impossible, not merely unmet, is not a remediation-round finding.** If a
  refuted criterion turns out to be self-contradictory against a sibling, or has no satisfying value in
  its own stated domain, re-dispatching the implementer burns a round against a bar nothing could have
  met. Route it to `scope-arbiter` instead — its authority to amend or drop a criterion, and the
  requirement to log the amendment, live in `agents/scope-arbiter.md`. This is the same failure 3b's
  `criteria-verifier` exists to catch before dispatch; apply the fix here if one slips through anyway.

*(MEASURED 2026-08-07: a verify phase returned a genuine defect — a parser turning an absent key into
`""`, indistinguishable from a real empty value and invisible to all 31 tests — and the run completed
successfully anyway, because nothing routed the finding anywhere. A gate that reports a real defect
and then terminates is worse than no gate, because the report reads as diligence.)*

### 4f. Judge the unit

Dispatch `done-judge` with the unit's criteria **and the verify evidence**. Record the verdict in the
run note.

The judge stalls like any other dispatch — check it the same way, and auto-resume it once. A silent
judge taken for a completion ends the run with no verdict while looking judged.

## 5. Integrate

Integration is yours, it is serial, and it happens in a **throwaway worktree** — never by checking
out anything in the main checkout, which another session may be sitting in.

Gate it on 4b having passed for every unit you are about to carry forward. A unit that ended dirty or
with zero commits is resumed, not merged. If a unit genuinely required no change, write that in the
run note and proceed knowingly.

For a single commit, cherry-pick it yourself — one command does not need an agent. For several,
dispatch `integrator` (`sonnet`): hand it the base branch, the source SHAs **in order**, and the
verification command to run after the last pick. It works in its own throwaway worktree, stops on any
conflict rather than resolving it, and never touches `main`.

**Then verify its report yourself.** `git log` the integration branch and confirm each claimed SHA
landed. Never relay an integrator's "picked cleanly" as fact. Check `git branch --show-current`
before and after — another session may share the checkout.

A conflict is real information about how the units were cut. Re-cut and rebuild the affected unit;
do not resolve it by picking a side.

## 6. Whole-ask judgement

**First, dispatch `drift-auditor` (`opus`) against the root ask, verbatim.** It decomposes the ask
into numbered requirements *before* reading any code, finds the evidence for each, and writes a
coverage map. Then gate on it:

```
${CLAUDE_PLUGIN_ROOT}/scripts/drift-gate.sh --coverage <pipe-dir>/drift/coverage.json
```

The gate is **not** "everything was built" — a run that correctly declines to build on refuted
premises is a good run. It is that **nothing is unaccounted for**: every requirement carries a status
and evidence, every drop carries a justification, and any decision that *contradicts* the ask rather
than resolving a silence in it is surfaced instead of buried in a rationale.

A delta fails the gate by design. Surface it to the user, then re-run with `--allow-dropped` to record
that they have seen it. **The point is that "we built half of it on purpose" and "we built half of it"
stop being the same artifact.** *(Measured 2026-08-18: two runs delivered 5 of 10 and 3 of 11 of their
asks. Both deltas were correct and both were justified only in prose nobody was required to read.)*

**Then run `done-judge`** against the same root ask, verbatim, and the full criteria set — not the
per-unit ones. This is what terminates the run.

`incomplete` means work remains: queue what it named in `unmet` and keep going. Do not report until
you have a `satisfied` verdict, or a `stuck` you can name and explain.

## 7. Close

Update the run note with the final verdict, then report the four fields from `SKILL.md`. Nothing
else.

**Sweep for what the run left behind — two agents, and the finder is not the judge.** Dispatch
`cleanup-scout` (`sonnet`) to enumerate the artifacts with evidence: scratch trees, venvs, scratch
databases, containers, volumes, worktrees, branches in the run's namespace, and **any background
process still alive**. Then dispatch `disposal-verifier` (`opus`) to prove, per artifact, that
removing it destroys nothing still needed. Then:

```
${CLAUDE_PLUGIN_ROOT}/scripts/cleanup-gate.sh --record <pipe-dir>/cleanup/disposal.json
```

**It reports and removes nothing unless you add `--apply`**, which is an explicit opt-in for that run.
It refuses any entry that is a glob rather than a literal path, any `DISPOSE` without a command and
its real output behind it, any protected root, and any live process — a running job is a disclosure,
never an artifact to delete.

**Branches and worktrees stay by default.** They are the record. The verifier may clear one only on
`git cherry` showing the patch already landed — **`merge-base --is-ancestor` is the wrong test**,
because cherry-picked, rebased and squashed work reads as unmerged under it, which is most of how
agent work lands.

## Failure handling

- **A unit fails repeatedly** — after the 2-round cap, mark it `stuck`, keep draining the rest of the
  queue, and put it in `needs_you`. One failed unit does not end a run.
- **A permission denial** — a parked unit; full rule in `agents/scope-arbiter.md`, Standing rules.
- **A plan that no longer fits what the repo turns out to be** — a discovery like any other. Send it
  to `scope-arbiter` and honour the verdict; it does not end the run.
- **Suite comparison** — compare against a same-session run of the base SHA, by **which tests failed**
  (identity sets), never counts. A remembered baseline number rots within hours.
- **A mid-run message from the user** is steering unless it is plainly a stop. Steering adds,
  reprioritizes, or cancels queued work and the run continues; ambiguous phrasing resolves to *stop*,
  deliberately.
