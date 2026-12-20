# bug-ledger

Bug status written as prose goes stale: a note says "bug X is still open" long after someone fixed it,
and the next agent chases it. bug-ledger removes the prose. Each bug is a small file in your repo with
a **reproducer test**, and the bug's status is *derived* by running that test. A bug is open exactly
while its reproducer fails. Nobody, human or agent, can assert that a bug is open or fixed; the CLI
runs the test and reports what happened.

It is built for projects where an agent writes most of the code. It needs Python 3.11 or later, `git` and
`pytest`, and nothing else: the ledger is files in your git repository.

**Not a security tool.** It catches honest mistakes and the shortcuts an agent under pressure takes
(relaxing a test, hand-editing a status, writing status into memory). It does not stop deliberate
forgery. Read [the known limitations](skills/bug-ledger/docs/KNOWN-LIMITATIONS.md) before relying on it.

## Install

```bash
/plugin marketplace add jonbond5/claude-code-skills
/plugin install bug-ledger
```

Start a new session afterwards: Claude Code reads hook registrations at session start.

Then add the ledger to a repository (once per repo), from your shell:

```bash
PYTHONPATH=<plugin dir>/skills/bug-ledger python3 -m bug_ledger install /path/to/repo
```

`<plugin dir>` is the folder the plugin was installed into, typically
`~/.claude/plugins/cache/<marketplace>/bug-ledger/<version>`.

This writes `tests/test_bug_ledger.py` (the consistency check, one self-contained file) and
`.ledger/` into the repo. It edits no settings, and it prints no hook JSON: the plugin registers its
own hooks, so there is nothing to add to `settings.json` (adding them as well would register them
twice and pin a versioned cache path that disappears on the next plugin update). The JSON is printed
only by a manual, non-plugin copy of the skill. Commit the two new paths. From then on, ask Claude in plain words: "log this
as a bug", "is B-... still open", "I fixed it, close it".

## How it works

1. **Find a bug.** `new` creates a candidate entry. `reproduce` records a reproducer and **refuses
   unless it fails right now**. A pytest reproducer lives in its own file with exactly one test.
2. **Fix the bug.** Change the code, never the test. `fix` re-runs the reproducer and **refuses
   unless it passes now**. Commit the entry change with the code fix.
3. **The check stays honest.** `tests/test_bug_ledger.py` goes red if an open bug's reproducer
   passes (stale), a fixed bug's reproducer fails again (regression), a reproducer was edited or
   deleted, an entry was hand-edited, or an entry's committed event history was rewritten.

## Commands

Run as `python3 -m bug_ledger <command>` with `PYTHONPATH` set to the plugin's `skills/bug-ledger`.

| Command | What it does |
|---|---|
| `new --title T --mechanism M` | Create a candidate; prints its id. |
| `reproduce ID --pytest NODEID` (or `--command CMD --fails-with REGEX`) | Record a reproducer. Refused unless it fails now. |
| `reproduce ID --scaffold-from NODEID` | Copy an existing test into its own dedicated reproducer file. |
| `patch ID` | Mark a fix in progress (still open until the reproducer passes). |
| `fix ID` | Run the reproducer; refused unless it passes. Records the fix commit. |
| `close ID --as unconfirmed\|duplicate\|wontfix --reason T` | Close a bug that will not be fixed. Shown as a claim in the brief. |
| `reopen ID` | Restore an entry after a revert or a regression. |
| `rerecord ID --reason T` | The sanctioned way to accept an edit of a reproducer, or reworded failure text. |
| `tombstone ID --reason T [--target-removed --removed-in COMMIT]` | Retire a bug whose code was removed, or whose entry is finished. |
| `restore ID` / `history ID` | Bring a retired entry back / show an entry's full event chain. |
| `retirements [--days N] [--claims]` | List recent retirements and every wontfix / duplicate / unconfirmed claim. |
| `reattest ID` | Re-judge a tombstone that is red only because this environment differs. |
| `ack-env ID\|--all --reason T` | Accept a changed conftest or pytest configuration. |
| `status` | One line per entry, derived now. |
| `check` | The consistency check from the command line. Exit 1 on any problem. |
| `session-brief` | The short derived list used by the SessionStart hook. |
| `install REPO` | Add the check and `.ledger/` to a repo. |
| `migrate-notes PATH...` | Draft candidate entries from notes that claim a bug status. |

The skill's full reference is in `skills/bug-ledger/SKILL.md`.

## The session brief

At the start of every session in a repository that has a `.ledger/` directory, the SessionStart hook
prints a brief: the bugs that are open *as derived by running their reproducers*, plus any
retirements and unverified closures in the last 30 days. It is time-budgeted (20 seconds by default),
so it re-runs only what changed and **labels every entry it did not just re-run** with its age and
commit. Entries that need an exclusive fixture are never run by the brief and say so. Trust the brief
over any note. `check` is the authoritative answer.

## The memory guard

A hook watches writes into Claude Code's memory directories. If a write asserts bug status ("the retry
crash is still open", "fixed in last week's refactor"), it is blocked and Claude is pointed at the
ledger instead. Memory may keep rules, lessons and a pointer such as "bug status lives in the
ledger"; it may never hold status.

- It judges `Write`, `Edit`, `MultiEdit` and `NotebookEdit` by the lines they add, using a pattern
  pass and then, if `claude` is on your PATH, a small model as a classifier. Removing a stale claim
  is always allowed.
- A shell command that touches a memory directory is allowed only if it is read-only. Anything that
  writes is refused, and if one slips through the changed file is quarantined and restored.
- Without the classifier, or if it errors, the guard falls back to patterns and prints a warning. It
  never allows silently.
- It is a heuristic, with measured error rates on a test set. See the known limitations.

Turn the classifier off with `BUG_LEDGER_CLASSIFIER=off`.

**Only in adopted projects.** The guard and the session brief act only in a project that has adopted
the ledger: the git top-level of the hook's working directory (or of `CLAUDE_PROJECT_DIR`) holds a
`.ledger/` directory. In any other project the guard allows everything silently, with no classifier
call and no snapshot. `BUG_LEDGER_GUARD=all` restores the every-project behaviour. If `git` cannot be
run, the project counts as not adopted: the guard never blocks on that.

**Cost.** In an adopted project each judged memory write costs three `claude -p` calls;
`BUG_LEDGER_CLASSIFIER=off` disables them.

## Limits to know

The full list is in the known limitations; the ones that surprise people:

- Renaming or moving a reproducer's file turns the check red, and `rerecord` refuses it. Undo the
  move; after a committed `git mv`, run `git checkout HEAD~1 -- <file>`.
- A changed failure class gives "cannot judge" and prints no remedy. Edit the reproducer so it fails
  the recorded way again, then `rerecord ID --reason T`.
- Reproducers run with the `python3` that started the hook or command. In a virtualenv project, start
  Claude Code from the activated environment.
- In regex-only mode, adding a line to a list that already holds an old status claim is blocked;
  remove the old claim first.
- Deleting or renaming memory files from inside Claude Code is refused.
- macOS has no `/proc`: a Bash call over 10 minutes can lose its backstop if another Bash call starts
  meanwhile.
- `CLAUDE_CONFIG_DIR` is not honoured; the guard reads `~/.claude/projects`.

## Uninstall

```bash
/plugin uninstall bug-ledger
```

That removes the hooks and the skill. Start a new session for the hooks to disappear. Your data is
untouched: `.ledger/` and `tests/test_bug_ledger.py` stay in each repo, and the check keeps working
as a plain pytest file. Delete those two paths if you want the ledger gone entirely.

## Known limitations

See [`skills/bug-ledger/docs/KNOWN-LIMITATIONS.md`](skills/bug-ledger/docs/KNOWN-LIMITATIONS.md). Short
version: retirement as "removed" is a checked claim, not a proof; deliberate whole-history forgery is
out of scope; the memory guard is a classifier with measured, not guaranteed, accuracy; and projects
whose every test inherits a destructive autouse fixture cannot have their reproducers re-derived by
the brief.
