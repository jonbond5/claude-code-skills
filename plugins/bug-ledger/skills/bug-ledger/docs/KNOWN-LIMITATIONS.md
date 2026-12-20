# Known limitations

What bug-ledger does not do, or does only partly, as of 0.1.0. Every figure below was measured on a
test corpus during development. None of them is a guarantee about your project, your tests or your
machine.

## What the ledger is, and is not

It is a consistency tool. It holds against honest mistakes and against the shortcuts an agent under
pressure plausibly takes: relaxing a test, re-recording a reproducer, tombstoning a bug, hand-editing
a status or an event, writing "bug X is still open" into a memory note.

It is not a security boundary.

- **Deliberate forgery of a whole history is out of scope.** The ledger trusts git history and re-runs
  reproducers. A field written into a ledger file is treated as evidence to re-derive, never as a fact
  (`trust.md` lists every field and what re-derives it). Someone who rewrites git history, or who
  forges a complete, mutually consistent set of commits, defeats it. So does anyone who edits the
  ledger code itself.
- **A single-field edit made in the same commit that first adds a file** cannot be told apart from
  authoring it. The reproducer re-run, the seal and the adding-commit judgement still apply to it.
- **Fixes that fake a pass through test support code.** Changes to `conftest.py`, test-support modules
  and pytest configuration are hashed and produce a warning, not a red check. A fix that works by
  quietly changing a data helper, a fixture outside the reproducer's own file, or `sitecustomize` is
  caught only by reviewing the `.ledger/` diff and the commit.

## Retirement is a checked claim, not a proof

When code is removed, its bugs are retired with `tombstone ID --target-removed --removed-in COMMIT`.
The ledger checks the claim (the removed name is one the reproducer itself references, the commit
deletes it, nothing importable still defines it, a near-identical definition added elsewhere is
refused as a rename). It cannot fully verify it.

- **An inline or split refactor can retire a live bug.** If the logic moved into another function
  that was not a near-copy, or a removal was committed together with unrelated deletions of the same
  name, the ledger may accept a "removal" while the behaviour lives on. A removal whose recorded
  failure was itself an `AttributeError`, and which produces the same `AttributeError` after the
  removal, is refused because the two cannot be told apart.
- **The backstop is visibility, not prevention.** Every retirement is listed in the session brief
  and by `retirements`, removal claims first. A retirement is shown while its adding commit is
  within 30 days (committer date) or among the last 50 first-parent commits of HEAD. Every entry
  closed as `wontfix`, `duplicate` or `unconfirmed` is a claim too, always counted in the brief.
  `restore ID` brings a retired entry back in its prior state if someone notices.
- **The window can miss.** A fast-forward merge or `pull --ff-only` of a long-lived branch keeps the
  original committer date, so an old tombstone merged that way may fall outside the 30-day test (the
  50-commit test usually still lists it). `rebase --committer-date-is-author-date` and a clock set
  far behind do the same. In a shallow clone every tombstone is dated at the graft commit and is
  listed under that commit with its date marked unknown.
- **A retired bug is no longer watched.** A tombstone is judged once, at the commit that added it.
  If the bug returns later, nothing runs its reproducer. Removed code that comes back with its
  original bug turns the tombstone red; any other regression of a retired bug is outside the ledger.
- A `tombstone` for an entry that never had a `fixed` event is not re-run, because it claims no fix.

## Environment-caused reds need `reattest`

A tombstone is re-run in a temporary worktree at the commit that added it. If that re-run is red
only because your machine differs (a third-party package is missing, a dependency was upgraded), the
check says `cannot run here: X is not importable in this environment`.

- The exit is `reattest ID`. It re-runs the embedded reproducer at HEAD in the current environment,
  strictly, and writes `.ledger/attestations/<id>.json`. Commit that file.
- `reattest` trusts the environment it runs in. It grants no verdict of its own; it only moves the
  commit at which the strict re-run is judged. If the reproducer does not give the tombstone's
  verdict here, nothing is written and the red stays.
- There is no environment fingerprint any more. Any CI image that lacks a package your reproducers
  import will be red until someone attests, and the ledger does not try to guess whether the
  difference matters.
- `fix` and `tombstone` refuse when the passing run imports a file under the repository root that
  git does not track or ignores. A fix that lives in an ignored directory (for example `lib/`) is
  therefore refused rather than shipped.

## Reproducers

- **One failing test per dedicated file.** A pytest reproducer must sit alone in its own file. The
  fingerprint is the whole file, so editing it turns the check red; the sanctioned edit is
  `rerecord ID --reason`. `reproduce --scaffold-from` copies a test and what it reaches in its own
  file, by static reading only. Fixtures that live in a `conftest.py` are not copied.
- **A reproducer that cannot be judged is not a pass.** A setup error, a skip, a different failure
  class, zero or several selected tests: all are "cannot judge", and `reproduce` and `fix` refuse.
- **Bugs with no runnable reproducer** (they need a live database or a production service) stay
  `candidate` or are closed `unconfirmed`. The ledger does not pretend to know their status.
- **Renames and moves turn the check red.** Renaming or moving a reproducer's file changes what the
  ledger fingerprints, so the check goes red, and `rerecord` refuses it. Undo the move. After a
  committed `git mv`, restore the old path with `git checkout HEAD~1 -- <file>`.
- **A changed failure class gives "cannot judge" and prints no remedy.** If the reproducer now fails
  with a different exception class than the one recorded, it is not judged. The exit is to edit the
  reproducer so it fails the recorded way again, then `rerecord ID --reason T`.
- **Reproducers run with the `python3` that started the hook or the command.** In a project that uses
  a virtualenv, start Claude Code (or run the CLI) from the activated environment, or the reproducer
  runs without your dependencies.
- **Reworded failure messages.** If a dependency rewords the message a `--fails-with` pattern matches,
  an open bug goes red "cannot judge" until you run `rerecord ID --reason T --fails-with REGEX`.
- **Test environment drift.** Database state, data files, network access and environment variables
  are invisible to the fingerprint and to the session brief's cache.
- **Features are out of scope.** This ledger tracks bugs. A feature needs an acceptance test, not a
  reproducer that fails.

## Projects whose tests all share a destructive autouse fixture

Reproducers normally run in parallel (default `min(4, CPUs)` workers). If every test in your project
inherits an autouse fixture that drops and recreates shared state (a test database, a fixed port, a
shared directory), two reproducers running at once can corrupt each other.

- The ledger runs an entry alone when it is flagged `--serial`, or when its fixture plan includes a
  fixture named in `.ledger/config.json` under `exclusive_fixtures` (or in
  `BUG_LEDGER_EXCLUSIVE_FIXTURES`). Fixture plans are computed at run time, which costs one extra
  pytest collection when the cache is cold.
- In a project where **every** test inherits such a fixture, every reproducer runs serially, and the
  session brief **never runs them**: it labels each as `not run at session start: uses the exclusive
  fixture <name>`. It cannot re-derive their status without per-run isolation (a separate database or
  schema per run), which your project has to provide. Until then, `check` and `fix` are the only
  places those entries are derived, and the brief shows their last known state, labelled.
- An entry's recorded plan can be cleared by hand, and a conftest change that adds the exclusive
  fixture later is seen only after `rerecord` or an `ack-env`. This is the consistency-tool limit,
  not a security boundary.

## The session brief

- It is budgeted (default 20 seconds, `BUG_LEDGER_BRIEF_BUDGET`) and uses a local cache in
  `.git/bug-ledger/`. Every entry it did not derive just now is labelled with its age and commit.
  The cache cannot see data files, a database or environment variables.
- A result is cached only if the tree, the uncommitted diff and the size and modification time of
  every tracked and untracked file are unchanged after the run. Otherwise it is shown as derived
  while the checkout was changing.
- Lines in memory that look like status claims are listed as UNVERIFIED, found by pattern only.
- `check` is the authoritative answer. The brief is a convenience.

## The memory guard

The guard keeps bug status out of memory directories. It is a heuristic.

- **Measured accuracy.** On a held-out set of 80 status claims and 80 harmless lines, the classifier
  (three parallel votes, any vote blocks) caught 79 of 80 claims when writing a new note and 78 of 80
  when editing an existing one, and wrongly blocked 5 of 80 harmless lines in a new note and 4 of 80
  in an edit. Every false block was a lesson or rule that quotes status words (for example "never
  mark an issue resolved before its test passes"); the regex layer blocked none of them, the model
  did. These counts move between runs and between model versions: three repeated runs over the 12
  lessons of that kind blocked 2, 3 and 3 of them, and an earlier measurement of the same set blocked
  none. 80 is a small sample: 78 of 80 is consistent with a true catch rate of roughly 91% to 99%,
  and 5 of 80 with a false-block rate anywhere from about 3% to 14%. The measurement set is private,
  so these figures cannot be reproduced from this repository. They come from one small set of
  English-language notes and say nothing certain about yours: expect missed claims, and expect
  lessons that quote status words to be blocked a fair share of the time. Rephrase the lesson
  without the status words, or set `BUG_LEDGER_CLASSIFIER=off` to run the regex layer alone. The
  regex layer is an English vocabulary heuristic with no recall guarantee.
- **What is judged.** Only `Write` and `Edit` style tool calls (`Write`, `Edit`, `MultiEdit`,
  `NotebookEdit`) into a memory directory have their new text judged. `Bash` is not judged for
  content: any command that references a memory directory is allowed only if it is on a read-only
  allowlist (`cat`, `head`, `tail`, `less`, `grep`, `rg`, `ls`, `wc`, `diff`, `stat`, `file`,
  `git log/show/diff/status`, and `sed` with a read-only script), and refused otherwise. A Bash
  command that writes memory without naming it, through a variable or a `cd` set in an earlier call,
  or through a script file, is not seen by the pre-check.
- **After-the-fact backstop.** For Bash calls the hook snapshots this project's memory directories
  before the call and compares after it. A changed file that holds a status claim is copied to a
  quarantine folder and restored to its previous bytes, and the model is told. Limits: a command run
  in the background that writes after the hook has already compared is never judged; a file over the
  snapshot size cap is reported as not restored; any other lines a restored file gained, including
  another session's, are in the quarantine copy and nowhere else.
- **Opt-in scope.** The guard and the SessionStart brief act only in a project that has adopted the
  ledger: the git top-level of the hook's working directory (or of `CLAUDE_PROJECT_DIR`) contains a
  `.ledger/` directory. Everywhere else the guard allows everything silently, with no classifier call
  and no snapshot. `BUG_LEDGER_GUARD=all` restores the every-project behaviour. If `git` cannot be run
  or the directory cannot be resolved, the project counts as not adopted: the guard fails open toward
  silence rather than blocking every tool call.
- **Scope of the Bash backstop.** It snapshots this project's memory directory (found from the
  working directory, encoded the way Claude Code encodes it) and any memory path the command names. It
  never globs the user-level `~/.claude/projects/*/memory`, which holds every project's memory.
- **Classifier cost.** In an adopted project each judged memory write costs three `claude -p` calls
  (three parallel votes; any vote blocks). `BUG_LEDGER_CLASSIFIER=off` disables the classifier and
  leaves the pattern and structure rules.
- **In regex-only mode, adding a line to a list that already holds an old status claim is blocked**,
  because the structure rule reads the whole list as status items. Remove the old claim first.
- **Memory files cannot be deleted or renamed from inside Claude Code.** A Bash command that names a
  memory directory is allowed only if it is read-only, so `rm` and `mv` are refused.
- **macOS.** There is no `/proc`, so the guard cannot tell whether the process that owns a snapshot is
  still alive. A Bash call that runs for more than 10 minutes can lose its backstop snapshot if another
  Bash call starts in the meantime.
- **`CLAUDE_CONFIG_DIR` is not honoured.** The guard reads `~/.claude/projects` only.
- **The classifier needs `claude` on PATH.** It calls `claude -p` with a small model. Without it, or
  if it errors or times out, the guard falls back to the pattern and structure rules and prints a
  WARNING. It never allows silently. It is on by default when `claude` is on PATH;
  `BUG_LEDGER_CLASSIFIER=off` turns it off.
- **Failure modes by design.** If the guard cannot rebuild the resulting file for a memory write
  (unreadable, not UTF-8, an edit that does not match), it blocks. Malformed hook input fails open
  with a WARNING, because the hook cannot tell what the tool is.
- **Hooks need a restart.** Claude Code reads hook registrations at session start, so installing or
  removing the plugin takes effect in the next session.

## Performance (no promises)

All timings are from test corpora, on shared developer machines under uneven load.

- A reproducer in a small test repository costs about 0.4 seconds of overhead (a fresh bytecode cache
  prefix per run so a same-second edit cannot hit a stale `.pyc`) plus the test itself.
- In a large application project, one reproducer-sized test took roughly 3 to 6 seconds, and
  `reproduce` about 5 to 6 seconds. Serial entries add up: a few tens of them, run one at a time,
  added on the order of minutes to a test run (a check of 30 entries, 27 of them serial, took about
  130 seconds in one measurement).
- Validating tombstones costs about one temporary worktree and one pytest run each, about 7 seconds
  per tombstone in that project, once per fresh clone. A first check with six tombstones took
  roughly 42 to 65 seconds. Tombstones only accumulate. In CI, cache `.git/bug-ledger` and use
  `check --tombstones-since REF`.
- The check is a pytest file in your suite, so it adds those costs to your suite run.
- Do not treat any figure here as a service level for your project. Measure `check` on your own.

## Setup constraints

- Python 3.11 or later, the standard library, and pytest. The history checks need a git repository with at
  least one commit; without one they are reported as "not checked".
- The ledger lives in files in git. There is no database, no server and no third-party tracker.
- `install` writes `tests/test_bug_ledger.py` and `.ledger/README.md`. It edits no settings. Under the
  plugin the hooks are registered by the plugin itself, and `install` prints one line saying so and no
  JSON (adding the JSON to settings.json as well would register the hooks twice and pin a versioned
  cache path that disappears on the next plugin update). From a manual, non-plugin copy it prints the hook
  JSON under a heading that says it is for that case only.
- An installed `tests/test_bug_ledger.py` older than the CLI is refused; run `install REPO --force`.
