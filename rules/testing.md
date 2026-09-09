---
paths:
  - "**/tests/**"
  - "**/test_*.py"
  - "**/*_test.py"
  - "**/conftest.py"
  - "**/pytest.ini"
  - "**/tox.ini"
  - "**/*.test.ts"
  - "**/*.test.tsx"
  - "**/*.spec.ts"
---

# Testing footguns

Full incident narratives: a separate incident log. The always-on rules —
**verify the verifier**, **watch every guard fire in both directions** — live in the always-on
working agreement (`docs/working-rules.md` in this repo, `~/.claude/CLAUDE.md` once installed); this
file holds the harness-specific traps.

## A hand-built test runner manufactures FALSE FAILURES

**Trigger:** any bespoke way to run tests — a custom `docker run … pytest`, a script wrapping the
real harness, a worktree-pointed runner — for a repo whose real harness you have not read.

**Rule:** prove the instrument BOTH ways before trusting one failure. Positive control: it collects
a marker only your branch has (it runs YOUR code). Negative control: it reproduces the base
branch's **established pass set** (it is not inventing failures). **A failure the baseline also
shows is the runner, not your change.** Mount every tree the tests import from — not just `src` and
`tests` — pass every database URL the conftests read, and use `--continue-on-collection-errors` so
one broken module cannot mask the rest.

**Why:** the real container/CI replicates more than you will. A missing piece surfaces as
`ModuleNotFoundError`/`FileNotFoundError` at collection, and **one unimportable file aborts the
entire run before a single test executes.**

**Tells:** your "regressions" are all collection errors, or they vanish when you add a mount; a
subagent reports the runner's output as the real baseline.

**A missing mount can also be the REPO's bug, not yours — check which before reporting either.**
Absence of a path in the real container is a finding about the project; absence only in your rig is
a finding about your rig. *(2026-08-14: `.git` is mounted into no container, so ~45 tests shelling
out to `git show <ref>:src/…` can never pass in one; three more import helpers from an unmounted
`docs/`. Both were real project defects, confirmed by reproducing them in the project's own
container — not artifacts of my runner.)*

## Suite gates compare against a SAME-SESSION base-branch run, never a recorded baseline

**Rule:** each gate re-measures the base branch in the same session and environment as the branch
run, and compares **identity sets** (which tests failed/errored), not counts, with every delta
itemized. Reuse a previous gate's post-merge run as the next baseline only when the base branch and
environment are provably unchanged in between.

**Why:** recorded counts rot fast — a service coming up un-skips tests, live-data tests flip on data
drift, other merges add/retire tests. One recorded baseline was wrong within hours and moved through
three different figures in a single day for reasons unrelated to any branch under test. Gating on
stale numbers either blocks a clean merge or waves through a real regression.

## A test suite "hermetic" only because a service is unreachable goes live the day the service does

**Trigger:** tests exercising code whose config points at a real network service that currently fails
to resolve — especially right before or after deploying it.

**Rule:** connection errors masquerade as isolation. Add an explicit guard — an autouse fixture
pointing the service URL at an unresolvable sentinel like `http://name.invalid:9` and resetting any
lazily-built client singleton per test. Tests that want the service install an explicit fake.
**Treat "tests pass because the service is down" as a latent bug, not hermeticity.**

**Tell:** cutting over to a live GPU arbiter made its hostname resolvable from the test container;
the suite then silently submitted **real jobs** to the production arbiter, hung for the full
lease-wait budget, and the killed run leaked test fixtures into the live database.

## A green test-harness / CI run doesn't prove real-target-environment behavior

**Rule:** before declaring done, verify in the actual target environment (or one faithful to it).
"The pipeline says it passed" is necessary, not sufficient — especially for anything
environment-dependent: GUI/display, window manager, OS libraries, networking, file permissions.

**Tell:** an always-on-top window passed an `xprop` check under bare Xvfb (no window manager) and did
nothing under the real desktop; a container `--self-test` passed in a pipeline that supplied a
display and crashed standalone with no `$DISPLAY`; GUI tests "passed" only because the harness
skipped them on a missing `tkinter`. Each green run measured the harness, not reality.

## Phased TDD — write the RED harness first

For non-trivial features, Phase 0 is the **full test harness, RED** — deterministic, ideally
token-free — encoding the spec as failing tests *before* any implementation. Verify the reds fail for
the **right reason** (assertion failures, not harness/collection errors). Then implement to green,
phase by phase, smallest correct change, one commit per phase with the phase named. Each phase is
gated: its tests pass AND the pre-existing suite still passes.

**Tell:** "tested after" passes just as green as "tested first," so the miss is invisible. **Write the
red test first whenever the change has a stateable expected behaviour — including small patches**; the
full Phase-0 harness is for non-trivial features, a small patch needs one failing test that pins the
behaviour. *(Scoped 2026-07-31; archive.)*

## A test that passes ALONE and in every subset you try is ORDER-DEPENDENT, not correct

**Trigger:** an async DB/IO test you just wrote goes green in isolation and green in the targeted
group you assembled to check it — so you stop.

**Rule:** those two runs share a property the full suite does not: **your test ran early.** A
session-scoped engine/pool/client bound to whichever event loop touched it first will work for
whatever runs first and die later with `got Future attached to a different loop` (or an equivalent
cross-loop/stale-handle error). Build the resource **inside the test's own loop** — function-scoped,
pooling disabled, torn down at the end — or run the file **last** in a full-suite run before
believing it.

**The trap is that targeted verification cannot see it.** Alone: pass. With the sibling files you
suspected: pass. After the 33 files that alphabetically precede it: fail. *(2026-08-05; archive.)*

**Tell:** you reasoned about *why* it is safe instead of running it in the position it will actually
occupy. **Cheapest check:** run the whole directory once, in order, before committing a new async
DB test.

## Comparing a branch's suite to a base's — compare the COLLECTED count, not only pass/fail

**Trigger:** reporting a branch as regressed because its pytest tally looks worse than a baseline
figure taken from another branch (or from earlier in the session).

**Rule:** a base that moved ahead makes the branch look like it is failing when it is merely missing
the base's newer tests. Compare **collected** first; only then compare failures. Re-take the baseline
on the current base tip rather than quoting a remembered number.

**Tell:** "3 failed, 327 passed" against a 418 baseline reads as a catastrophe and was 87 uncollected
tests plus 3 real failures. *(Relocated 2026-08-02 out of the author's own always-on
`~/.claude/CLAUDE.md`.)*

## When auditing tests for obsolescence, audit the PASSING ones — the dangerous one is GREEN

**Trigger:** a retirement, deprecation or removal, and you go looking for which tests it invalidated.

**Rule:** the failing tests announce themselves. **A test whose subject was retired can just as easily
start passing UNCONDITIONALLY**, guarding nothing while reporting success — strictly worse than red,
because nothing will ever surface it. Sweep the tests that *touch* the retired thing, not the ones
that fail; for each ask what would make it fail now, and if the answer is "nothing", it is obsolete
whatever colour it is. Two shapes: a CONTROL pinned to the retired subject, and a GUARD whose subject
silently left the data so the comparison skipped it. *(2026-08-08; archive.)*

**Tell:** you are deprecating tests from a FAILURE LIST. Wrong input — start from what the retirement
touched. Sibling of *never watched fire*: there untested, here unreachable.

**Same family — a CACHE landing under a test.** Patching an evaluator proves nothing once the code
short-circuits to stored rows before it runs: both arms go byte-identical and the assertion passes by
tautology. **Revert the fix the test guards and confirm RED**; anything still green has stopped
measuring. *(Three siblings of one acceptance test had quietly stopped discriminating; only the one
with a self-check on its own control noticed.)*

## A suite that asserts on LIVE DATA cannot gate anything when pointed at an empty DB

**Trigger:** running a whole suite against a fresh scratch database and reading the tally.

**Rule:** tests asserting "there are model runs / predictions / rows" fail on an empty DB for reasons
unrelated to the change, and they dominate the count. **Never read the tally; read the DIFFERENTIAL.**
Same-session baseline on the base branch in the identical harness, compare failing *identity sets*,
split branch-only failures into "does not exist on the base" (new work) versus "does" (the only
regression candidates), and re-run those few in isolation on BOTH branches. *(Archive: 555/4826 vs
351/4083, both meaningless.)*

**When you are profiling rather than gating, say the counts are not a quality signal AND classify
them anyway** — the classification is what separates a project defect from your rig. *(2026-08-14: 74
failures sorted into ~45 needing a `.git` no container mounts, ~10 needing an absent GPU, and one real
`set & dict` TypeError. Reporting the bare number would have buried the only one that mattered.)*

**Tell:** you are about to report a failure count as if it described the branch.

## PARALLELISING A SUITE: pin the BLAS thread pools, or measure thread thrash instead

**Trigger:** about to add `pytest-xdist -n N` (or any process-parallel test runner) to a suite whose
tests import numpy, scipy, sklearn, XGBoost, LightGBM, or torch.

**Rule:** export `OMP_NUM_THREADS=1` (plus `OPENBLAS_`/`MKL_`/`NUMEXPR_NUM_THREADS`) for the
workers. Each worker sizes its own thread pool for **every** core, so N workers demand N×cores
threads and the machine thrashes. Also required: `--dist loadfile` (not `load`) when files carry
module-level state, and a **per-worker database** — each xdist worker runs its own session, so a
session fixture doing `DROP SCHEMA`/`create_all` has workers dropping the schema under each other.
Derive the DB name from `PYTEST_XDIST_WORKER`; it is a no-op serially.

**Tell — the giveaway is that parallel is SLOWER than serial, which reads as "parallelism doesn't
suit this codebase" and gets abandoned.** Confirm by summing per-test durations: if the *tests
themselves* inflated (not startup, not the DB), it is oversubscription. *(2026-08-14, measured:
serial 245 s → naive `-n 8` **509 s**, reproduced twice, with summed test time 241 s → 2,694 s;
adding the thread pins took the identical run to **69 s**. Same 1,967 tests in every arm.)*

**Expect a bounded set of NEW failures under `-n`** — tests doing their own DDL or seeding against a
shared resource. Fix those files; don't conclude the suite is parallel-hostile.

## A control that fails for a HARNESS reason is not a verdict

*(Relocated 2026-08-08 out of the author's own always-on `~/.claude/CLAUDE.md`, merged with the
bespoke-runner rule above — one mechanism, one home.)*

Identical non-zero exits across every arm mean the rig broke, not that the hypothesis died. No bind
mounts runs BAKED-IN code. **A PARTIAL mount set is the nastier shape** — mounting code but not its
ARTIFACTS yields a plausible DOMAIN failure ("these two models are unservable") instead of an obvious
one, and the more plausible the defect sounds, the likelier you are to report it. **A broken probe
fanned out to N agents is replicated N times — its false negatives agree, which looks like
consensus.** Run every probe once yourself first.

## A harness-timeout-killed `docker exec` leaves the in-container process ALIVE

**Trigger:** a long `docker exec <container> <cmd>` killed by the *agent-harness* timeout, then
re-run.

**Rule:** the harness kills the `docker exec` **client** on the host; the process **inside the
container keeps running**, orphaned, still holding its locks and transactions. Before re-running or
trusting a measurement, **sweep in-container orphans**
(`docker exec <c> sh -c 'ps -eo pid,args | grep [p]attern'` → `kill -9`) and confirm the shared
resource is quiet (`pg_stat_activity`, held locks, a lockfile). Give long `docker exec` commands a
**generous timeout** so a slow-but-clean run isn't itself killed into a new orphan.

**Tell:** a *shifting failure identity* across otherwise-identical re-runs is contention, not a code
regression. Five orphaned pytest processes mid-`DROP SCHEMA` deadlocked each new run at a *different*
test each time, while every test passed in isolation — it read exactly like a post-merge regression.
