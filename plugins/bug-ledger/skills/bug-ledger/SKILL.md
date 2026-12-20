---
name: bug-ledger
description: Track bugs in a project whose code is written by agents, with status DERIVED from each bug's own reproducer test instead of prose in memory notes. Use when a bug is found, when starting work in a repo that has a .ledger/ directory, when a note claims a bug is open or fixed, or when installing the ledger into a repo. Not for features (a separate later ledger).
---

# bug-ledger

Bug status written as prose goes stale and agents chase bugs that were already fixed. Here the status
is derived: an entry in `reproduced` or `patched` is OPEN exactly while its reproducer FAILS. Nobody,
human or agent, can assert openness; the CLI runs the reproducer.

Self-contained (its own directory, release and version). Python 3.11 or later; standard library plus pytest only.
Run from the skill directory (or with `PYTHONPATH=<skill dir>`): `python -m bug_ledger ...`.

## When to use
- You find or are told about a bug: `new`, then `reproduce`. Do not write it into memory.
- You start a session in a repo with `.ledger/`: the SessionStart brief lists derived-open bugs. Trust it over any note.
- You fix a bug: run `fix ID` and commit the entry change WITH the code fix.
- A note says "bug X is still open/fixed": do not trust it; look the bug up in the ledger or run its test.

## Commands
| Command | Effect |
|---|---|
| `new --title T --mechanism M [--class defect\|latent\|hardening]` | create a candidate; prints the id |
| `reproduce ID --pytest NODEID [--fails-with RE]` or `--command CMD --fails-with REGEX` | runs it; REFUSES unless it FAILS now (exactly one test, call phase failed; a setup error or skip is no verdict); a pytest node must sit in a DEDICATED file: exactly ONE test function (the target), fixtures/helpers/imports allowed, default `tests/bugs/test_<id>.py` for a file you write yourself (`BUG_LEDGER_REPRO_DIR` changes the folder; `--scaffold-from` instead writes next to the source test unless `--to` or `BUG_LEDGER_REPRO_DIR` says otherwise); the file must SKIP ITSELF in a plain run (`pytestmark = [pytest.mark.skipif(os.environ.get("BUG_LEDGER_RUN") != "1", reason=...)]`, the refusal prints the exact lines, the scaffold writes them) so the default suite stays green while the bug is open; `--serial` makes this reproducer run alone (database-bound). Records evidence, reproducer, fingerprint, the file's source, failure signature, seal |
| `reproduce ID --scaffold-from NODEID [--to PATH]` | copies that test plus what it reaches in its own file (fixtures, helpers, constants, imports, autouse fixtures, setup/teardown, hooks) into a new dedicated file; reports its limits (conftest fixtures are not copied, static reading only); never modifies the source file; then run `reproduce ID --pytest <new node>` |
| `ack-env ID\|--all --reason T` | accept a changed conftest, test-support module or pytest configuration: records the current hashes as a visible `env_acked` event and clears the warning |
| `patch ID` | mark a fix in progress (still open until the reproducer passes) |
| `fix ID` | runs the reproducer; REFUSES unless it PASSES now; records fix_commit = HEAD, state closed-fixed |
| `close ID --as unconfirmed\|duplicate\|wontfix --reason T [--of ID]` | dead ends (`unconfirmed` only from candidate; a closed-fixed entry cannot be wontfixed: `reopen` it if it regressed, `tombstone --target-removed` if its code was removed) |
| `rerecord ID --reason T --fails-with REGEX` | an OPEN bug (pytest or command reproducer) that still fails the same way with a REWORDED message (a dependency upgrade): updates the expected failure text; judged as at `reproduce` (must fail now, matching the new text, with the recorded failure class); an `expectation_updated` event records the old text |
| `rerecord ID --reason T [--supersede] [--supersede-version N]...` | the sanctioned way to accept an edit of a reproducer's file. The REASON is mandatory and the previous version (file content, hash, commit) is kept in a `rerecorded` event. OPEN entry: accepted only while the edited test still FAILS the way it was recorded (same exception class, and `--fails-with` if the entry has one). CLOSED-FIXED entry: allowed (the entry stays closed-fixed) when the edited test AND every non-superseded earlier version PASS. `fix` re-runs EVERY earlier version (each in a temporary `git worktree` of HEAD plus your uncommitted changes, never in your working tree) and each must PASS, so a weakened test cannot launder a partial fix; `--supersede --reason` retires earlier versions that can no longer pass, and every surface (status, check, session brief) then says `fixed against a superseded reproducer (reason: ...)` |
| `tombstone ID --reason T [--target-removed --removed-in COMMIT]` (the ONE exit for removed code, from an open or a closed-fixed entry: the removal error must be raised in the reproducer's OWN frame, the commit must delete THAT definition, nothing importable under the reproducer's path may define it at the commit it ran at; deeper errors are refused as "cannot judge: the failure is inside code that still exists") | the only sanctioned deletion of an entry file (also works on an entry that exists only in git history after a revert); writes a tombstone bound to the entry's NEWEST COMMITTED content (sha256; uncommitted changes to the entry are refused first). The check never trusts the tombstone's own `last_derived`: it finds the bound content in git history, requires it to be the newest committed version, validates it and re-derives its state from its own events; a tombstone whose entry derives open is red. The check also RE-RUNS every tombstone's recorded reproducer source ONCE, in a temporary worktree at the commit that ADDED the tombstone (a new one: the working tree), so the verdict is the same in every clone and later commits cannot change it (local cache `.git/bug-ledger/`, never committed; shallow clones get a note with the depth; `check --tombstones-since REF` for CI): a fixed bug must PASS, so a hand-written tombstone of a REGRESSED bug is red too, whoever wrote it. Refused while the reproducer fails or cannot be judged. `--target-removed --removed-in COMMIT` retires a bug whose code was REMOVED (not renamed or moved: then update the reproducer and `rerecord`): the missing name must be one the reproducer itself references (a removed HELPER inside code that still exists is a bug, not a removal), the commit's diff must delete it, nothing importable may define it, and a non-trivial body ADDED in that commit under another name is refused as a rename; every refusal names the exit that always works: `close ID --as wontfix --reason "removed in <commit>"` (a closed-fixed entry: `--removed-in <commit>`), commit, `tombstone ID`; the bug's own recorded failure is never accepted as removed code. The command also deletes the dedicated reproducer file and stages the deletion (the source stays embedded in the tombstone). An entry that was never committed is simply deleted |
| `reopen ID` | after a `git revert` or bad merge removed events or the whole entry file (or a closed-fixed entry regressed): restores the WHOLE entry (every field) from the newest committed version that contains the current events (for a deleted entry: the newest committed version), appends `reopened`, leaves the entry open; refuses to launder a truncation, and refuses an entry that has a tombstone |
| `restore ID` | brings a tombstoned entry back in its PRIOR state (closed-fixed comes back closed-fixed; `check` then judges it) and restores its reproducer file |
| `history ID` | the full event chain of an entry or its tombstone (re-records, superseded versions, retirement) |
| `retirements [--days N] [--claims]` | EVERY retirement in the window (tombstones dated by the commit that added them; every entry closed wontfix / duplicate / unconfirmed is a CLAIM; each `restored` event is listed), removal claims and re-record-flagged first, then newest first; in the window when the adding commit is within `--days` OR among the last 50 first-parent commits of HEAD. `--claims` lists every claim whatever its age |
| `reattest ID` | the universal exit for a tombstone that is red only because THIS environment differs (a missing third-party package, a dependency upgrade): runs the embedded reproducer at HEAD here, strictly (fixed: must pass; removal: the recorded removal must hold) and writes `.ledger/attestations/<id>.json`. Commit it: the next check judges the tombstone at that commit. If the reproducer does not give the tombstone's verdict here, nothing is written and the red stays (`restore`) |
| `status` | one line per entry, derived (runs reproducers) |
| `check` | the consistency check from the CLI; exit 1 on any problem |
| `session-brief` | short derived list of open bugs (for the SessionStart hook) |
| `install REPO` | writes `tests/test_bug_ledger.py` + `.ledger/README.md`; edits no settings. Under the plugin (`CLAUDE_PLUGIN_ROOT` set, or the skill under `plugins/cache/`) it prints one line saying the plugin registers its own hooks and NO JSON; from a manual copy it prints the hook JSON under a heading that says it is for a manual, non-plugin copy only |
| `migrate-notes PATH...` | drafts CANDIDATE entries from notes that claim a bug status |

States: `candidate -> reproduced -> patched -> closed-fixed`; dead ends `closed-unconfirmed`, `closed-duplicate`, `closed-wontfix`. An entry that never gets a failing reproducer is closed, not left open.

## The agent rule
**You may change only the state, and only through the commands (a hand-edited state is red: it must equal what the history events derive). Never edit a reproducer test, an entry's
reproducer, or its evidence.** The check goes red on a changed test source (fingerprint), a deleted
test, or edited evidence (seal). To fix a bug, change the code, never the test.

## The consistency check
`tests/test_bug_ledger.py` is one self-contained file committed in the target repo (stdlib + pytest),
so it runs wherever that repo's tests run, containers included. It is red when: an open entry's
reproducer passes (stale open); a closed-fixed entry's reproducer fails (regression); a reproducer was
removed; a reproducer's source changed; evidence was edited; an entry is malformed; a reproducer cannot be judged (setup error, skip, different failure class); with git, committed history was rewritten or an entry vanished without a tombstone. Cost: about one
subprocess per reproducer (more for a re-recorded one: each non-superseded earlier version runs too); the test prints "N entries, R reproducers -> S subprocess runs (workers W), T s" with the runs that really happened. Reproducers run in PARALLEL (default `min(4, CPUs)` workers, `BUG_LEDGER_WORKERS`; an entry flagged `serial`, or whose fixture plan includes an EXCLUSIVE fixture from `.ledger/config.json` `exclusive_fixtures`, runs alone) with the
project's own addopts, `--rootdir` set to the ledger root, `BUG_LEDGER_RUN=1`, a fresh `PYTHONPYCACHEPREFIX`, and
`BUG_LEDGER_CHECK_ACTIVE=1` (recursion guard). `check` always re-derives everything. `session-brief` is budgeted (default 20 s, `BUG_LEDGER_BRIEF_BUDGET`) and uses a local cache in `.git/bug-ledger/`; EVERY entry it did not derive just now is LABELLED and printed (`cached <age> at <commit>: not re-run this session; the cache cannot see data files, the database or environment variables`, `not re-derived this session: last derived <state> ...`, `never derived`, `not run at session start: uses the exclusive fixture <name>`), and the headline separates `derived now` from `last known (cached, NOT re-run)`. An entry with an exclusive fixture is never run by the brief or cached.

## Memory policy
Memory holds rules, lessons and a pointer ("bug status lives in the ledger"). It NEVER holds bug
status. `hooks/memory_guard.py` (PreToolUse on Write/Edit/MultiEdit/NotebookEdit/Bash) refuses a memory-directory write
whose resulting text asserts bug status (regex, then an optional haiku classifier; see docs/design.md), refuses shell writes into memory, and points here. Edits are judged on the lines they ADD together with their heading path and lead-in: a bare item added under `## Open issues` / `## Still failing` / `## Fixed this week`, or to a list of status items, is blocked by a structural rule with no model call, and the classifier is shown that context. Bash: any command that references a memory directory in any form (relative to cwd, after `cd`, quoted, `//`, `/./`, globs, symlinks) is allowed only when read-only (cat head tail less grep rg ls wc diff stat file, git log/show/diff/status); anything else is refused; `sed` on a named file is allowed only with a read-only script (addresses `N`, `$`, `/re/`, `N~M`, `first,last` with `p`, `d`, `=`, `q`; `s/re/repl/` with flags g p i I only; `y///`; any number of them separated by `;` or `-e`; parsed delimiter-aware, so a `;` or `w` inside a regex is not a command), never `w`/`e`/`r`, `-i` or `-f`, and `git grep -O`/`--open-files-in-pager` and `rg --pre`/`--pre-glob` are refused everywhere (they run a program of the caller's choosing). Remaining limits: a variable or `cd` set in an EARLIER call, and a script file that writes memory, are not seen; the classifier is a heuristic. A missing or degraded classifier, or a malformed setting, prints a WARNING (never a silent allow). Removing a stale claim is allowed. Other docs link
an entry id instead of restating status.

## Adopting a repo
1. `python -m bug_ledger install REPO`; commit the two new paths in that repo.
2. Plugin install: nothing to add. The plugin registers its own hooks, and `install` says so and prints no JSON (adding hook JSON to settings.json as well would register them twice and pin a versioned cache path that disappears on the next plugin update, after which every tool call is blocked). Manual, non-plugin copy only: add the JSON `install` prints to settings yourself (SessionStart in project or user settings; the PreToolUse guard in user settings).
   The memory guard and the SessionStart brief act ONLY in a project that has adopted the ledger: the git top-level of the hook's cwd (or `CLAUDE_PROJECT_DIR`) holds a `.ledger/` directory. In any other project the guard allows everything silently (no classifier call, no snapshot). `BUG_LEDGER_GUARD=all` restores the every-project behaviour. If git cannot be run or the folder cannot be resolved, the project counts as NOT adopted (the hook never blocks on that).
3. `migrate-notes <memory dir>` drafts candidates; each needs a failing reproducer or gets closed.
See `docs/design.md`, `docs/out-of-scope.md` and `docs/KNOWN-LIMITATIONS.md`.

## Reproducer files, environments and the third-review rules
- **A reproducer lives in a DEDICATED file, and its fingerprint is the WHOLE file.** `reproduce` accepts a pytest node only when its file holds exactly ONE test function (the target; any `test*` function or method counts), because in a shared file about four of five later commits flip a fingerprint for nothing the reproducer can reach (measured on a large real project: 76.9% of target-commit pairs). The fingerprint is the normalised AST of the whole module (comments and whitespace do not exist in an AST): fixtures, autouse hooks, helpers, constants and imports are all part of the reproducer, so there is no reach analysis to defeat and nothing is excluded. Editing the dedicated file turns the check red with a named remedy: `rerecord ID --reason` (open: the test must still fail the same way; closed-fixed: it and every non-superseded earlier version must pass) or `git checkout -- <file>`. Edits to OTHER files never turn it red.
- `conftest.py` and `__init__.py` files on the path to the reproducer, the test-support modules it imports TRANSITIVELY through any in-repo module (anything under the test file's directory, or a path that names test support: `tests/`, `testsupport/`, `fixtures/`, `helpers/`, `mocks/`, `support/`, `plugins/`; never the code under test; a directory-name heuristic, never file names), and pytest's configuration (`pytest.ini`, `pytest.toml`, `.pytest.toml`, `[tool.pytest]` in any form in pyproject.toml, `[tool:pytest]` in setup.cfg, `[pytest]` in tox.ini) are hashed when recorded; a later change prints `WARNING: ... reproducer environment changed` in the check output, and the session brief shows ONE summary line (not one per entry). It is a warning, not red. `ack-env ID|--all --reason` records the current hashes as a visible event and clears it.
- `--fails-with` must contain at least 8 CONSECUTIVE literal characters that EVERY match is guaranteed to contain (computed from the parsed regex: `[abcdefgh]`, `(abcdefgh|.)`, `(?:zzzzzzzz)?\w`, `rror|xxxxxxxxx` are refused) and must match the recorded failure output. Environment-class exceptions are connection-level only (socket, timeout, `OperationalError`, `InterfaceError`, `DisconnectionError`, URLError, TimeoutExpired ...); `DBAPIError`, `IntegrityError`, `ProgrammingError` and `DataError` are real code bugs and a valid reproduction. Recording an environment class on purpose needs `reproduce --expect-exception CLASS --environmental-ok`.
- History: every committed version of an entry must be a SUBSEQUENCE of the current history (events may be added anywhere, never lost or altered); transitions must be legal. After a `git revert`/merge removed events the red message names `python -m bug_ledger reopen ID`.
- Hooks (registered by the plugin; a manual copy gets them from the JSON `install` prints): PreToolUse `Write|Edit|MultiEdit|NotebookEdit|Bash`, PostToolUse `Bash` AND PostToolUseFailure `Bash` (a command that exits non-zero fires only the latter), all `timeout: 90`; the classifier per-vote timeout defaults to 25 s (`BUG_LEDGER_CLASSIFIER_TIMEOUT`), votes run in parallel; the Post hook judges changed files in parallel under a 60 s budget (`BUG_LEDGER_POST_BUDGET`) and falls back to the pattern and structure checks, with a WARNING, for files not done by then.
- **Structure is context, not a verdict.** A line added under a status-looking heading blocks on structure alone ONLY in regex-only mode (classifier off, missing, or every vote errored), with a WARNING. When a classifier answers, its verdict decides and the heading is part of what it reads. The ledger's own pointer lines are always exempt.
- **Bash backstop.** For every Bash call the PreToolUse hook snapshots (content hash plus a copy under caps) THIS project's memory directories only (the project memory dir for the cwd and each parent, `.claude/projects/*/memory` under the cwd and its non-HOME parents (never the user-level `~/.claude/projects/*/memory`, which holds every project's memory; the encoded-cwd lookup covers this project's own), any memory path the command names, `BUG_LEDGER_MEMORY_DIRS`), symlinks resolved to their real path, the quarantine folder included. Snapshots are keyed by `tool_use_id` (else a unique per-call key claimed atomically by the matching Post; an unmatched Post warns). The Post hook (PostToolUse and PostToolUseFailure) compares by content hash and JUDGES each changed file in parallel: for a status claim the file is copied whole to `<memory>/.bug-ledger-quarantine/<relative path with / as __>.<ns timestamp>.<random>` (created O_EXCL, never overwritten) FIRST, then the WHOLE FILE is restored to its exact Pre-snapshot BYTES (a file the command created is deleted) and the hook exits 2 naming the quarantine copy; there is no line-level path, so any other lines the command added, including another session's, are in the quarantine copy and nowhere else; a change that is not a claim is left in place with a WARNING; a restored claim ALWAYS exits 2, so the model is told (Claude Code gives Pre, Post and PostToolUseFailure the same `tool_use_id`, which keys the snapshot: an orphan snapshot of a denied call, or of another session, never changes that). If another Bash call was in flight over the same memory the message adds that this call may not be the writer, and the peers are handed the finding so their Post reports it too; a snapshot is pruned at a Pre when it is older than 10 minutes AND its owning Claude Code process (pid and start time are recorded in the snapshot, with the session id) is gone, or older than 24 hours regardless, so a long build or an open permission prompt keeps its snapshot; ACCEPTED LIMIT: a `run_in_background` command that writes after its Post has fired is never judged; all snapshot directories are mode 0700; an abandoned classifier vote runs in its own process group, which is killed (and its temp folder removed) before the hook exits; a rename (same content removed and added) and removals are reported and left. A change inside the quarantine folder not made by the guard is reverted with a warning. A crash in Post is a WARNING plus `systemMessage`, never a silent exit 0. A file over the snapshot cap is reported as NOT restored. The quarantine folder is not memory: snapshots, `migrate-notes` and the brief skip its contents, a MEMORY.md link into it is blocked, and tool writes into it are refused.
- If the hook cannot rebuild the resulting file for a memory write (unreadable, non-UTF-8, old_string mismatch) it BLOCKS. Malformed hook JSON still fails open, with a WARNING.

## Limits to know (details in docs/KNOWN-LIMITATIONS.md)
- **Renames and moves.** Renaming or moving a reproducer's file turns the check red, and `rerecord` refuses it: undo the move. After a COMMITTED `git mv`, restore the file with `git checkout HEAD~1 -- <file>`.
- **A changed failure class** gives "cannot judge" and no remedy is printed. The exit: edit the reproducer so it fails the recorded way again, then `rerecord ID --reason T`.
- **Interpreter.** Reproducers run with the `python3` that started the hook or command. In a virtualenv project start Claude Code from the activated environment.
- **Classifier cost.** In an adopted project every judged memory write costs three `claude -p` calls. `BUG_LEDGER_CLASSIFIER=off` disables the classifier (regex and structure rules only).
- **Regex-only mode.** Adding a line to a list that already holds an old status claim is blocked; remove the old claim first.
- **Memory files cannot be deleted or renamed from inside Claude Code**: the guard refuses it.
- **macOS.** Without `/proc`, a Bash call that runs over 10 minutes can lose its backstop snapshot if another Bash call starts meanwhile.
- **`CLAUDE_CONFIG_DIR` is not honoured**; the guard looks in `~/.claude/projects` only.

## Threat model and retirement
The ledger holds against honest mistakes and the shortcuts an agent under pressure plausibly takes (relaxing a test, re-recording, tombstoning, hand-editing a status or event, memory notes). It does NOT resist deliberate multi-step forgery of a whole consistent history or rewritten git history: it is a consistency tool, not a security boundary.

**Removing a feature retires its bugs in the same change.** If the code under test is gone, `check` is red with `tombstone ID --reason T --target-removed` as the remedy; it is accepted only while the reproducer fails at collection/import (ImportError, ModuleNotFoundError, AttributeError, NameError). An AssertionError means the bug is still open.

**Default suite.** A reproducer file skips itself unless `BUG_LEDGER_RUN=1` (the ledger sets it for every run it makes: check, `fix`, the older-version runs, the brief), so `pytest` stays green while a bug is open, whatever the project's addopts (`--strict-markers`, list-form addopts, an existing `-m`). A reproducer that skips under the ledger is "cannot judge", never a pass. Editing the guard changes the fingerprint (red). There is no config snippet to apply. `BUG_LEDGER_REQUIRE_GUARD=0` is for repos whose reproducers no default run collects.

## Round 12 additions

- `history ID` shows an entry's full chain (events, re-records, superseded versions, tombstone); `restore ID` brings a
  retired entry back. `session-brief` has a RETIREMENTS section: every retired entry, flagged when it was retired within 30
  days of a re-record, and a retirement as "removed" is labelled a claim the ledger cannot fully verify.
- A move or near-rename of the removed code is refused by `tombstone --target-removed` and steered to `rerecord` (see round 13 below for the final retirement model).
- An installed `tests/test_bug_ledger.py` older than the CLI is refused (`STALE INSTALLED CHECK`): run `install REPO --force`.
- Removed code that comes back with its original bug turns its tombstone red ("removed code is back with its bug").

## Review 12 changes (round 13): the final retirement model
- **A retirement is a claim.** `session-brief` lists them under RETIREMENTS: at most 20 lines (removal claims and "retired within
  30 days of a re-record" first, then newest first), then "... and N more: python -m bug_ledger retirements"; the header
  count is always lines + N. The 30-day window comes from the COMMITTER DATE of the commit that ADDED the tombstone (never
  its `deleted_at` field; an uncommitted tombstone counts as now). An open bug closed `--as wontfix` is listed too. Every
  line shows the bug title and, for removals, the removed object, and the way back: `restore ID` reinstates the PRIOR state.
- **No hand-edited closed event hides a bug.** A `closed` event carrying `removed_in` / `removed` is red everywhere. Legacy
  (older-release) tombstone FILES are re-validated like current ones, never accepted as written.
- **`rerecord` is judged exactly as at `reproduce`**: an open entry must still fail the recorded way, a closed-fixed one must
  pass; a version that fails on a missing name is refused. The only removal exit is `tombstone --target-removed --removed-in`.
  Deeper-frame failures name only `reopen` (a regression), `rerecord --reason` (the test is wrong), or, for an OPEN bug the
  owner no longer wants, `close --as wontfix --reason`.
- **(SUPERSEDED by Review 13 S2: there is no external-module note any more.) A module is "outside the repo" only if no file or package of that name exists** in the working tree under the repo root
  (tracked or not), in the adding commit's tree, or anywhere in `git log --all`. An untracked file therefore makes the failure
  red ("the fix depends on an uncommitted file"), and `fix` / `tombstone` refuse when the passing run imports a file git does
  not track. (Review 13: a missing third-party package is now red as well: `cannot run here: X is not importable in this environment`, with `reattest` as the exit.)
- **(SUPERSEDED by Review 13 S2: the environment fingerprint, `env` and `env_modules` are deleted.) Environment rule.** The fingerprint covers the python version and the distributions the reproducer's run actually
  imported. When it differs from the recorded one, only a failure with the bug's ORIGINAL recorded signature is red; other
  failures are notes. When it matches (or none was recorded) any failure is red, except an import of a genuinely external module.

## Review 13 changes (round 14): the trust model
**The ledger trusts git history and re-runs; a field written into a ledger file is evidence to re-derive, never a fact.**
`docs/trust.md` lists EVERY field of an entry file, a tombstone and an attestation: who reads it, what re-derives it, and what a
one-field hand edit does. `tests/test_trust_fuzz.py` applies one-field edits (change, delete, 2020-01-01, empty list, swap a
commit) to every field of nine real ledger states and asserts that `check`, the pytest check and a fresh clone all go red, or
that status, brief and retirements are unchanged and the field is listed display-only.
- **Tombstones are write-once and re-derived from git.** The file must byte-equal the file as the commit that ADDED it recorded
  it; its embedded entry must equal the entry file committed before it; its date, its re-record flag (the committer date of the
  commit that first added the `rerecorded` event to the committed entry) and its kind come from git and the committed entry,
  never from `deleted_at`, an event's `at` or `last_state`. A tombstone with no committed entry says "never committed before
  retirement: its history is unverified".
- **Entry files: any committed field change needs its command.** Identity fields (id, title, mechanism, class) never change;
  `reproducer` and `evidence` change only with the event that writes them; `fix_commit`, `close_reason`, `duplicate_of` equal
  what their `fixed` / `closed` event recorded; the seal covers every state that has a reproducer.
- **Validation is strict; no environment fingerprint.** `env`, `env_modules` and the external-module note are deleted. A fixed
  tombstone's reproducer must pass at its adding commit, a removal tombstone must show its recorded removal, anything else is red.
  A missing third-party module says `cannot run here: X is not importable in this environment`; the exit is `reattest ID`.
  `fix` and `tombstone` refuse when the passing run imports a file under the repo root that git does not track (untracked OR
  git-ignored).
- **Claims are always visible.** Every entry closed other than closed-fixed (wontfix, duplicate, unconfirmed) is a claim: the brief
  always shows `N closed without a verified fix (wontfix/duplicate): python -m bug_ledger retirements --claims` and lists the
  claims in the window. A restore removes nothing; a `restored` event is itself listed. `close --as duplicate --of X`, when X is
  fixed, needs the duplicate's own reproducer to PASS (refused at the CLI, red in the check). A wontfix line reads `wontfix
  (behaviour kept on purpose): <reason>`.
- **Window.** A retirement is listed when its adding commit's committer date is within 30 days OR the commit is among the last 50
  first-parent commits of HEAD (fast-forward merges and date-preserving rebases). In a shallow clone a tombstone whose adding
  commit is the graft is listed and says its date is unknown.
- **Smaller.** A plain `tombstone` of an open entry whose test was edited to pass is refused (`fix` first). `restore` says when
  another file sits at the reproducer's path. `history` of a tombstoned entry shows the retirement.
