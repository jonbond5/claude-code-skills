"""Criterion 5: memory never holds bug status (hook) and session start surfaces derived-open bugs."""
import json
import re
import subprocess
import sys

import pytest

from conftest import FIXED, HOOK, OTHER, PASSING, REG, SKILL, git, sh

sys.path.insert(0, str(SKILL))
from bug_ledger.check_template import LEDGER_CMD  # noqa: E402  (what every message prints: the absolute invocation)

MEM = "/opt/u/.claude/projects/-home-u-proj/memory/notes.md"
DATA = SKILL / "tests" / "data"


def hook(tool, path, **tool_input):
    ev = {"tool_name": tool, "tool_input": {"file_path": path, **tool_input}}
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(ev), capture_output=True, text=True)
    return r.returncode, r.stderr


def test_hook_blocks_status_claims_in_memory_and_points_to_the_ledger():
    for text in ["The null-customer bug is still open.",
                 "Bug: price drift - FIXED in 3f2a9c1.",
                 "Issue #42 is fixed on develop.",
                 "Known-broken: feed ingestion still fails on new accounts."]:
        rc, err = hook("Write", MEM, content="# Notes\n\n" + text + "\n")
        assert rc == 2, text
        assert "ledger" in err and "bug_ledger" in err, err


def test_hook_blocks_via_edit_and_multiedit_new_text():
    assert hook("Edit", MEM, old_string="x", new_string="The retry bug has been fixed.")[0] == 2
    assert hook("MultiEdit", MEM, edits=[{"old_string": "a", "new_string": "fine"},
                                         {"old_string": "b", "new_string": "Regression: still broken after merge."}])[0] == 2


def test_hook_allows_rules_lessons_and_pointers():
    for text in ["Rule: never mark a bug as fixed until its reproducer test passes.",
                 "Lesson: stale notes about a fixed bug cost a whole session; derive status from tests.",
                 "Bug status lives in the ledger (.ledger/bugs/); run `python -m bug_ledger status`.",
                 "See B-20261201-ab12cd in the ledger for the null-customer mechanism.",
                 "User prefers short replies."]:
        rc, err = hook("Write", MEM, content=text)
        assert rc == 0, (text, err)


def test_hook_allows_an_edit_that_removes_a_stale_claim(tmp_path):
    # old text carries the claim; the NEW text does not -> allowed (we want stale claims deleted)
    f = tmp_path / ".claude" / "projects" / "-p" / "memory" / "notes.md"
    f.parent.mkdir(parents=True); f.write_text("# n\nThe null bug is still open.\n")
    assert hook("Edit", str(f), old_string="The null bug is still open.", new_string="Bug status: see the ledger.")[0] == 0


def test_hook_is_scoped_to_memory_dirs():
    assert hook("Write", "/opt/u/proj/docs/notes.md", content="The null-customer bug is still open.")[0] == 0
    assert hook("Write", "/opt/u/proj/memory/x.md", content="The null-customer bug is still open.")[0] == 0  # no .claude/projects


def test_hook_fails_open_on_garbage_input():
    r = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True, text=True)
    assert r.returncode == 0


def test_hook_false_positive_rate_on_30_realistic_non_status_lines():
    lines = [l for l in (DATA / "nonstatus_memory_lines.txt").read_text().splitlines() if l.strip()]
    assert len(lines) == 30
    fps = [l for l in lines if hook("Write", MEM, content=l)[0] == 2]
    assert fps == [], fps


def test_hook_blocks_the_status_claim_corpus():
    lines = [l for l in (DATA / "status_claims.txt").read_text().splitlines() if l.strip()]
    missed = [l for l in lines if hook("Write", MEM, content=l)[0] != 2]
    assert missed == [], missed


# ---- session brief ---------------------------------------------------------------------
def test_session_brief_lists_exactly_the_derived_open_entries(repo):
    open_a = repo.new(title="open a"); assert repo.ledger("reproduce", open_a, "--pytest", REG).rc == 0
    open_b = repo.new(title="open b"); assert repo.ledger("reproduce", open_b, "--pytest", OTHER).rc == 0
    closed = repo.new(title="closed fixed"); assert repo.ledger("reproduce", closed, "--pytest", REG).rc == 0
    cand = repo.new(title="just a candidate")
    wont = repo.new(title="wontfix one"); assert repo.ledger("close", wont, "--as", "wontfix", "--reason", "meh").rc == 0
    # make `closed` genuinely fixed: swap in a passing reproducer is not allowed, so fix code then fix both
    repo.write("calc.py", FIXED); repo.commit("fix add")
    # code fix makes REG pass: open_a and closed now have a passing reproducer -> flip `closed` only
    assert repo.ledger("fix", closed).rc == 0
    brief = repo.ledger("session-brief")
    assert brief.rc == 0
    listed = re.findall(r"^- (B-\d{8}-[0-9a-f]{6})", brief.out, re.M)
    # derived-open now: open_b only (test_other_bug still fails). open_a is STALE (reproducer passes).
    assert listed == [open_b]
    assert re.findall(r"^! (B-\d{8}-[0-9a-f]{6})", brief.out, re.M) == [open_a]
    assert "1 unreproduced candidate" in brief.out and cand not in brief.out
    assert closed not in brief.out
    open_block = brief.out.split("RETIREMENTS")[0]                      # the open list never holds a closed entry; a wontfix is a
    assert wont not in open_block                                        # CLAIM and stays visible under RETIREMENTS / the claims line
    assert f"1 closed without a verified fix (wontfix/duplicate): {LEDGER_CMD} retirements --claims" in brief.out
    assert wont in brief.out and "wontfix (behaviour kept on purpose): meh" in brief.out


def test_session_brief_silent_where_ledger_not_adopted(tmp_path):
    d = tmp_path / "plain"; d.mkdir()
    r = sh([sys.executable, "-m", "bug_ledger", "session-brief"], d)
    assert r.rc == 0 and r.out == ""


def test_brief_is_derived_not_stored(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    assert eid in repo.ledger("session-brief").out
    repo.write("calc.py", FIXED)
    out = repo.ledger("session-brief").out
    assert not re.search(r"^- " + eid, out, re.M) and f"! " in out        # same file on disk, now not open
