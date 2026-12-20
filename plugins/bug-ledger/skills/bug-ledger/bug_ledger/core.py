"""Ledger store + state transitions. Reproducer execution and validation come from check_template."""
from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import re
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from bug_ledger import check_template as ct

LEDGER_CMD = ct.LEDGER_CMD      # the one rendering of the CLI invocation (check_template.ledger_cmd)


class LedgerError(Exception):
    """A refusal: the CLI prints it and exits 1."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_head(root: Path):
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(root), capture_output=True, text=True)
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def resolve_root(start: Path, create: bool = False) -> Path:
    root = ct.find_root(start)
    if root is not None:
        return root
    if create:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(start), capture_output=True, text=True)
        return Path(r.stdout.strip()) if r.returncode == 0 else Path(start).resolve()
    raise LedgerError(f"no {ct.LEDGER_DIR}/ directory at or above {Path(start).resolve()} "
                      f"(run `{LEDGER_CMD} install REPO` first)")


def new_id() -> str:
    return f"B-{dt.datetime.now(dt.timezone.utc):%Y%m%d}-{secrets.token_hex(3)}"


def path_of(root: Path, eid: str) -> Path:
    return ct.bugs_dir(root) / f"{eid}.json"


def save(root: Path, entry: dict, new: bool = False) -> None:
    d = ct.bugs_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    if new and path_of(root, entry["id"]).exists():
        raise LedgerError(f"refusing to overwrite existing entry {entry['id']}")
    tmp = path_of(root, entry["id"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(entry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path_of(root, entry["id"]))


def load(root: Path, eid: str) -> dict:
    p = path_of(root, eid)
    if not p.is_file():
        raise LedgerError(f"no entry {eid} ({p} does not exist)")
    entry = json.loads(p.read_text(encoding="utf-8"))
    errs = ct.validate_entry(entry, p.name)
    if errs:
        raise LedgerError(f"{eid} is malformed: " + "; ".join(errs))
    return entry


def log(entry: dict, event: str, new_state: str, **extra) -> None:
    entry["history"].append({"at": now(), "event": event, "from": entry["state"], "to": new_state, **extra})
    entry["state"] = new_state


def _require_intact_history(root: Path, entry: dict) -> None:
    """A command that appends an event must not run on a history that lost committed events (a git revert or a
    bad merge): the new event would sit on top of a broken record and the check would stay red."""
    versions, _n = ct.committed_versions(root)
    for commit, name, old in versions or []:
        if name == f"{entry['id']}.json" and isinstance(old.get("history"), list) \
                and not ct.is_subsequence(old["history"], entry["history"]):
            raise LedgerError(f"refused: {entry['id']}'s history lost events committed in {commit[:10]} (a git "
                              f"revert or merge removed them). Run `{LEDGER_CMD} reopen {entry['id']}` "
                              f"first: it restores them and leaves the entry open.")


def create(root: Path, title: str, mechanism: str, klass: str, origin=None) -> dict:
    if klass not in ct.CLASSES:
        raise LedgerError(f"class must be one of {ct.CLASSES}")
    if not title.strip() or not mechanism.strip():
        raise LedgerError("title and mechanism must be non-empty")
    eid = new_id()
    for _ in range(5):                      # an id that already exists is regenerated, never overwritten
        if not path_of(root, eid).exists():
            break
        eid = new_id()
    else:
        raise LedgerError("could not find an unused entry id")
    entry = {"id": eid, "title": title.strip(), "mechanism": mechanism.strip(), "class": klass,
             "state": "candidate", "reproducer": None, "evidence": None, "fix_commit": None, "history": []}
    if origin:
        entry["origin"] = origin
    entry["history"].append({"at": now(), "event": "created", "from": None, "to": "candidate"})
    save(root, entry, new=True)
    return entry


REPRO_DIR_ENV = "BUG_LEDGER_REPRO_DIR"


def repro_path(root: Path, eid: str) -> str:
    """Where a dedicated reproducer file goes by default: tests/bugs/test_<id with underscores>.py."""
    d = os.environ.get(REPRO_DIR_ENV, "tests/bugs").strip("/") or "tests/bugs"
    return f"{d}/test_{eid.replace('-', '_')}.py"


def run_versions(root: Path, rep: dict, versions: list) -> list:
    """[(version, Result)], each version run in a temporary worktree (check_template.run_versions)."""
    try:
        return ct.run_versions(root, rep, versions)
    except ct.WorktreeError as exc:
        raise LedgerError(f"refused: {exc}")


REQUIRE_GUARD_ENV = "BUG_LEDGER_REQUIRE_GUARD"


def _guard_required() -> bool:
    """The skipif guard is required unless a repo whose reproducers are collected by no default run turns it off
    (BUG_LEDGER_REQUIRE_GUARD=0)."""
    return os.environ.get(REQUIRE_GUARD_ENV, "1") != "0"


def _guard_refusal(eid: str, target: str, why: str = "") -> LedgerError:
    rel = target.split("::")[0]
    return LedgerError(
        f"refused: {rel} does not skip itself in the project's default pytest run, so `pytest` would go red while this "
        f"bug is open{why}. Add these lines to the reproducer file (after its imports), then run this command again; "
        f"the ledger sets BUG_LEDGER_RUN=1 for every run it makes, so the check, `fix` and the brief still run it:\n\n"
        f"{ct.GUARD_LINES}\n\n(`{LEDGER_CMD} reproduce {eid} --scaffold-from NODEID` writes them for you; "
        f"editing them later changes the reproducer's fingerprint)")


def reproduce(root: Path, eid: str, kind: str, target: str, fails_with=None, expect_exception=None,
              environmental_ok=False, notes=None, serial=False) -> dict:
    entry = load(root, eid)
    if entry["state"] != "candidate":
        raise LedgerError(f"{eid} is '{entry['state']}'; only a candidate can be reproduced "
                          f"(a recorded reproducer is never replaced)")
    if kind == "command" and not fails_with:
        raise LedgerError("refused: a command reproducer needs --fails-with REGEX (the output that "
                          "identifies THIS bug); any non-zero exit would also match an unreachable "
                          "database or a typo")
    if fails_with:                       # required for a command; optional for pytest (then a rerecord must match too)
        try:
            rx = re.compile(fails_with)
        except re.error as exc:
            raise LedgerError(f"refused: --fails-with is not a valid regex ({exc})")
        if rx.search("") or ct.literal_chars(fails_with) < ct.MIN_LITERALS:
            raise LedgerError(f"refused: --fails-with must contain at least {ct.MIN_LITERALS} literal "
                              f"(non-metacharacter) characters and must not match the empty string, or it would "
                              f"accept any non-zero exit; use text that only THIS failure prints")
    if (expect_exception or environmental_ok) and kind != "pytest":
        raise LedgerError("refused: --expect-exception applies only to --pytest reproducers")
    if environmental_ok and not expect_exception:
        raise LedgerError("refused: --environmental-ok needs --expect-exception CLASS (the environment-class "
                          "exception you are recording)")
    fp, why = ct.fingerprint_reproducer(root, kind, target)
    if fp is None:
        raise LedgerError(f"refused: reproducer does not exist ({why})")
    rep = {"kind": kind, "target": target, "fingerprint": fp}   # fingerprint: the COLLECTED test must be this one
    if fails_with:
        rep["fails_with"] = fails_with
    if expect_exception:
        rep["expected_exception"] = expect_exception
    if environmental_ok:
        rep["environmental_ok"] = True
    if kind == "pytest":
        rep["conftests"] = ct.conftest_hashes(root, target)
        src = (Path(root) / target.split("::")[0]).read_text(encoding="utf-8")
        rep.update(source=src, file_sha256=ct.file_sha(src), recorded_commit=git_head(root))
    res = ct.run_reproducer(root, rep)
    if kind == "pytest" and res.siblings:
        rel = target.split("::")[0]
        raise LedgerError(
            f"refused: a pytest reproducer lives in a DEDICATED file (exactly one test: the target; fixtures, helpers "
            f"and imports may sit beside it), because every edit to a shared file would turn this entry red. pytest "
            f"itself collects {len(res.siblings)} other node(s) from {rel} ({', '.join(res.siblings[:3])}"
            f"{', ...' if len(res.siblings) > 3 else ''}; an alias, a def under `if`, an imported test or a generated "
            f"class counts). Put the reproducer in its own file, by default {repro_path(root, eid)} "
            f"({REPRO_DIR_ENV}=<dir> changes the folder), or let the tool copy it: `{LEDGER_CMD} reproduce "
            f"{eid} --scaffold-from {target}` (it never edits {rel}).")
    if res.verdict == ct.PASS:
        raise LedgerError(f"refused: {target} PASSES now. A reproducer must fail while the bug exists. "
                          f"{eid} stays a candidate.")
    if res.verdict == ct.ERROR:
        raise LedgerError(f"refused: {target} produced no verdict: {res.why} (exit {res.rc}). A verdict is "
                          f"exactly one test whose call phase failed. Tail: {ct.excerpt(res.output, 6, 400)!r}")
    if kind == "pytest":
        rep["failure_signature"] = res.signature
        if res.failure and res.signature in ct.TARGET_GONE_EXC:
            rep["failure_object"] = ct.failure_object(res.failure)
        if _guard_required() and not ct.default_run_skips(root, rep):
            raise _guard_refusal(eid, target)
    if serial:
        entry["serial"] = True
    entry["reproducer"] = rep
    entry["evidence"] = {"command": " ".join(ct.pytest_argv(target)[2:]) if kind == "pytest" else target,
                         "output": ct.excerpt(res.output), "recorded_at": now(), "commit": git_head(root)}
    entry["seal"] = ct.compute_seal(entry)
    log(entry, "reproduced", "reproduced", commit=git_head(root))
    save(root, entry)
    return entry


def update_expectation(root: Path, eid: str, reason: str, new_fails_with: str) -> dict:
    """`rerecord --fails-with REGEX`: the OPEN bug still fails the same way (the same exception class, or a non-zero exit)
    but its message was reworded (a dependency upgrade), so the expected failure text is updated. Judged exactly as at
    `reproduce`: the reproducer must FAIL now, matching the new text, with the recorded failure class. Works for command
    reproducers too (nothing else can be re-recorded for them)."""
    entry = load(root, eid)
    _require_intact_history(root, entry)
    if not reason.strip():
        raise LedgerError("--reason is required: say why the expected failure text changed")
    if entry["state"] not in ct.OPEN_STATES:
        raise LedgerError(f"refused: --fails-with updates the expected failure of an OPEN bug; {eid} is '{entry['state']}'")
    rep = entry["reproducer"]
    try:
        rx = re.compile(new_fails_with)
        if not new_fails_with.strip() or rx.search("") or ct.literal_chars(new_fails_with) < ct.MIN_LITERALS:
            raise re.error("empty, matches everything, or too short")
    except re.error:
        raise LedgerError(f"refused: --fails-with must be a valid regex with at least {ct.MIN_LITERALS} literal characters "
                          f"that does not match the empty string")
    trial = dict(rep, fails_with=new_fails_with)
    res = ct.run_reproducer(root, trial)
    if res.verdict != ct.FAIL:
        raise LedgerError(f"refused: with the new text the reproducer {rep['target']} does not FAIL the recorded way "
                          f"({res.verdict}: {res.why or 'it passes'}); the bug is fixed (`fix {eid}`) or a different failure")
    if rep["kind"] == "pytest" and res.signature != rep.get("failure_signature"):
        raise LedgerError(f"refused: the failure class changed ({res.signature}, recorded {rep.get('failure_signature')}): "
                          f"this is not a reworded message")
    entry["reproducer"] = trial
    entry["seal"] = ct.compute_seal(entry)
    entry["history"].append({"at": now(), "event": "expectation_updated", "from": entry["state"], "to": entry["state"],
                             "reason": reason.strip(), "previous_fails_with": rep.get("fails_with"),
                             "fails_with": new_fails_with, "commit": git_head(root)})
    save(root, entry)
    return entry


def rerecord(root: Path, eid: str, reason: str, supersede: bool = False, supersede_versions=None, serial=None) -> dict:
    """The sanctioned way to accept an edit of a reproducer's file. `--reason` is mandatory. The previous version
    (its file content, hash and commit) is kept in a `rerecorded` history event, and `fix` must later make EVERY
    non-superseded version pass, so a weakened test cannot launder a partial fix.
      open entry:         the edited test must still FAIL the way it was recorded failing (same exception class,
                          and `fails_with` if the entry has one);
      closed-fixed entry: the edited test AND every non-superseded earlier version must PASS (the entry stays
                          closed-fixed; this is the non-destructive remedy for an edited dedicated file).
    `--supersede` retires ONLY the version(s) named with `--supersede-version N` (default: the immediately previous
    one); which versions are retired, and why, is shown by status, check and the session brief."""
    entry = load(root, eid)
    _require_intact_history(root, entry)
    if not reason.strip():
        raise LedgerError("--reason is required: say why the reproducer file changed")
    state = entry["state"]
    if state not in ct.RUN_STATES:
        raise LedgerError(f"{eid} is '{state}'; rerecord applies to reproduced, patched or closed-fixed entries")
    rep = entry["reproducer"]
    if rep["kind"] != "pytest":
        raise LedgerError("refused: a command reproducer's fingerprint IS its command; nothing to re-record")
    fp, why = ct.fingerprint_reproducer(root, rep["kind"], rep["target"])
    if fp is None:
        raise LedgerError(f"refused: reproducer removed, unreadable or shadowed ({why}); restore it from git")
    rel = rep["target"].split("::")[0]
    supersede = supersede or bool(supersede_versions)
    versions = ct.all_versions(entry)
    k = len(versions)                                   # the current version's number
    gone = ct.superseded_versions(entry)
    edit = fp != rep["fingerprint"]
    if serial is not None and not edit and not supersede:      # a scheduling hint, not evidence: no history event
        if serial:
            entry["serial"] = True
        else:
            entry.pop("serial", None)
        save(root, entry)
        return entry
    if serial is not None:
        if serial:
            entry["serial"] = True
        else:
            entry.pop("serial", None)
    older = ct.older_versions(entry)
    head = git_head(root)
    base = {"at": now(), "event": "rerecorded", "from": state, "to": state, "reason": reason.strip(), "commit": head,
            "new_fingerprint": fp}
    targets = []
    if supersede:
        want = list(supersede_versions or [k if edit else k - 1])
        top = k if edit else k - 1
        for n in want:
            if not isinstance(n, int) or n < 1 or n > top:
                raise LedgerError(f"refused: there is no reproducer version {n} to supersede (versions 1..{top} exist"
                                  f"{'' if edit else '; the current one cannot be superseded without an edit'})")
            if n in gone:
                raise LedgerError(f"refused: version {n} is already superseded")
        targets = sorted(set(want))
        if not targets:
            raise LedgerError(f"nothing to supersede: {eid} has no earlier reproducer version")
    if not edit:
        if not supersede:
            raise LedgerError(f"nothing to re-record: {eid}'s reproducer still matches its fingerprint (to retire an "
                              f"earlier version that can no longer pass, add --supersede-version N)")
        base.update(supersede_only=True, supersedes_versions=targets,
                    supersedes=[versions[n - 1]["file_sha256"] for n in targets if versions[n - 1].get("file_sha256")])
        entry["history"].append(base)
        save(root, entry)
        return entry
    src = (Path(root) / rel).read_text(encoding="utf-8")
    new_rep = dict(rep, fingerprint=fp, conftests=ct.conftest_hashes(root, rep["target"]), source=src,
                   file_sha256=ct.file_sha(src), recorded_commit=head)
    res = ct.run_reproducer(root, new_rep)
    gone_now, _t = ct.target_gone(res, rep) if res.verdict != ct.PASS else (False, "")
    if gone_now:                         # a re-record is judged exactly as at `reproduce`: never a removal verdict
        got = ct.removal_of(res) or {}
        raise LedgerError(f"refused: the edited reproducer fails on a missing {got.get('name')!r} ({res.signature}): a "
                          f"re-record is never accepted as a removal. If the code was removed on purpose, retire the "
                          f"bug with `{LEDGER_CMD} tombstone {eid} --reason ... --target-removed --removed-in "
                          f"<commit>` against the ORIGINAL reproducer; otherwise restore the file with "
                          f"`git checkout -- {rel}`")
    if res.verdict == ct.ERROR:
        raise LedgerError(f"refused: the edited reproducer produced no verdict ({res.why}); restore it with "
                          f"`git checkout -- {rel}`. Tail: {ct.excerpt(res.output, 4, 300)!r}")
    if res.siblings:
        raise LedgerError(f"refused: pytest now collects {len(res.siblings)} other test node(s) from {rel} "
                          f"({', '.join(res.siblings[:3])}): a reproducer file holds exactly one test; move the other "
                          f"test(s) out, or restore the file with `git checkout -- {rel}`")
    if _guard_required() and not ct.default_run_skips(root, new_rep):
        raise _guard_refusal(eid, rep["target"], " (the edited file lost its guard)")
    prev = {"fingerprint": rep["fingerprint"], "file": rel, "file_sha256": rep.get("file_sha256"),
            "source": rep.get("source"), "commit": rep.get("recorded_commit")}
    if state in ct.OPEN_STATES:
        if res.verdict == ct.PASS:
            raise LedgerError(f"refused: {rep['target']} PASSES with the edited file. A re-record only accepts an edit "
                              f"under which the reproducer still FAILS; if the edit is what made it pass, restore the "
                              f"original with `git checkout -- {rel}` and fix the code instead")
        if res.signature != rep.get("failure_signature"):
            raise LedgerError(f"refused: the edited reproducer fails with {res.signature}, not the recorded "
                              f"{rep.get('failure_signature')}; restore it with `git checkout -- {rel}`")
    else:
        if res.verdict != ct.PASS:
            raise LedgerError(f"refused: {eid} is closed-fixed and {rep['target']} FAILS with the edited file: that "
                              f"is a regression, not an edit. Restore it with `git checkout -- {rel}`")
        cands = ([dict(prev, n=k)] if isinstance(prev["source"], str) else []) + older
        todo, seen = [], set()
        for v in cands:
            if v["n"] not in targets and v["n"] not in gone and v.get("file_sha256") not in seen:
                seen.add(v.get("file_sha256"))
                todo.append(v)
        for v, r in run_versions(root, rep, todo) if todo else []:
            kind, text = ct.version_outcome(v, r, root)
            if kind != "ok":
                raise LedgerError(f"refused: {text}; a fixed bug stays fixed against every recorded version"
                                  + (f". If that version was a mistake that can never pass, retire exactly it with "
                                     f"`{LEDGER_CMD} rerecord {eid} --supersede-version {v['n']} --reason ...`"
                                     if kind == "fails" else ""))
    base.update(previous=prev)
    if supersede:
        base.update(supersedes_versions=targets,
                    supersedes=[versions[n - 1]["file_sha256"] for n in targets if versions[n - 1].get("file_sha256")])
    if state in ct.OPEN_STATES and res.failure and res.signature in ct.TARGET_GONE_EXC:
        new_rep["failure_object"] = ct.failure_object(res.failure)
    elif state in ct.OPEN_STATES:
        new_rep.pop("failure_object", None)
    entry["reproducer"] = new_rep
    entry["seal"] = ct.compute_seal(entry)
    entry["history"].append(base)
    save(root, entry)
    return entry


def ack_env(root: Path, eid, reason: str) -> list:
    """Record the CURRENT conftest / test-support / pytest-config hashes of one entry (or every entry, eid None) as
    a visible `env_acked` event, clearing the environment warning. -> the ids acknowledged."""
    if not reason.strip():
        raise LedgerError("--reason is required: say why the environment change is harmless")
    ids = [eid] if eid else sorted(p.stem for p in ct.bugs_dir(root).glob("*.json")) if ct.bugs_dir(root).is_dir() else []
    done = []
    for i in ids:
        entry = load(root, i)
        rep = entry.get("reproducer")
        if entry["state"] not in ct.RUN_STATES or not isinstance(rep, dict) or rep.get("kind") != "pytest" \
                or not isinstance(rep.get("conftests"), dict):
            if eid:
                raise LedgerError(f"{i} has no recorded test environment to acknowledge")
            continue
        now_c = ct.conftest_hashes(root, rep["target"])
        keys = sorted(k for k in set(now_c) | set(rep["conftests"]) if now_c.get(k) != rep["conftests"].get(k))
        if not keys:
            if eid:
                raise LedgerError(f"nothing to acknowledge: {i}'s test environment matches what was recorded")
            continue
        _require_intact_history(root, entry)
        rep["conftests"] = now_c
        entry["seal"] = ct.compute_seal(entry)
        entry["history"].append({"at": now(), "event": "env_acked", "from": entry["state"], "to": entry["state"],
                                 "reason": reason.strip(), "changed": keys[:20], "commit": git_head(root)})
        save(root, entry)
        done.append(i)
    return done


def _require_recorded(entry: dict, root: Path, verb: str) -> dict:
    if entry["state"] not in ct.OPEN_STATES:
        raise LedgerError(f"{entry['id']} is '{entry['state']}'; {verb} needs 'reproduced' or 'patched'")
    rep = entry["reproducer"]
    fp, why = ct.fingerprint_reproducer(root, rep["kind"], rep["target"])
    if fp is None:
        raise LedgerError(f"reproducer changed, removed or unreadable ({why})")
    if fp != rep["fingerprint"]:
        raise LedgerError("reproducer source no longer matches its recorded fingerprint; agents may not edit a "
                          "reproducer after it is recorded. If the edit was a legitimate refactor and the test "
                          f"still FAILS, run `{LEDGER_CMD} rerecord {entry['id']} --reason ...`; otherwise restore the "
                          "file from git")
    return rep


def patch(root: Path, eid: str) -> dict:
    entry = load(root, eid)
    _require_intact_history(root, entry)
    _require_recorded(entry, root, "patch")
    if entry["state"] == "patched":
        raise LedgerError(f"{eid} is already patched")
    log(entry, "patched", "patched", commit=git_head(root))
    save(root, entry)
    return entry


def _require_tracked_imports(root: Path, res, rep: dict, what: str) -> None:
    """A passing run that imported a file git does not track passes only HERE: in every clone the fix is missing."""
    rel = rep["target"].split("::")[0] if rep.get("kind") == "pytest" else ""
    missing = ct.untracked_imports(root, res, exclude=(rel,))
    if missing:
        raise LedgerError(f"refused: {what}: the passing run imports {', '.join(missing[:3])} which git does not track "
                          f"(untracked or git-ignored: in a fresh clone the fix would be missing). Commit {missing[0]} first "
                          f"(`git add -f` it), then run this again")


def fix(root: Path, eid: str) -> dict:
    entry = load(root, eid)
    _require_intact_history(root, entry)
    rep = _require_recorded(entry, root, "fix")
    head = git_head(root)
    if head is None:
        raise LedgerError("refused: no git HEAD to record as fix_commit (commit something first)")
    res = ct.run_reproducer(root, rep)
    if res.verdict != ct.PASS:
        detail = res.why if res.verdict == ct.ERROR else "it still fails"
        raise LedgerError(f"refused: reproducer {rep['target']} does not PASS now ({res.verdict}: {detail}, "
                          f"exit {res.rc}); the bug is not fixed. Tail: {ct.excerpt(res.output, 6, 400)!r}")
    _require_tracked_imports(root, res, rep, f"fix {eid}")
    older = ct.older_versions(entry)
    if older:
        for v, r in run_versions(root, rep, older):
            kind, text = ct.version_outcome(v, r, root)
            if kind == "ok":
                continue
            if kind == "fails":
                raise LedgerError(f"refused: reproducer {text}: the bug is not fixed against every recorded version. "
                                  f"Fix the code. Only if that version was a mistake that can never pass (a "
                                  f"placeholder, a wrong assertion), retire exactly it with `{LEDGER_CMD} "
                                  f"rerecord {eid} --supersede-version {v['n']} --reason ...`")
            raise LedgerError(f"refused: {text}")
    entry["fix_commit"] = head
    log(entry, "fixed", "closed-fixed", commit=head)
    save(root, entry)
    return entry


def close(root: Path, eid: str, how: str, reason: str, of=None) -> dict:
    entry = load(root, eid)
    _require_intact_history(root, entry)
    if entry["state"] == "closed-fixed" and how == "wontfix":
        raise LedgerError(f"{eid} is closed-fixed, and a fixed bug cannot be closed as wontfix. If it regressed, "
                          f"`reopen {eid}` (refused when the reproducer cannot run at all). {ct.removal_exit(eid)}")
    if entry["state"].startswith("closed-"):
        raise LedgerError(f"{eid} is already {entry['state']}")
    if not reason.strip():
        raise LedgerError("--reason is required")
    if how == "unconfirmed" and (entry["state"] != "candidate" or entry.get("reproducer")):
        raise LedgerError(f"{eid} is '{entry['state']}': it has a reproducer that failed, so it cannot be "
                          f"closed as unconfirmed. Use --as wontfix (with a reason) or --as duplicate.")
    target = f"closed-{how}"
    if how == "duplicate":
        if not of or of == eid:
            raise LedgerError("--of <other id> is required for duplicate")
        other = load(root, of)  # must exist and be well formed
        rep = entry.get("reproducer")
        if other["state"] == "closed-fixed" and isinstance(rep, dict):
            res = ct.run_reproducer(root, rep)
            if res.verdict != ct.PASS:
                raise LedgerError(f"refused: {of} is closed-fixed, but {eid}'s own reproducer {rep['target']} "
                                  f"{'FAILS' if res.verdict == ct.FAIL else 'cannot be judged'}: a duplicate of a fixed bug "
                                  f"whose reproducer still fails is a live bug, not a duplicate. Fix it (`fix {eid}`), or "
                                  f"leave it open")
        entry["duplicate_of"] = of
    entry["close_reason"] = reason.strip()
    log(entry, "closed", target, reason=reason.strip(), **({"duplicate_of": of} if how == "duplicate" else {}))
    save(root, entry)
    return entry




def _merge_history(merged: list, old: list) -> list:
    """Insert into `merged` (in place of order) every event of `old` it lacks; matching ignores `from`."""
    pos = 0
    for ev in old:
        k = ct._event_key(ev)
        j = next((i for i in range(pos, len(merged)) if ct._event_key(merged[i]) == k), None)
        if j is None:
            merged.insert(pos, ev)
            pos += 1
        else:
            pos = j + 1
    return merged


def reopen(root: Path, eid: str) -> dict:
    """Undo what a git revert or a bad merge did to an entry. The WHOLE entry (every field) comes back from the
    newest committed version whose events are a superset of the current ones; events other committed versions
    hold are merged in, in order. A closed entry is then reopened (a `reopened` event); a closed-fixed entry whose
    reproducer fails (code-only revert) is reopened the same way. Nothing is restored that git did not commit."""
    import copy
    gone = not path_of(root, eid).is_file()
    if gone:
        if (Path(root) / ct.LEDGER_DIR / ct.TOMBSTONES_SUBDIR / f"{eid}.json").is_file():
            raise LedgerError(f"refused: {eid} was deleted on purpose (a tombstone exists); remove "
                              f"{ct.LEDGER_DIR}/{ct.TOMBSTONES_SUBDIR}/{eid}.json by hand if that was a mistake")
        entry = {"id": eid, "state": None, "history": []}     # restored below from the newest committed version
    else:
        entry = load(root, eid)
    versions, _notes = ct.committed_versions(root)
    mine = [(c, e) for c, n, e in (versions or []) if n == f"{eid}.json" and isinstance(e, dict)
            and isinstance(e.get("history"), list)]                       # newest first
    base = next(((c, e) for c, e in mine if ct.is_subsequence(entry["history"], e["history"])
                 and len(e["history"]) > len(entry["history"])), None)
    restored_from = None
    if base is not None:
        restored_from, new = base[0], copy.deepcopy(base[1])
        merged = list(new["history"])
        for _c, e in reversed(mine):                                      # oldest first: keep every committed event
            _merge_history(merged, e["history"])
        new["history"] = merged
        problems = ct.validate_entry(new, f"{eid}.json")
        if problems:
            raise LedgerError("refused: the newest committed version that contains this entry's events is itself "
                              "malformed (" + "; ".join(problems) + "); resolve the file by hand from `git log -p`")
        entry = new
    elif gone:
        raise LedgerError(f"no entry {eid}: it is not in the working tree and git history holds no committed version "
                          f"of it (or git cannot be read here)")
    elif entry["state"] != "closed-fixed":
        lost = [c for c, e in mine if not ct.is_subsequence(e["history"], entry["history"])]
        if lost:
            raise LedgerError(f"refused: {eid}'s history was altered, not truncated (committed events in "
                              f"{lost[0][:10]} are missing or changed and no committed version contains the current "
                              f"events); resolve the entry file by hand from `git log -p`")
        raise LedgerError(f"nothing to reopen: {eid} is '{entry['state']}' and its history lost no events")
    reverted = base is not None
    res = None
    if entry["state"].startswith("closed-"):
        rep = entry.get("reproducer")
        if rep:
            fp, why = ct.fingerprint_reproducer(root, rep["kind"], rep["target"])
            if fp is None and rep["kind"] == "pytest" and restored_from:
                _restore_reproducer_file(root, rep, restored_from)
                fp, why = ct.fingerprint_reproducer(root, rep["kind"], rep["target"])
            if fp != rep["fingerprint"]:
                raise LedgerError("refused: the reproducer no longer matches its recorded fingerprint "
                                  f"({why or 'edited'}); restore it first")
            res = ct.run_reproducer(root, rep)
            if res.verdict == ct.ERROR:
                raise LedgerError(f"refused: reproducer produced no verdict ({res.why})")
            if entry["state"] == "closed-fixed" and res.verdict == ct.PASS:
                if base is None:
                    raise LedgerError(f"nothing to reopen: {eid} is closed-fixed and its reproducer passes")
            else:
                _append_reopened(root, entry, "reverted" if reverted else "regressed", "reproduced")
        elif entry["state"] != "closed-fixed":
            _append_reopened(root, entry, "reverted" if reverted else "regressed", "candidate")
        else:
            raise LedgerError("refused: closed-fixed entry without a reproducer")
    elif entry["state"] in ct.RUN_STATES and entry.get("reproducer") and restored_from:
        rep = entry["reproducer"]
        if rep["kind"] == "pytest" and ct.fingerprint_reproducer(root, rep["kind"], rep["target"])[0] is None:
            _restore_reproducer_file(root, rep, restored_from)
    problems = ct.history_state_problems(entry)
    if problems:
        raise LedgerError("refused: the restored history is not a legal chain (" + "; ".join(problems) +
                          "); resolve the entry file by hand from `git log -p`")
    save(root, entry)
    return entry


def _append_reopened(root: Path, entry: dict, reason: str, to: str) -> None:
    entry["history"].append({"at": now(), "event": "reopened", "from": entry["state"], "to": to,
                             "reason": reason, "commit": git_head(root)})
    entry["state"] = to
    entry["fix_commit"] = None
    for k in ("close_reason", "duplicate_of"):     # the close is undone; the history keeps the record of it
        entry.pop(k, None)


def _restore_reproducer_file(root: Path, rep: dict, commit: str) -> None:
    """A revert that removed the reproduce commit also removed the test file: bring back the committed copy,
    but never over an existing file."""
    rel = rep["target"].split("::")[0]
    dest = Path(root) / rel
    if dest.exists():
        return
    text = ct._git(root, "show", f"{commit}:./{rel}")
    if text is None:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    fp, _w = ct.fingerprint_reproducer(root, rep["kind"], rep["target"])
    if fp != rep["fingerprint"]:
        dest.unlink()


def _retire_reproducer_file(root: Path, rep: dict) -> list:
    """Delete the dedicated reproducer FILE of a tombstoned entry and stage the deletion (its source stays embedded in
    the tombstone). A leftover file would break the default suite once the code it imports is gone. Only a file that is
    byte-identical to the recorded one and holds exactly one test is deleted; anything else is left alone and said."""
    if rep.get("kind") != "pytest":
        return []
    rel = rep["target"].split("::")[0]
    f = Path(root) / rel
    if not f.is_file():
        return []
    try:
        text = f.read_text(encoding="utf-8")
        tests = ct.list_test_defs(ast.parse(text))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return [f"left {rel} in place (it could not be read)"]
    if ct.file_sha(text) != rep.get("file_sha256") or len(tests) != 1:
        return [f"left {rel} in place (it differs from the recorded reproducer, or holds more than one test); delete "
                f"it yourself if it is no longer needed"]
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "--", rel], cwd=str(root), capture_output=True).returncode == 0
    if tracked and subprocess.run(["git", "rm", "-q", "-f", "--", rel], cwd=str(root), capture_output=True).returncode == 0:
        return [f"deleted the dedicated reproducer file {rel} and staged the deletion (its source is embedded in the tombstone)"]
    f.unlink()
    return [f"deleted the dedicated reproducer file {rel} (its source is embedded in the tombstone)"]


def tombstone(root: Path, eid: str, reason: str, target_removed: bool = False, removed_in=None) -> list:
    """The only sanctioned way to delete an entry: leaves .ledger/tombstones/<id>.json behind, bound (sha256) to
    the entry's NEWEST COMMITTED content, which the check later re-derives the state from, and RE-RUNS from the
    recorded source once per clone. Works on an entry that exists only in git history (a revert removed it), with the
    same refusal for an open or regressed one. Also deletes the dedicated reproducer file and stages the deletion.
    `target_removed=True` retires an entry whose reproducer can no longer run because the CODE IT TESTS WAS REMOVED
    (collection/import failure, or ImportError, ModuleNotFoundError, AttributeError or NameError that is NOT the bug's
    own recorded failure). It needs `removed_in`: a commit whose diff deletes the definition the error says is
    missing, with no definition of that name left at HEAD and no identical body added under another name (a rename).
    -> notes to print."""
    if not reason.strip():
        raise LedgerError("--reason is required")
    in_tree = path_of(root, eid).is_file()
    newest = ct.newest_committed(root, eid)
    has_git = git_head(root) is not None
    if in_tree:
        entry = load(root, eid)
    elif newest is not None:
        entry = newest[2]
        if (Path(root) / ct.LEDGER_DIR / ct.TOMBSTONES_SUBDIR / f"{eid}.json").is_file():
            raise LedgerError(f"{eid} already has a tombstone")
    else:
        raise LedgerError(f"no entry {eid} (not in the working tree, and no committed version in git history)")
    state = entry["state"]
    derived = "unreproduced" if state == "candidate" else "closed"
    removal, same_name = None, []
    rep = entry.get("reproducer") if state in ct.RUN_STATES else None
    if target_removed and rep is None:
        raise LedgerError(f"refused: --target-removed applies to an entry with a reproducer; {eid} is '{state}'")
    if target_removed and not removed_in:
        raise LedgerError(f"refused: --target-removed needs --removed-in <commit>: the commit whose diff removed the "
                          f"code the reproducer imports (`git log -S<name>` finds it). {ct.removal_advice(eid)}")
    if rep is not None:                 # has a reproducer: a failing bug may not vanish
        fp, _why = ct.fingerprint_reproducer(root, rep["kind"], rep["target"])
        if fp is None and state == "closed-fixed" and rep["kind"] == "pytest":
            res = ct.run_source(root, rep)           # the reproducer file is gone: judge its RECORDED source
        else:
            res = ct.run_reproducer(root, rep)
        gone, text = ct.target_gone(res, rep)        # the bug's own recorded failure is never evidence of removal
        restore = "" if in_tree else f" (restore it with `{LEDGER_CMD} reopen {eid}`)"
        deeper = ct.deeper_failure(res, rep)
        if res.verdict == ct.PASS:
            if target_removed:
                raise LedgerError(f"refused: --target-removed, but {eid}'s reproducer PASSES: the code it tests "
                                  f"still exists. Tombstone it without --target-removed")
            if state in ct.OPEN_STATES:
                raise LedgerError(f"refused: {eid} is '{state}' (open) and its reproducer passes now, which only means the "
                                  f"test or the code changed: an open bug cannot be tombstoned. If the code is fixed, "
                                  f"`{LEDGER_CMD} fix {eid}` first (it records the fix); if the test was edited to "
                                  f"pass, restore it with `git checkout -- {rep['target'].split('::')[0]}`")
            _require_tracked_imports(root, res, rep, f"tombstone {eid}")
            derived = "passing"
        elif gone and target_removed:
            got = ct.removal_of(res)
            ct.SAME_NAME_NOTES.clear()
            why = ct.removal_problem(root, removed_in, got, rep["target"].split("::")[0], rep.get("source"))
            if why:
                raise LedgerError(f"refused: --removed-in {removed_in}: {why}. {ct.removal_advice(eid)}")
            same_name = list(ct.SAME_NAME_NOTES)
            full = (ct._git(root, "rev-parse", "--verify", "-q", f"{removed_in}^{{commit}}") or removed_in).strip()
            derived, removal = "closed", (text[:400], full, got)
        else:
            if target_removed:
                if deeper:
                    msg = (f"--target-removed, but {eid}'s reproducer {rep['target']} fails on {deeper.get('name')!r} "
                           f"INSIDE code that still exists ({deeper.get('frame_file')}), not in its own import or call"
                           f"{ct._deeper_sentence(res, rep, eid, state)}")
                else:
                    msg = (f"--target-removed, but {eid}'s reproducer {rep['target']} "
                           f"{'FAILS with ' + str(res.signature) if res.verdict == ct.FAIL else 'cannot be judged: ' + str(res.why)}"
                           f"{', which is the bug itself, not removed code' if ct._own_failure(res, rep) else ''}: "
                           f"the bug is still there. "
                           + (f"Restore it with `{LEDGER_CMD} reopen " + eid + "` (a regression)"
                              if state == "closed-fixed" else "Fix the code"))
            elif gone:
                msg = (f"{eid}'s reproducer {rep['target']} {'FAILS with ' + str(res.signature) if res.verdict == ct.FAIL else 'cannot be collected'}"
                       f", which looks like the code it tests was removed or renamed. {ct.removal_advice(eid)}")
            elif deeper:
                msg = (f"{eid}'s reproducer {rep['target']} FAILS ({res.signature}) INSIDE code that still exists "
                       f"({deeper.get('frame_file')})" + ct._deeper_sentence(res, rep, eid, state))
            elif res.verdict == ct.FAIL and state == "closed-fixed":
                msg = (f"{eid}'s reproducer {rep['target']} FAILS ({res.signature or 'non-zero exit'}): a fixed bug that "
                       f"fails again is a regression, and the bug is open again. Fix the code, or record the regression "
                       f"with `{LEDGER_CMD} reopen {eid}`; if the API changed on purpose (not removed), update "
                       f"the reproducer and `{LEDGER_CMD} rerecord {eid} --reason ...`")
            elif res.verdict == ct.FAIL:
                msg = (f"{eid}'s reproducer {rep['target']} FAILS ({res.signature or 'non-zero exit'}): the bug is "
                       f"still open, so it cannot be tombstoned. Fix the code, or close it as wontfix with "
                       f"`{LEDGER_CMD} close {eid} --as wontfix --reason ...` and tombstone it then")
            else:
                msg = (f"{eid}'s reproducer {rep['target']} cannot be judged ({res.why}); an entry whose "
                       f"reproducer produces no verdict cannot be tombstoned")
            raise LedgerError("refused: " + msg + restore)
    notes = []
    if in_tree and has_git and newest is None:      # never committed: nothing to bind, and its deletion is not flagged
        path_of(root, eid).unlink()
        return notes + (_retire_reproducer_file(root, rep or entry.get('reproducer')) if (rep or entry.get('reproducer')) else [])
    if has_git:
        text = newest[1]                                  # (never None here: see the two cases above)
        if in_tree and json.loads(newest[1]) != entry:
            raise LedgerError(f"refused: {eid} has uncommitted changes. The tombstone binds the last COMMITTED "
                              f"content: commit the entry first, then tombstone it")
    else:
        text = path_of(root, eid).read_text(encoding="utf-8")
    d = Path(root) / ct.LEDGER_DIR / ct.TOMBSTONES_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    rec = {"id": eid, "title": entry["title"], "last_state": state, "last_derived": derived,
           "content_sha256": hashlib.sha256(text.encode()).hexdigest(), "reason": reason.strip(),
           "deleted_at": now(), "entry": entry}
    if removal is not None:
        rec.update(target_removed=True, removal_error=removal[0], removed_in=removal[1], removal=removal[2])
        if same_name:
            rec["same_name_elsewhere"] = same_name
    (d / f"{eid}.json").write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    if in_tree:
        path_of(root, eid).unlink()
    return notes + (_retire_reproducer_file(root, rep or entry.get('reproducer')) if (rep or entry.get('reproducer')) else [])


BUILTIN_FIXTURES = frozenset({
    "self", "cls", "request", "tmp_path", "tmp_path_factory", "tmpdir", "tmpdir_factory", "monkeypatch", "capsys",
    "capfd", "capsysbinary", "capfdbinary", "caplog", "recwarn", "pytestconfig", "cache", "doctest_namespace",
    "record_property", "record_xml_attribute", "record_testsuite_property", "testdir", "pytester"})


def _names_in(node) -> set:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | \
        {n.value.id for n in ast.walk(node) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}


def _is_autouse_fixture(st) -> bool:
    for d in getattr(st, "decorator_list", []):
        call = d if isinstance(d, ast.Call) else None
        name = ast.unparse(call.func if call else d)
        if name.endswith("fixture") and call is not None and any(
                k.arg == "autouse" and isinstance(k.value, ast.Constant) and k.value.value for k in call.keywords):
            return True
    return False


def scaffold(root: Path, eid: str, node: str, to=None):
    """Copy ONE test plus what it reaches IN ITS FILE (fixtures, helpers, constants, imports, autouse fixtures,
    setup/teardown functions, pytest hooks, `pytestmark`) into a new dedicated file. The source file is never
    modified. -> (new node id, notes). Limits are returned as notes, never hidden."""
    parts = node.split("::")
    src_rel = parts[0]
    src_path = Path(root) / src_rel
    try:
        text = src_path.read_text(encoding="utf-8")
        tree = ast.parse(text)
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        raise LedgerError(f"refused: cannot read {src_rel} ({exc})")
    lines = text.splitlines(keepends=True)
    names = [p.split("[", 1)[0] for p in parts[1:]]
    ids = parts[-1][len(names[-1]):] if len(parts) > 1 else ""
    if not names:
        raise LedgerError("refused: --scaffold-from needs a node id with a test name (path::test_name)")
    scope, target, owner = tree.body, None, None
    for nm in names:
        target = next((n for n in scope if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                       and n.name == nm), None)
        if target is None:
            raise LedgerError(f"refused: {nm} not found in {src_rel}")
        if isinstance(target, ast.ClassDef):
            owner = target
        scope = getattr(target, "body", [])
    if isinstance(target, ast.ClassDef):
        raise LedgerError("refused: --scaffold-from names a class; name one test function or method")
    top_owner = owner

    def seg(st):
        start = min([st.lineno] + [d.lineno for d in getattr(st, "decorator_list", [])])
        return "".join(lines[start - 1:st.end_lineno]).rstrip("\n") + "\n"

    defs, assigns = {}, {}
    for st in tree.body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs[st.name] = st
        elif isinstance(st, ast.Assign):
            for t in st.targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        assigns[n.id] = st
        elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
            assigns[st.target.id] = st
    notes, wanted = [], set()
    param_names = set()
    for d in getattr(target, "decorator_list", []):
        if isinstance(d, ast.Call) and ast.unparse(d.func).endswith("parametrize") and d.args \
                and isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str):
            param_names |= {x.strip() for x in d.args[0].value.split(",")}
    roots = [top_owner or target]
    args = [a.arg for a in target.args.posonlyargs + target.args.args + target.args.kwonlyargs]
    todo = list(_names_in(top_owner or target)) + [a for a in args if a not in param_names]
    unresolved = [a for a in args if a not in param_names and a not in BUILTIN_FIXTURES and a not in defs
                  and a not in assigns]
    for st in tree.body:                            # always reached by pytest, by name or by convention
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)) and not st.name.startswith("test") and (
                _is_autouse_fixture(st) or st.name.startswith(("setup_", "teardown_", "pytest_"))):
            todo.append(st.name)
        if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in st.targets):
            todo.append("pytestmark")
    while todo:
        n = todo.pop()
        if n in wanted:
            continue
        st = defs.get(n) or assigns.get(n)
        if st is None or (isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)) and st.name.startswith("test")
                          and st is not target) or st is top_owner or st is target:
            continue
        wanted.add(n)
        todo.extend(_names_in(st))
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            todo.extend(a.arg for a in st.args.posonlyargs + st.args.args + st.args.kwonlyargs)
    keep_ids = {id(defs[n]) for n in wanted if n in defs} | {id(assigns[n]) for n in wanted if n in assigns}
    out = []
    for st in tree.body:
        if isinstance(st, (ast.Import, ast.ImportFrom)):
            out.append(seg(st))
        elif id(st) in keep_ids:
            out.append(seg(st))
        elif st is (top_owner or target):
            if top_owner is None:
                out.append(seg(st))
            else:
                import copy
                cls = copy.deepcopy(st)
                cls.body = [m for m in cls.body if not (isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                                                        and m.name.startswith("test") and m.name != target.name)] or [ast.Pass()]
                out.append(ast.unparse(ast.fix_missing_locations(cls)) + "\n")
                notes.append("the target's class was rewritten with ast.unparse (comments inside it are not kept)")
        elif isinstance(st, (ast.Expr, ast.If, ast.Try, ast.With, ast.For, ast.While)) \
                and not (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant)):
            out.append(seg(st))
            notes.append(f"copied the module-level statement at line {st.lineno} as is (it runs at import time)")
    if to:
        dest_rel = to
    elif os.environ.get(REPRO_DIR_ENV):
        dest_rel = repro_path(root, eid)
    else:                      # next to the source test: conftest.py and fixture resolution are then identical
        dest_rel = (Path(src_rel).parent / f"test_{eid.replace('-', '_')}.py").as_posix()
    dest = Path(root) / dest_rel
    if dest.exists():
        raise LedgerError(f"refused: {dest_rel} already exists; the scaffold never overwrites a file")
    header = (f"# Dedicated reproducer for {eid}, scaffolded from {node}.\n"
              f"# One test function; the code in this file is part of the reproducer (`rerecord` records an edit).\n")
    body = "\n\n".join(x for x in out if x.strip())
    has_mark = any(isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark"
                                                       for t in st.targets) and "pytestmark" in wanted
                   for st in tree.body)
    skip = ('pytest.mark.skipif(os.environ.get("BUG_LEDGER_RUN") != "1", '
            'reason="bug-ledger reproducer: run via python -m bug_ledger check")')
    mark = (f"pytestmark = (pytestmark if isinstance(pytestmark, list) else [pytestmark]) + [{skip}]"
            if has_mark else f"pytestmark = [{skip}]")
    has_import = lambda mod: any(isinstance(st, ast.Import) and any(a.name == mod and not a.asname for a in st.names)
                                 for st in tree.body)
    imp = "".join(f"import {m}\n" for m in ("os", "pytest") if not has_import(m))
    body = body + ("\n\n# the ledger guard: open reproducers fail on purpose, so the project's default run skips them;\n"
                   "# the ledger itself sets BUG_LEDGER_RUN=1 for every run it makes\n") + mark
    if imp:                       # after any `from __future__` imports, which must come first
        fut = [m for m in re.finditer(r"^from __future__ import [^\n]*(?:\\\n[^\n]*)*\n", body, re.M)]
        at = fut[-1].end() if fut else 0
        body = body[:at] + imp + body[at:]
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(header + "\n" + body + "\n", encoding="utf-8")
    new_node = f"{dest_rel}::" + "::".join([top_owner.name] if top_owner else []) + \
        ("::" if top_owner else "") + target.name + ids
    new_node = new_node.replace("::::", "::")
    for a in unresolved:
        notes.append(f"fixture `{a}` is not defined in {src_rel}: it comes from a conftest.py or a plugin. The new "
                     f"file only sees conftest.py files in its own directory and above; check that it still collects")
    notes.append(f"LIMITS: names resolved by static reading only (not getattr/globals/dynamic dispatch); fixtures from "
                 f"conftest.py are not copied; {src_rel} was NOT modified, so the original test stays there and "
                 f"should be deleted by the fix's author once the entry is reproduced")
    problem = ct.dedicated_problem(root, new_node)
    if problem:
        notes.append(f"WARNING: the scaffold is not a dedicated file yet: {problem}")
    before, after = _fixture_map(root, node, {src_rel}), _fixture_map(root, new_node, {dest_rel})
    if before is not None and after is None:
        dest.unlink()
        raise LedgerError(f"refused: the scaffold does not collect under pytest (it cannot list its fixtures). Nothing "
                          f"was written. Try `--to {Path(src_rel).parent.as_posix()}/test_<name>.py`, or copy the "
                          f"test by hand")
    if before is None or after is None:
        notes.append("WARNING: the fixture plan of the original and the scaffold could NOT be compared (pytest could "
                     "not list the fixtures of one of them); check by hand that the new test sets up the same way")
    else:
        diff = [f"`{n}` resolves to {before.get(n, '(nothing)')} in the original but {after.get(n, '(nothing)')} in "
                f"the scaffold" for n in sorted(set(before) | set(after)) if before.get(n) != after.get(n)]
        if diff:
            dest.unlink()
            raise LedgerError(f"refused: the scaffold would not set up like the original ({'; '.join(diff[:4])}"
                              f"{'; ...' if len(diff) > 4 else ''}). Nothing was written. Put the dedicated file in the "
                              f"source test's directory (`--to {Path(src_rel).parent.as_posix()}/test_<name>.py`), or "
                              f"copy the missing fixture by hand")
        notes.append(f"fixture plan identical to the original ({len(before)} fixtures compared with "
                     f"`pytest --fixtures-per-test`)")
    return new_node, notes


_FIXTURE_LINE = re.compile(r"^(\w+) -- (.+?)(?::(\d+))?$")


def _fixture_map(root: Path, node: str, own_files: set):
    """{fixture name: where it is defined} for one test, from `pytest --fixtures-per-test`; a definition inside the
    test's own file is shown as '<this file>' so the original and its copy compare equal. None if pytest cannot list."""
    env = {k: v for k, v in os.environ.items() if k != ct.GUARD_ENV}
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "--fixtures-per-test", "-v", "-p", "no:cacheprovider",
                            "-m", "", "--rootdir", str(root), node], cwd=str(root), capture_output=True, text=True, timeout=180, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    out = {}
    for line in (r.stdout or "").splitlines():
        m = _FIXTURE_LINE.match(line.rstrip())
        if m and not line.startswith(" "):
            where = m.group(2)
            out[m.group(1)] = "<this file>" if where in own_files else where
    return out or None


# --------------------------------------------------------------------------- the session brief (budgeted, labelled cache)
BRIEF_BUDGET_ENV = "BUG_LEDGER_BRIEF_BUDGET"
DEFAULT_BRIEF_BUDGET = 20.0


def _uncommitted_hash(root: Path) -> str:
    """sha256 of the uncommitted change: `git diff HEAD` plus the content of every untracked, non-ignored file."""
    h = hashlib.sha256()
    h.update((ct._git(root, "diff", "HEAD", "--binary") or "").encode("utf-8", "replace"))
    out = subprocess.run(["git", "ls-files", "-o", "--exclude-standard", "-z"], cwd=str(root), capture_output=True,
                         text=True).stdout
    for rel in sorted(x for x in out.split("\0") if x):
        h.update(rel.encode())
        try:
            h.update(Path(root, rel).read_bytes())
        except OSError:
            h.update(b"?")
    return h.hexdigest()


def _brief_key(root: Path, entry: dict, tree: str, dirty: str) -> str:
    rep = entry["reproducer"]
    src = rep.get("source") if isinstance(rep.get("source"), str) else json.dumps(
        [rep.get("target"), rep.get("fails_with")])
    return hashlib.sha256(json.dumps([hashlib.sha256(src.encode()).hexdigest(), tree, dirty, entry.get("state"),
                                      len(entry.get("history") or [])]).encode()).hexdigest()


def _stat_hash(root: Path) -> str:
    """sha256 over (path, mtime_ns, size) of every tracked and untracked-but-not-ignored file: an edit that is REVERTED
    while the reproducers run still moves it, which the content-based key cannot see."""
    h = hashlib.sha256()
    out = subprocess.run(["git", "ls-files", "-z", "-c", "-o", "--exclude-standard"], cwd=str(root),
                         capture_output=True, text=True).stdout
    for rel in sorted(x for x in out.split("\0") if x):
        try:
            st = os.stat(Path(root) / rel)
            h.update(f"{rel}\0{st.st_mtime_ns}\0{st.st_size}\n".encode())
        except OSError:
            h.update(f"{rel}\0?\n".encode())
    return h.hexdigest()


def _age(at) -> str:
    try:
        d = max(0, int(__import__("time").time() - float(at)))
    except (TypeError, ValueError):
        return "at an unknown time"
    return (f"{d}s ago" if d < 90 else f"{d // 60}m ago" if d < 5400 else f"{d // 3600}h ago" if d < 172800
            else f"{d // 86400}d ago")


def _commits_ago(root: Path, commit):
    out = ct._git(root, "rev-list", "--count", f"{commit}..HEAD") if commit else None
    return out.strip() if out else None


def brief_report(root: Path, budget=None, workers=None):
    """The session brief's evidence: like `check`, but each live entry is re-derived only when its reproducer, the HEAD
    tree or the uncommitted diff changed since it was last derived (a local cache in .git/bug-ledger/, never
    committed), and only within a time budget. Every entry that is NOT derived just now carries a `label` that says
    so: `cached ...`, `not re-derived this session: last derived <state> at <commit>, <N> commits ago`, or `never
    derived`. -> ct.Report whose evaluations may carry `.label`."""
    from concurrent.futures import ThreadPoolExecutor, wait
    import time as _t
    t0 = _t.time()
    if budget is None:
        try:
            budget = float(os.environ.get(BRIEF_BUDGET_ENV, DEFAULT_BRIEF_BUDGET))
        except ValueError:
            budget = DEFAULT_BRIEF_BUDGET
    workers = ct.DEFAULT_WORKERS if workers is None else workers
    deadline = t0 + budget
    ct._ABORT.clear()
    ct.prune_stale_worktrees(root)
    runs0 = ct._RUNS[0]
    entries, problems = ct.load_entries(root)
    items = [entries[k] for k in sorted(entries)]
    has_git = git_head(root) is not None
    tree = (ct._git(root, "rev-parse", "HEAD^{tree}") or "").strip() if has_git else ""
    dirty = _uncommitted_hash(root) if has_git else ""
    stat0 = _stat_hash(root) if has_git else ""
    head = git_head(root)
    evals, todo = {}, []
    excl_map = ct.exclusive_entries(root, items)
    for e in items:
        if e["state"] not in ct.RUN_STATES:
            evals[e["id"]] = ct.evaluate_entry(root, e)
            continue
        excl = excl_map.get(e["id"])
        if excl:                      # an exclusive fixture (a shared schema rebuild): never run here, never cached
            ev = ct.Evaluation(e, "NOT-DERIVED")
            ev.info, ev.exclusive, ev.last = ct.entry_info(e), excl, None
            why = ("its fixture plan could not be computed, so it is treated as exclusive" if excl == [ct.UNKNOWN_PLAN]
                   else f"uses the exclusive fixture {', '.join(excl)}")
            ev.label = (f"not run at session start: {why}; run "
                        f"`{LEDGER_CMD} check` (recorded state: {e['state']})")
            evals[e["id"]] = ev
            continue
        key = _brief_key(root, e, tree, dirty) if has_git else None
        rec = ct.cache_read(root, "brief", e["id"]) if has_git else None
        if rec and key and rec.get("key") == key:
            ev = ct.Evaluation(e, rec["derived"], rec.get("problem"), False, None, rec.get("note"))
            ev.info, ev.warnings = ct.entry_info(e), list(rec.get("warnings") or [])
            ev.cached = True
            ev.label = (f"cached {_age(rec.get('at'))} at {str(rec.get('head') or '?')[:10]}: not re-run this session; "
                        f"the cache cannot see data files, the database or environment variables")
            evals[e["id"]] = ev
        else:
            todo.append((e, key, rec))

    def derive(e):
        return ct.evaluate_entry(root, e)
    par = [t for t in todo if not t[0].get("serial")]
    ser = [t for t in todo if t[0].get("serial")]
    ex = ThreadPoolExecutor(max_workers=max(1, workers))
    futs = {}
    try:
        futs = {ex.submit(derive, e): (e, key, rec) for e, key, rec in par}
        done, _pending = wait(list(futs), timeout=max(0.0, deadline - _t.time()))
        results = {futs[f][0]["id"]: f.result() for f in done if not f.cancelled() and f.exception() is None}
        batch_done = len(done) == len(futs)
        for e, key, rec in ser:                           # serial entries run alone, while the budget lasts
            if _t.time() >= deadline or not batch_done:
                break
            f = ex.submit(derive, e)
            futs[f] = (e, key, rec)
            d2, p2 = wait([f], timeout=max(0.0, deadline - _t.time()))
            if d2 and f.exception() is None:
                results[e["id"]] = f.result()
    finally:
        ct._ABORT.set()                                   # out of budget: start nothing new, kill what is running
        ct._cleanup_live()
        ex.shutdown(wait=False, cancel_futures=True)
    moved = False
    if has_git and results:           # the checkout changed while the reproducers ran: nothing derived is stored
        moved = (((ct._git(root, "rev-parse", "HEAD^{tree}") or "").strip() != tree) or _uncommitted_hash(root) != dirty
                 or _stat_hash(root) != stat0)
    for e, key, rec in todo:
        if e["id"] in results:
            ev = results[e["id"]]
            ev.label = "derived while the checkout was changing (not cached)" if moved else None
            if has_git and key and not moved:
                ct.cache_write(root, "brief", e["id"], {
                    "key": key, "derived": ev.derived, "problem": ev.problem, "note": ev.note, "warnings": ev.warnings,
                    "head": head, "at": _t.time(), "when": _t.strftime("%Y-%m-%d %H:%M"), "state": e["state"]})
        else:
            ev = ct.Evaluation(e, "NOT-DERIVED")
            ev.info = ct.entry_info(e)
            if rec:
                ago = _commits_ago(root, rec.get("head"))
                ev.label = (f"not re-derived this session: last derived {rec.get('derived')} at "
                            f"{str(rec.get('head') or '?')[:10]}, "
                            f"{(ago + ' commits ago') if ago is not None else 'an unknown number of commits ago'}; the "
                            f"cache cannot see data files, the database or environment variables")
                ev.last = rec.get("derived")
            else:
                ev.label = "never derived (not finished within the time budget: it ran and was stopped, or never started)"
                ev.last = None
        evals[e["id"]] = ev
    ct._ABORT.clear()
    ordered = [evals[e["id"]] for e in items]
    ct.TOMB_DEADLINE[0] = deadline
    try:
        hp, notes = ct.history_problems(root) if ct.bugs_dir(root).is_dir() else ([], [])
        notes = list(notes)
        tp = ct.tombstone_problems(root, notes)
    finally:
        ct.TOMB_DEADLINE[0] = None
    probs = list(problems) + hp + tp + [e.problem for e in ordered if e.problem]
    infos = [i for e in ordered for i in e.info]
    rep = ct.Report(ordered, probs, _t.time() - t0, list(notes) + [e.note for e in ordered if e.note]
                    + [w for e in ordered for w in e.warnings] + infos + ct.ENV_WARNINGS,
                    runs=ct._RUNS[0] - runs0, workers=workers)
    return rep


# ---- retirements: what a tombstone retired, and the way back ------------------------------------------------------------
def _tombstone_file(root: Path, eid: str) -> Path:
    return Path(root) / ct.LEDGER_DIR / ct.TOMBSTONES_SUBDIR / f"{eid}.json"


def _commit_date(root: Path, commit: str, _cache={}):
    import datetime as _dt
    key = (str(root), commit)
    if key not in _cache:
        out = (ct._git(root, "show", "-s", "--format=%cI", commit) or "").strip()
        try:
            _cache[key] = _dt.datetime.fromisoformat(out)
        except ValueError:
            _cache[key] = None
    return _cache[key]


def _adding_commits(root: Path, rel_dir: str) -> dict:
    """{file name: (full commit hash, committer date)} of the commit that ADDED each file under `rel_dir` (first-parent,
    newest adding commit), from git. A file git does not know (uncommitted) is absent: it counts as NOW. Rewriting git
    history is out of model."""
    import datetime as _dt
    out = ct._git(root, "log", "-m", "--first-parent", "--diff-filter=A", "--name-only", "--format=%x00%H %cI", "--", rel_dir)
    res = {}
    if not out:
        return res
    for chunk in out.split("\0")[1:]:
        lines = [x for x in chunk.splitlines() if x.strip()]
        if not lines:
            continue
        head = lines[0].split(" ", 1)
        try:
            when = _dt.datetime.fromisoformat(head[1].strip())
        except (ValueError, IndexError):
            continue
        for name in lines[1:]:
            res.setdefault(os.path.basename(name), (head[0], when))          # newest first: keep the newest adding commit
    return res


def _first_commit_with_event(root: Path, eid: str, event: dict):
    """(commit, committer date) of the OLDEST committed version of the entry file that holds `event` (compared as
    everywhere: every field but `from`), or None when no committed version holds it (it is still uncommitted)."""
    key = ct._event_key(event)
    found = None
    for c, text in ct.committed_texts(root, eid):                      # newest first: the last hit is the oldest
        try:
            h = json.loads(text).get("history")
        except (ValueError, AttributeError):
            continue
        if isinstance(h, list) and any(ct._event_key(x) == key for x in h):
            found = c
    return (found, _commit_date(root, found)) if found else None


def _shallow_boundary(root: Path) -> set:
    gd = (ct._git(root, "rev-parse", "--git-common-dir") or ".git").strip()
    f = Path(root) / gd / "shallow"
    try:
        return set(f.read_text().split()) if f.is_file() else set()
    except OSError:
        return set()


RECENT_COMMITS = int(os.environ.get("BUG_LEDGER_RECENT_COMMITS", "50"))   # a retirement also counts as recent when its commit is among the last 50 of HEAD


def retirements(root: Path, days: int = 30, claims_only: bool = False, everything: bool = False) -> list:
    """Every retirement and every CLAIM, each dated by GIT and nothing the files say about themselves:
      - tombstones: the committer date of the commit that ADDED the file (an uncommitted one counts as now); the flag
        "retired within 30 days of a re-record" comes from the committer date of the commit that first added the
        `rerecorded` event to the COMMITTED entry file; an entry never committed before its retirement says so;
      - every entry in a closed state other than closed-fixed (wontfix, duplicate, unconfirmed): the date of the commit that
        first moved it into that state; a restore removes nothing, and each `restored` event is listed itself.
    In the window when the date is within `days` OR the commit is among the last 50 first-parent commits of HEAD (a
    fast-forward merge and a date-preserving rebase keep the old dates). A shallow clone says so and never misdates.
    Removal claims and re-record flags come first, then newest first. `everything` ignores the window."""
    import datetime as _dt
    now_ = _dt.datetime.now(_dt.timezone.utc)
    cutoff = now_ - _dt.timedelta(days=days)
    recent = set((ct._git(root, "rev-list", "--first-parent", f"-n{RECENT_COMMITS}", "HEAD") or "").split()) if RECENT_COMMITS > 0 else set()
    boundary = _shallow_boundary(root)
    out = []

    def place(commit, at):
        """(at, commit label, in the window?, shallow-undated?)"""
        if commit is None:
            return now_, "uncommitted", True, False
        if commit in boundary:
            return now_, commit[:7], True, True
        return at, commit[:7], (everything or at >= cutoff or commit in recent), False

    tdir = Path(root) / ct.LEDGER_DIR / ct.TOMBSTONES_SUBDIR
    if tdir.is_dir() and not claims_only:
        dates = _adding_commits(root, f"{ct.LEDGER_DIR}/{ct.TOMBSTONES_SUBDIR}")
        for f in sorted(tdir.glob("*.json")):
            commit, at = dates.get(f.name, (None, now_))
            at, label, inside, shallow = place(commit, at)
            if not inside:
                continue
            raw = ct._git(root, "show", f"{commit}:./{ct.LEDGER_DIR}/{ct.TOMBSTONES_SUBDIR}/{f.name}") if commit else None
            try:
                t = json.loads(raw if raw is not None else f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                t = None
            if not isinstance(t, dict):
                t = {}
            eid = t.get("id") or f.stem
            sha = t.get("content_sha256")
            bound = next((json.loads(tx) for _c, tx in ct.committed_texts(root, f.stem)
                          if hashlib.sha256(tx.encode()).hexdigest() == sha), None)
            ent = bound if isinstance(bound, dict) else (t.get("entry") if isinstance(t.get("entry"), dict) else {})
            state = ent.get("state")
            kind = ("target-removed" if t.get("target_removed") else "fixed" if state == "closed-fixed" else
                    "wontfix" if state == "closed-wontfix" else "duplicate" if state == "closed-duplicate" else
                    "unconfirmed" if state == "closed-unconfirmed" else "candidate" if state == "candidate" else str(state))
            rer = []
            if bound is not None:
                for e in ent.get("history") or []:
                    if isinstance(e, dict) and e.get("event") == "rerecorded":
                        got = _first_commit_with_event(root, f.stem, e)
                        w = got[1] if got else at
                        if got is None or 0 <= (at - w).days <= 30:
                            rer.append(e.get("reason"))
            rem = t.get("removal") if isinstance(t.get("removal"), dict) else {}
            out.append({"id": eid, "kind": kind, "reason": t.get("reason"), "commit": label, "at": at, "shallow": shallow,
                        "title": ent.get("title") or t.get("title"), "rerecorded": rer, "removed_in": t.get("removed_in"),
                        "object": rem.get("name") if t.get("target_removed") else None, "of": ent.get("duplicate_of"),
                        "unverified": bound is None, "same_name": t.get("same_name_elsewhere") or []})
    bdir = Path(root) / ct.LEDGER_DIR / ct.BUGS_SUBDIR
    if bdir.is_dir():
        for f in sorted(bdir.glob("*.json")):
            try:
                e = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            h = e.get("history") if isinstance(e, dict) else None
            if not isinstance(h, list):
                continue
            st = e.get("state")
            if st in ("closed-wontfix", "closed-duplicate", "closed-unconfirmed"):
                ev = next((x for x in reversed(h) if isinstance(x, dict) and x.get("event") == "closed" and x.get("to") == st), None)
                got = _first_commit_with_event(root, f.stem, ev) if ev else None
                at, label, inside, shallow = place(got[0] if got else None, got[1] if got else None)
                if inside:
                    out.append({"id": e.get("id") or f.stem, "kind": "claim-" + st[len("closed-"):], "reason": e.get("close_reason"),
                                "commit": label, "at": at, "shallow": shallow, "title": e.get("title"), "rerecorded": [],
                                "removed_in": None, "object": None, "of": e.get("duplicate_of"), "unverified": False,
                                "from": ev.get("from") if ev else None})
            if claims_only:
                continue
            for ev in h:
                if isinstance(ev, dict) and ev.get("event") == "restored":
                    got = _first_commit_with_event(root, f.stem, ev)
                    at, label, inside, shallow = place(got[0] if got else None, got[1] if got else None)
                    if inside:
                        out.append({"id": e.get("id") or f.stem, "kind": "restored", "reason": ev.get("reason"), "commit": label,
                                    "at": at, "shallow": shallow, "title": e.get("title"), "rerecorded": [], "removed_in": None,
                                    "object": None, "of": None, "unverified": False, "state": e.get("state")})
    if claims_only:
        out = [r for r in out if r["kind"].startswith("claim-") or r["kind"] in ("wontfix", "duplicate", "unconfirmed")]
    out.sort(key=lambda r: (not (r["kind"] == "target-removed" or r["rerecorded"]), -r["at"].timestamp()))
    return out


def claims_count(root: Path) -> int:
    """Entries and tombstones that stand on a CLAIM (wontfix / duplicate / unconfirmed), whatever their age."""
    return len(retirements(root, claims_only=True, everything=True))


def retirement_line(r: dict) -> str:
    """One brief line for a retirement or claim: kind, id, title, the removed object, reason, commit, flags, the way back."""
    when = "an unknown date (shallow clone: the commit that added it is not in this clone)" if r.get("shallow") else str(r["at"].date())
    where = f"in {r['commit']} on {when}"
    flags = ""
    if r.get("rerecorded"):
        flags += f" [FLAG: retired within 30 days of a re-record: {r['rerecorded'][0]!r}]"
    if r.get("same_name"):
        flags += f" [same-name definition elsewhere, not the removed one: {', '.join(r['same_name'])}]"
    if r.get("unverified"):
        flags += " [never committed before retirement: its history is unverified]"
    k, i, t = r["kind"], r["id"], r.get("title")
    if k in ("wontfix", "claim-wontfix"):
        undo = f"{LEDGER_CMD} {'restore' if k == 'wontfix' else 'reopen'} {i}"
        return f"wontfix (behaviour kept on purpose): {r['reason']} - {i} '{t}' {where}{flags}; undo: {undo}"
    if k in ("duplicate", "claim-duplicate"):
        return (f"closed as a duplicate of {r.get('of')}: {r['reason']} - {i} '{t}' {where}{flags}; "
                f"if it is not the same bug: {LEDGER_CMD} {'restore' if k == 'duplicate' else 'reopen'} {i}")
    if k in ("unconfirmed", "claim-unconfirmed"):
        return f"closed unconfirmed: {r['reason']} - {i} '{t}' {where}{flags}"
    if k == "restored":
        return f"restored ({r.get('state')}): {i} '{t}' {where}: {r['reason']}"
    what = f" [removed object: {r['object']}]" if r.get("object") else ""
    kind = {"target-removed": "retired as removed", "fixed": "retired as fixed"}.get(k, f"retired ({k})")
    return (f"{kind}: {i} '{t}' - '{r['reason']}' {where}{what}{flags}; "
            f"if the behaviour still exists: {LEDGER_CMD} restore {i}")


def history_lines(root: Path, eid: str) -> list:
    """The full history of an entry, from the entry file or from its tombstone (which keeps every event, superseded
    versions and their reasons included)."""
    if path_of(root, eid).is_file():
        ent, src = load(root, eid), "entry"
    elif _tombstone_file(root, eid).is_file():
        ent, src = json.loads(_tombstone_file(root, eid).read_text(encoding="utf-8")).get("entry") or {}, "tombstone"
    else:
        raise LedgerError(f"no entry or tombstone {eid}")
    lines = [f"{eid} ({src}): state {ent.get('state')}"]
    if src == "tombstone":
        r = next((x for x in retirements(root, everything=True) if x["id"] == eid), None)
        if r:
            lines.append("  RETIRED: " + retirement_line(r))
    for e in ent.get("history") or []:
        extra = []
        if e.get("supersedes_versions"):
            extra.append(f"superseded version(s) {e['supersedes_versions']}")
        if e.get("removal_verified"):
            extra.append(f"removal verified at {str(e['removal_verified'].get('commit'))[:10]}")
        lines.append(f"  {e.get('at')} {e.get('event')} {e.get('from')}->{e.get('to')}"
                     + (f" '{e['reason']}'" if e.get("reason") else "") + (f" @{str(e['commit'])[:10]}" if e.get("commit") else "")
                     + (f" [{'; '.join(extra)}]" if extra else ""))
    return lines


def reattest(root: Path, eid: str) -> str:
    """The universal exit for an environment-caused red tombstone: run the embedded reproducer at HEAD, here, strictly
    (a fixed tombstone's reproducer must pass; a removal tombstone must show its recorded removal). If that holds, write
    `.ledger/attestations/<id>.json` (bound to the tombstone's sha256): once COMMITTED, the next check judges the
    tombstone at that commit. An attestation grants no verdict of its own; it only moves the commit the strict
    re-run is judged at. -> the attestation path."""
    tf = _tombstone_file(root, eid)
    if not tf.is_file():
        raise LedgerError(f"no tombstone for {eid}")
    notes = []
    problems = ct.tombstone_problems(root, notes, only=eid, at_head=True)
    if problems:
        raise LedgerError("refused: the tombstone does not hold here either, so there is nothing to attest: "
                          + "; ".join(problems) + f". If the bug is back, `{LEDGER_CMD} restore {eid}`")
    raw = tf.read_text(encoding="utf-8")
    t = json.loads(raw)
    d = Path(root) / ct.LEDGER_DIR / ct.ATTEST_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{eid}.json"
    f.write_text(json.dumps({"id": eid, "tombstone_sha256": hashlib.sha256(raw.encode()).hexdigest(), "at": now(),
                             "verdict": "removal still holds" if t.get("target_removed") else "reproducer passes",
                             "commit": git_head(root)}, indent=2) + "\n", encoding="utf-8")
    return str(f.relative_to(root))


def restore(root: Path, eid: str, notes=None) -> dict:
    """Reinstate a tombstoned entry and its reproducer file from the tombstone in its PRIOR state (a closed-fixed bug comes
    back closed-fixed and the check verifies it), with a `restored` event."""
    import copy
    tf = _tombstone_file(root, eid)
    if not tf.is_file():
        raise LedgerError(f"no tombstone for {eid}")
    if path_of(root, eid).is_file():
        raise LedgerError(f"{eid} already exists as an entry")
    t = json.loads(tf.read_text(encoding="utf-8"))
    entry = copy.deepcopy(t.get("entry") or {})
    rep = entry.get("reproducer")
    if not isinstance(rep, dict) or entry.get("state") in (None, "candidate"):
        raise LedgerError(f"refused: the tombstone of {eid} holds no reproducer to restore")
    if rep["kind"] == "pytest":
        rel = rep["target"].split("::")[0]
        dest = Path(root) / rel
        if dest.exists() and notes is not None and dest.read_text(encoding="utf-8", errors="replace") != rep.get("source"):
            notes.append(f"{rel} already holds another file: it was NOT overwritten, so the check reports the reproducer as "
                         f"changed. Put the recorded one back (`git checkout <commit> -- {rel}`) or "
                         f"`{LEDGER_CMD} rerecord {eid} --reason ...`")
        if not dest.exists():
            if not isinstance(rep.get("source"), str):
                raise LedgerError("refused: the tombstone embeds no reproducer source")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(rep["source"], encoding="utf-8")
    entry["history"].append({"at": now(), "event": "restored", "from": entry["state"], "to": entry["state"],
                             "reason": "restored from tombstone (prior state kept; `check` judges it)", "commit": git_head(root)})
    entry["seal"] = ct.compute_seal(entry)
    problems = ct.history_state_problems(entry)
    if problems:
        raise LedgerError("refused: the tombstoned history is not a legal chain (" + "; ".join(problems) + ")")
    save(root, entry)
    tf.unlink()
    return entry


def installed_check_problem(root: Path):
    """None when the repo's committed consistency test is the shipped one, else why `check` cannot be trusted: the
    installed copy is from another version (`CHECK_VERSION`)."""
    import re as _re
    for rel in ("tests/test_bug_ledger.py", "test_bug_ledger.py"):
        f = Path(root) / rel
        if f.is_file():
            m = _re.search(r'^CHECK_VERSION = "([^"]*)"', f.read_text(encoding="utf-8", errors="replace"), _re.M)
            have = m.group(1) if m else "unversioned (older than r12-1)"
            if have != ct.CHECK_VERSION:
                return (f"the installed check {rel} is from version {have}; this ledger is {ct.CHECK_VERSION}. An old "
                        f"check can pass entries and tombstones this version rejects (and the reverse): run "
                        f"`{LEDGER_CMD} install {root} --force`")
            return None
    return None
