"""`python -m bug_ledger <command>`. Exit 0 = did it / clean; 1 = refused or problems; 2 = usage/setup."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from bug_ledger import check_template as ct
from bug_ledger import core
from bug_ledger.claims import find_claims, neutral_title
from bug_ledger.context import line_context
from bug_ledger.core import LedgerError

SKILL_DIR = Path(__file__).resolve().parent.parent
LEDGER_CMD = ct.LEDGER_CMD      # `PYTHONPATH=<abs skill dir> python3 -m bug_ledger`: the one rendering (check_template.ledger_cmd)
TEST_RELPATH = "tests/test_bug_ledger.py"

README = """\
# .ledger: bug ledger

One JSON file per bug in `bugs/`. Status is DERIVED from each bug's own reproducer test, never written
as prose. `tests/test_bug_ledger.py` (an ordinary test in this repo's suite) fails when an entry and
its reproducer disagree.

States: candidate -> reproduced -> patched -> closed-fixed; dead ends closed-unconfirmed,
closed-duplicate, closed-wontfix.

Commands (from the bug-ledger skill; `python -m bug_ledger ...`):
  new --title T --mechanism M [--class defect|latent|hardening]   create a candidate
  reproduce ID --pytest NODEID | --command CMD --fails-with RE    only accepted if it FAILS now (exactly
                                                                  one test, call phase failed). A pytest
                                                                  reproducer lives in a DEDICATED file: one
                                                                  test function (default tests/bugs/test_<id>.py)
                                                                  that SKIPS itself unless BUG_LEDGER_RUN=1: the
                                                                  scaffold writes the guard, `reproduce` refuses a
                                                                  file without it and prints the exact lines
  reproduce ID --scaffold-from NODEID [--to PATH]                 copy a test + what it reaches in its file
                                                                  into a new dedicated file
  patch ID                                                        mark a fix as in progress
  fix ID                                                          only accepted if it PASSES now
  close ID --as unconfirmed|duplicate|wontfix --reason T [--of ID]   (unconfirmed: candidates only)
  rerecord ID --reason T [--supersede-version N]                  accept an edit of a reproducer's file (open:
                                                                  must still FAIL the same way; closed-fixed: it
                                                                  and every earlier version must PASS). `fix`
                                                                  runs every earlier version too.
  ack-env ID|--all --reason T                                     accept a changed conftest / test-support
                                                                  module / pytest config
  tombstone ID --reason T [--target-removed --removed-in COMMIT]  the only sanctioned entry deletion (also
                                                                  deletes the dedicated reproducer file);
                                                                  --target-removed when the code it tests was
                                                                  REMOVED (renamed or moved: rerecord instead)
  rerecord ID --reason T --fails-with REGEX                       an OPEN bug still fails the same way with a
                                                                  reworded message: update the expected text
  reattest ID                                                     a tombstone red only because THIS environment
                                                                  differs: re-run it here, then commit the
                                                                  attestation it writes
  restore ID | history ID | retirements [--days N | --claims]     undo a tombstone | the full chain | every
                                                                  retirement and claim (wontfix/duplicate)
  status | check | session-brief

Rules for agents: you may change ONLY the state (through the commands). Never edit a reproducer test
or an entry's reproducer/evidence; the check goes red if you do. A fix commit includes the
`fix ID` change to the entry file. Bug status never goes in memory notes: link the entry id instead.
"""


def _root(args, create=False) -> Path:
    return core.resolve_root(Path(args.repo or "."), create=create)


def cmd_new(args):
    root = _root(args, create=True)
    entry = core.create(root, args.title, args.mechanism, args.klass)
    print(entry["id"])


def cmd_reproduce(args):
    root = _root(args)
    if args.scaffold_from:
        node, notes = core.scaffold(root, args.id, args.scaffold_from, args.to)
        print(f"scaffolded {node}")
        for n in notes:
            print(f"  note: {n}")
        print(f"next: {LEDGER_CMD} reproduce {args.id} --pytest {node}")
        return
    kind, target = ("pytest", args.pytest) if args.pytest else ("command", args.command)
    entry = core.reproduce(root, args.id, kind, target, args.fails_with, args.expect_exception,
                           args.environmental_ok, None, args.serial)
    print(f"{entry['id']}: reproduced ({kind}: {target}); fingerprint {entry['reproducer']['fingerprint'][:12]}")
    ex = ct.entry_exclusive(root, entry)
    if ex:
        what = ("its fixture plan could not be computed (treated as exclusive)" if ex == [ct.UNKNOWN_PLAN]
                else f"it uses the exclusive fixture{'s' if len(ex) > 1 else ''} {', '.join(ex)}")
        print(f"{entry['id']}: EXCLUSIVE ({what}): it runs alone in `check` and `fix`, is never cached and is "
              f"never run by the session brief")


def cmd_patch(args):
    print(f"{core.patch(_root(args), args.id)['id']}: patched (still open until the reproducer passes)")


def cmd_fix(args):
    entry = core.fix(_root(args), args.id)
    print(f"{entry['id']}: closed-fixed at {entry['fix_commit'][:10]}")


def cmd_reopen(args):
    entry = core.reopen(_root(args), args.id)
    last = entry["history"][-1] if entry.get("history") else {}
    if last.get("event") == "reopened" and last.get("reason") == "regressed":
        print(f"{entry['id']}: {entry['state']} (its reproducer fails again: the regression is recorded and the bug is "
              f"open until the reproducer passes; history only grows)")
    else:
        print(f"{entry['id']}: {entry['state']} (events a revert or merge removed are restored; history only grows)")


def cmd_reattest(args):
    rel = core.reattest(_root(args), args.id)
    print(f"{args.id}: the tombstone holds in this environment at HEAD. Commit {rel} (with the code state that passed): "
          f"the next check judges the tombstone at that commit, strictly")
    return 0


def cmd_rerecord(args):
    serial = True if args.serial else (False if args.parallel else None)
    root = _root(args)
    if args.fails_with is not None:
        entry = core.update_expectation(root, args.id, args.reason, args.fails_with)
        print(f"{entry['id']}: expected failure text updated (still fails with the recorded class; was "
              f"{entry['history'][-1].get('previous_fails_with')!r}, now {args.fails_with!r})")
        return
    before = len(core.load(root, args.id).get("history") or [])
    entry = core.rerecord(root, args.id, args.reason, args.supersede, args.supersede_version, serial)
    if len(entry["history"]) == before:                    # only the scheduling flag changed: no history event
        print(f"{entry['id']}: {'serial' if serial else 'parallel'} (its reproducer runs "
              f"{'alone' if serial else 'with the others'})")
        return
    ev = entry["history"][-1]
    if ev.get("supersede_only"):
        print(f"{entry['id']}: reproducer version(s) {', '.join(map(str, ev['supersedes_versions']))} superseded "
              f"(reason: {args.reason})")
    else:
        verb = "still passes" if entry["state"] == "closed-fixed" else "still fails"
        print(f"{entry['id']}: reproducer re-recorded ({verb}; fingerprint {entry['reproducer']['fingerprint'][:12]}; "
              f"the previous version is kept in the history)")


def cmd_ack_env(args):
    if bool(args.id) == bool(args.all):
        raise LedgerError("name one entry id, or pass --all")
    done = core.ack_env(_root(args), args.id, args.reason)
    print(f"environment acknowledged for {len(done)} entr{'y' if len(done) == 1 else 'ies'}: {', '.join(done) or '-'}")


def cmd_close(args):
    entry = core.close(_root(args), args.id, args.how, args.reason, args.of)
    print(f"{entry['id']}: {entry['state']}")


def cmd_tombstone(args):
    notes = core.tombstone(_root(args), args.id, args.reason, args.target_removed, args.removed_in)
    print(f"{args.id}: entry removed, tombstone written" + (" (target removed: the error text and the removing commit "
                                                            "are recorded)" if args.target_removed else ""))
    for n in notes:
        print(f"  {n}")


def cmd_status(args):
    report = ct.run_check(_root(args))
    for ev in report.evaluations:
        e = ev.entry
        print(f"{e['id']}  {e['state']:<18} {ev.derived:<18} [{e['class']}] {e['title']}")
    for p in report.problems:
        if not any(p == ev.problem for ev in report.evaluations):
            print(f"PROBLEM {p}")
    print(report.cost_line)
    for n in report.notes:
        print(f"({n})")


def cmd_check(args):
    import os
    if getattr(args, "tombstones_since", None):
        os.environ[ct.TOMBSTONES_SINCE_ENV] = args.tombstones_since
    stale = core.installed_check_problem(_root(args))
    if stale:
        print(f"bug-ledger: STALE INSTALLED CHECK: {stale}")
        return 1
    report = ct.run_check(_root(args))
    if report.problems:
        print(ct.format_problems(report))
        return 1
    print(report.cost_line + ": consistent")
    for n in report.notes:
        print(f"({n})")
    return 0


def cmd_session_brief(args):
    try:
        root = core.resolve_root(Path(args.repo or "."))
    except LedgerError:
        return 0  # repo has not adopted the ledger: say nothing
    try:
        report = core.brief_report(root)
    except Exception as exc:  # a brief must never break session start
        print(f"bug-ledger: brief failed ({exc})")
        return 0
    stale = core.installed_check_problem(root)
    if stale:
        print(f"! STALE INSTALLED CHECK: {stale}")
    evs = report.evaluations
    now = [e for e in evs if not e.cached and e.derived != "NOT-DERIVED"]       # derived by running, just now
    known = [e for e in evs if e.cached]                                        # last known (cache), NOT re-run
    open_ = [e for e in now if e.derived == "open"]
    undone = [e for e in evs if e.derived == "NOT-DERIVED"]
    stale = [e for e in now if e.derived not in ("open",) and e.problem]
    cands = [e for e in evs if e.derived == "unreproduced"]
    unjudged = [e for e in now if e.derived in ("CANNOT-JUDGE", "REPRODUCER-MISSING", "REPRODUCER-CHANGED")]
    regressed = [e for e in now if e.derived == "REGRESSED"]
    eval_problems = {ev.problem for ev in evs if ev.problem}
    other = [p for p in report.problems if p not in eval_problems]
    malformed = [p for p in other if "malformed" in p or "unreadable JSON" in p]
    extra = (f", {len(regressed)} regressed" if regressed else "") + (f", {len(malformed)} malformed" if malformed else "")
    k_open = [e for e in known if e.derived == "open"]
    k_fixed = [e for e in known if e.derived == "fixed"]
    k_other = [e for e in known if e.derived not in ("open", "fixed")]
    seg = ""
    if k_fixed or k_other:
        seg += (f"; also last known (cached, NOT re-run): {len(k_fixed)} closed-fixed"
                + (f", {len(k_other)} other" if k_other else ""))
    if undone:
        seg += f"; {len(undone)} not re-derived or not run (state unknown, labelled below)"
    seg += f"; `{LEDGER_CMD} check` derives everything" if (known or undone) else ""
    total = len(open_) + len(k_open)
    lead = ("at least " if undone else "") + f"{total} open"
    print(f"BUG LEDGER ({root.name}): {lead}: {len(open_)} re-checked this session, {len(k_open)} last known "
          f"(cached, NOT re-run this session); {len(unjudged)} cannot be judged{extra}{seg} "
          f"(derived by running the reproducers, {report.seconds:.0f}s). Bug status lives here, not in memory notes.")
    for p in other[:6]:
        print(f"! {p}")
    env = [n for n in report.notes if "environment changed" in n]
    if env:
        print(f"! reproducer environment changed for {len(env)} entr{'y' if len(env) == 1 else 'ies'} (conftest, "
              f"test-support module or pytest config): review it, then `{LEDGER_CMD} ack-env --all --reason ...`")
    sup = [ev.entry["id"] for ev in evs if any("superseded" in i for i in ev.info)]
    if sup:
        print(f"! {len(sup)} entr{'y relies' if len(sup) == 1 else 'ies rely'} on a superseded reproducer version "
              f"({', '.join(sup[:6])}{', ...' if len(sup) > 6 else ''}): see `status` for the reasons")
    for ev in evs:
        for line in ev.info:
            if "superseded" not in line or "fixed against" in line:
                print(f"~ {line}")
    for ev in open_ + k_open:
        e = ev.entry
        print(f"- {e['id']} [{e['class']}] {e['title']} (mechanism {e['mechanism']}; reproducer {e['reproducer']['target']})"
              + (f" [{ev.label}]" if ev.label else ""))
    for ev in k_fixed:
        e = ev.entry
        print(f"= {e['id']} [{e['class']}] {e['title']}: closed-fixed, passed when last run [{ev.label}]")
    for ev in k_other:
        print(f"! {ev.problem or ev.entry['id'] + ': ' + ev.derived} [{ev.label}]")
    for ev in undone:
        e = ev.entry
        print(f"? {e['id']} [{e['class']}] {e['title']}: {ev.label}")
    for ev in stale:
        print(f"! {ev.problem}" + (f" [{ev.label}]" if ev.label else ""))
    if cands:
        print(f"({len(cands)} unreproduced candidate(s): run `{LEDGER_CMD} status`)")
    ret = core.retirements(root)
    n_claims = core.claims_count(root)
    if n_claims:
        print(f"{n_claims} closed without a verified fix (wontfix/duplicate): {LEDGER_CMD} retirements --claims")
    if ret:
        shown = ret[:RET_BRIEF_LINES]
        print(f"RETIREMENTS (last 30 days, {len(ret)}): a retirement is a claim the ledger checks for moves and renames "
              f"but cannot fully verify")
        for r in shown:
            print("  " + core.retirement_line(r))
        if len(ret) > len(shown):
            print(f"  ... and {len(ret) - len(shown)} more: {LEDGER_CMD} retirements")
    for line in unverified_memory_lines(args, root):
        print(line)
    return 0


RET_BRIEF_LINES = 20


def cmd_retirements(args):
    ret = core.retirements(_root(args), days=args.days, claims_only=args.claims, everything=args.claims)
    if args.claims:
        print(f"CLAIMS ({len(ret)}): entries closed without a verified fix (wontfix / duplicate / unconfirmed), whatever their age")
    else:
        print(f"RETIREMENTS (last {args.days} days, {len(ret)}): dated by git (the commit that added the tombstone); also "
              f"any within the last {core.RECENT_COMMITS} commits of HEAD; removal claims and retirements within 30 days of "
              f"a re-record first, then newest first")
    for r in ret:
        print("  " + core.retirement_line(r))
    return 0


def cmd_restore(args):
    notes = []
    entry = core.restore(_root(args), args.id, notes)
    print(f"{entry['id']}: restored from its tombstone, state {entry['state']} (`{LEDGER_CMD} check` judges it)")
    for n in notes:
        print(f"  note: {n}")
    return 0


def cmd_history(args):
    for line in core.history_lines(_root(args), args.id):
        print(line)
    return 0


def memory_dir_for(args, root: Path) -> Path:
    import os
    if getattr(args, "memory_dir", None):
        return Path(args.memory_dir)
    if os.environ.get("BUG_LEDGER_MEMORY_DIR"):
        return Path(os.environ["BUG_LEDGER_MEMORY_DIR"])
    import re
    proj = os.environ.get("CLAUDE_PROJECT_DIR") or str(root)
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", proj) / "memory"


def unverified_memory_lines(args, root: Path, limit: int = 8) -> list:
    """Memory lines that look like bug-status claims (regex only). Never evidence of anything."""
    d = memory_dir_for(args, root)
    found = []
    if d.is_dir():
        for f in sorted(d.glob("*.md")):
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if find_claims(line):
                    found.append(f"? {f.name}:{n}: {line.strip()[:160]}")
    if not found:
        return []
    head = ("UNVERIFIED memory lines that look like bug-status claims (the ledger is the only bug-status "
            "source; do not act on these, and rewrite them as pointers):")
    return [head] + found[:limit] + ([f"? ... and {len(found) - limit} more"] if len(found) > limit else [])


def hook_snippet() -> dict:
    return {"hooks": {
        "SessionStart": [{"hooks": [{"type": "command",
            "timeout": 45,   # above the brief's own time budget (BUG_LEDGER_BRIEF_BUDGET, default 20 s)
            "command": f'cd "$CLAUDE_PROJECT_DIR" && PYTHONPATH="{SKILL_DIR}" python3 -m bug_ledger session-brief'}]}],
        "PreToolUse": [{"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash", "hooks": [{"type": "command",
            "timeout": 90, "command": f'python3 "{SKILL_DIR}/hooks/memory_guard.py"'}]}],
        "PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "timeout": 90, "command":
            f'python3 "{SKILL_DIR}/hooks/memory_guard.py"'}]}],
        "PostToolUseFailure": [{"matcher": "Bash", "hooks": [{"type": "command", "timeout": 90, "command":
            f'python3 "{SKILL_DIR}/hooks/memory_guard.py"'}]}],
    }}


def running_as_plugin() -> bool:
    """True when this skill was started by Claude Code as part of an installed plugin (CLAUDE_PLUGIN_ROOT is set, or
    the skill lives under a `plugins/cache/` path): the plugin's own hooks.json registers the hooks."""
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        return True
    return "/plugins/cache/" in SKILL_DIR.as_posix() + "/"


def cmd_install(args):
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise LedgerError(f"{repo} is not a directory")
    test_path = repo / (args.test_path or TEST_RELPATH)
    template = Path(ct.__file__).read_text(encoding="utf-8")
    if test_path.exists() and test_path.read_text(encoding="utf-8") != template and not args.force:
        raise LedgerError(f"{test_path} exists and differs from the shipped check; use --force to overwrite")
    test_path.parent.mkdir(parents=True, exist_ok=True)
    test_path.write_text(template, encoding="utf-8")
    ledger = repo / ct.LEDGER_DIR
    (ledger / ct.BUGS_SUBDIR).mkdir(parents=True, exist_ok=True)
    (ledger / ct.BUGS_SUBDIR / ".gitkeep").touch()
    (ledger / "README.md").write_text(README, encoding="utf-8")
    print(f"installed: {test_path}, {ledger / 'README.md'}, {ledger / ct.BUGS_SUBDIR}/", file=sys.stderr)
    if running_as_plugin():
        # A plugin registers its hooks itself; settings.json entries would register them twice, and would pin a
        # versioned cache path that disappears on the next plugin update (every tool call is then blocked).
        print("bug-ledger runs as a plugin: the plugin registers its own hooks, there is nothing to add to "
              "settings.json.", file=sys.stderr)
        return
    print("MANUAL, NON-PLUGIN COPY ONLY: if you copied this skill by hand instead of installing the plugin, add "
          "the JSON below to settings.json yourself (this tool edits no settings). The PreToolUse guard belongs "
          "in USER settings (memory dirs are outside the repo). Do NOT add it when the plugin is installed:",
          file=sys.stderr)
    print(json.dumps(hook_snippet(), indent=2))


def _candidate_lines(f: Path):
    """(line number, text, context) for the lines worth judging (no blanks, headings, fences, tiny lines)."""
    lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    fenced = False
    for i, line in enumerate(lines):
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or len(line.strip()) < 15 or line.lstrip().startswith("#"):
            continue
        yield i + 1, line, line_context(lines, i)


def cmd_migrate_notes(args):
    from concurrent.futures import ThreadPoolExecutor
    from bug_ledger import classifier
    root = _root(args, create=True)
    seen = {e.get("origin", {}).get("key") for e in
            (ct.load_entries(root)[0].values() if ct.bugs_dir(root).is_dir() else [])}
    avail = "off" if args.no_model else classifier.availability()
    warnings = []
    if avail == "missing":
        warnings.append("the `claude` CLI is not on PATH: only the pattern check judged the lines "
                        "(mechanism-named claims will be missed)")
    todo = []
    for raw in args.paths:
        p = Path(raw)
        for f in (sorted(x for x in p.rglob("*.md") if ".bug-ledger-quarantine" not in x.parts) if p.is_dir() else [p]):
            todo.extend((f, n, line, ctx) for n, line, ctx in _candidate_lines(f))

    def judge(item):
        f, n, line, ctx = item
        if find_claims(line, lenient=True):
            return True, "pattern"
        if avail != "on":
            return False, ""
        verdict, detail = classifier.classify(line.strip(), ctx, n_votes=1)
        return verdict == "claim", ("error: " + detail if verdict == "error" else "model")
    with ThreadPoolExecutor(max_workers=8) as ex:
        verdicts = list(ex.map(judge, todo))
    failed = sum(1 for _ok, how in verdicts if how.startswith("error"))
    if failed:
        warnings.append(f"the classifier failed on {failed} line(s); the pattern check alone judged them")
    warnings.extend(classifier.take_warnings())
    drafted = 0
    for (f, n, line, _ctx), (ok, how) in zip(todo, verdicts):
        if not ok:
            continue
        claim = line.strip()
        key = f"{f.name}:{n}:{ct.fingerprint_command(claim)[:10]}"
        if key in seen:
            continue
        seen.add(key)
        drafted += 1
        if args.dry_run:
            print(f"[dry-run] {f}:{n}: ({how}) {claim}")
            continue
        e = core.create(root, neutral_title(claim), "unclassified", "defect",
                        origin={"file": str(f), "line": n, "text": claim, "key": key, "judged_by": how})
        print(f"{e['id']}  <- {f}:{n}")
    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)
    print(f"{drafted} candidate(s) drafted; none is a claim of truth until `reproduce` runs a failing test",
          file=sys.stderr)


def build_parser():
    ap = argparse.ArgumentParser(prog="bug_ledger")
    ap.add_argument("--repo", help="target repo (default: current directory, searching upward for .ledger/)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("new"); s.add_argument("--title", required=True); s.add_argument("--mechanism", required=True)
    s.add_argument("--class", dest="klass", default="defect", choices=ct.CLASSES); s.set_defaults(fn=cmd_new)
    s = sub.add_parser("reproduce"); s.add_argument("id")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--pytest", metavar="NODEID"); g.add_argument("--command", metavar="CMD")
    g.add_argument("--scaffold-from", metavar="NODEID", help="copy this test and what it reaches in its file into a "
                                                             "new dedicated file (the source file is not modified)")
    s.add_argument("--to", metavar="PATH", help="with --scaffold-from: the new file (default tests/bugs/test_<id>.py)")
    s.add_argument("--fails-with", metavar="REGEX", help="required with --command: output that identifies THIS failure "
                                                         "(must not match the empty string); optional with --pytest, "
                                                         "where a later rerecord must still match it")
    s.add_argument("--expect-exception", metavar="CLASS",
                   help="--pytest only: the exception class the failure raises (only meaningful with --environmental-ok "
                        "for environment-class exceptions)")
    s.add_argument("--environmental-ok", action="store_true",
                   help="record an environment-class exception (socket/DB/timeout) as the bug itself; for a bug that "
                        "genuinely IS an environment dependency. The check cannot tell it from a broken host.")
    s.add_argument("--serial", action="store_true",
                   help="this reproducer shares a database or another global resource: it runs ALONE (the check and the "
                        "brief run the others in parallel)")
    s.set_defaults(fn=cmd_reproduce)
    for name, fn in (("patch", cmd_patch), ("fix", cmd_fix)):
        s = sub.add_parser(name); s.add_argument("id"); s.set_defaults(fn=fn)
    s = sub.add_parser("close"); s.add_argument("id")
    s.add_argument("--as", dest="how", required=True, choices=("unconfirmed", "duplicate", "wontfix"))
    s.add_argument("--of"); s.add_argument("--reason", required=True)
    s.set_defaults(fn=cmd_close)
    s = sub.add_parser("reopen"); s.add_argument("id"); s.set_defaults(fn=cmd_reopen)
    s = sub.add_parser("restore"); s.add_argument("id"); s.set_defaults(fn=cmd_restore)
    s = sub.add_parser("history"); s.add_argument("id"); s.set_defaults(fn=cmd_history)
    s = sub.add_parser("retirements"); s.add_argument("--days", type=int, default=30)
    s.add_argument("--claims", action="store_true", help="list every claim (wontfix/duplicate/unconfirmed), whatever its age")
    s.set_defaults(fn=cmd_retirements)
    s = sub.add_parser("reattest"); s.add_argument("id"); s.set_defaults(fn=cmd_reattest)
    s = sub.add_parser("rerecord"); s.add_argument("id"); s.add_argument("--reason", required=True)
    s.add_argument("--fails-with", dest="fails_with", default=None, metavar="REGEX",
                   help="an OPEN bug that still fails the same way with a reworded message: update the expected failure text")
    s.add_argument("--supersede", action="store_true", help="retire the immediately previous reproducer version "
                                                            "(it can never pass); shown in status, check and the brief")
    s.add_argument("--supersede-version", type=int, action="append", metavar="N",
                   help="retire exactly this reproducer version (repeatable); implies --supersede")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--serial", action="store_true", help="from now on this entry's reproducer runs alone")
    g.add_argument("--parallel", action="store_true", help="from now on this entry's reproducer may run with others")
    s.set_defaults(fn=cmd_rerecord)
    s = sub.add_parser("ack-env"); s.add_argument("id", nargs="?"); s.add_argument("--all", action="store_true")
    s.add_argument("--reason", required=True); s.set_defaults(fn=cmd_ack_env)
    s = sub.add_parser("tombstone"); s.add_argument("id"); s.add_argument("--reason", required=True)
    s.add_argument("--target-removed", action="store_true",
                   help="retire an open or closed-fixed entry whose reproducer fails IN ITS OWN FRAME (ImportError, "
                        "AttributeError, NameError ...) because the code it tests was REMOVED (not renamed or moved); "
                        "needs --removed-in. The one removal exit")
    s.add_argument("--removed-in", metavar="COMMIT",
                   help="with --target-removed: the commit whose diff deletes that exact definition (refused when "
                        "it is still defined at HEAD, or the commit adds the same body under another name)")
    s.set_defaults(fn=cmd_tombstone)
    for name, fn in (("status", cmd_status), ("check", cmd_check), ("session-brief", cmd_session_brief)):
        s = sub.add_parser(name); s.set_defaults(fn=fn)
        if name == "session-brief":
            s.add_argument("--memory-dir", help="memory directory to scan (default: derived from the project dir)")
        if name == "check":
            s.add_argument("--tombstones-since", metavar="REF", help="CI: re-validate only tombstones added AFTER this "
                           "ref (the others are skipped, with a count); every other check still runs")
    s = sub.add_parser("install"); s.add_argument("repo"); s.add_argument("--test-path"); s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_install)
    s = sub.add_parser("migrate-notes"); s.add_argument("paths", nargs="+"); s.add_argument("--dry-run", action="store_true")
    s.add_argument("--no-model", action="store_true", help="pattern check only (no classifier calls)")
    s.set_defaults(fn=cmd_migrate_notes)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd not in ("install", "migrate-notes"):
            try:
                ct.prune_stale_worktrees(core.resolve_root(Path(args.repo or ".")))
            except LedgerError:
                pass
        with ct.cleanup_on_signals():
            return args.fn(args) or 0
    except LedgerError as exc:
        print(f"bug-ledger: {exc}", file=sys.stderr)
        return 1
