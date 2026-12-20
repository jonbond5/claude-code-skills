"""Acceptance criteria 1-4, each demonstrated both ways against the real CLI and the shipped check."""
import json

import sys

from conftest import FIXED, OTHER, PASSING, REG, Run, git, make_repo, sh


def reproduced(repo, target=REG, **kw):
    eid = repo.new(**kw)
    r = repo.ledger("reproduce", eid, "--pytest", target)
    assert r.rc == 0, r.text
    return eid


# ---- C1 ---------------------------------------------------------------------------------
def test_c1_quiet_on_a_correct_ledger(repo):
    eid = reproduced(repo)                       # open: reproducer fails, state reproduced
    r = repo.check_test()
    assert r.rc == 0, r.text
    assert "1 reproducers -> 1 subprocess runs" in r.text      # cost is visible
    st = repo.ledger("status")
    assert f"{eid}  reproduced         open" in st.out


def test_c1_fails_on_open_entry_whose_reproducer_passes(repo):
    eid = reproduced(repo)
    repo.write("calc.py", FIXED)                 # code fixed, entry still says reproduced
    r = repo.check_test()
    assert r.rc != 0
    assert "stale open" in r.text and eid in r.text and "PASSES now" in r.text


def test_c1_fails_on_closed_fixed_entry_whose_reproducer_fails(repo):
    eid = reproduced(repo)
    repo.write("calc.py", FIXED); repo.commit("fix")
    assert repo.ledger("fix", eid).rc == 0
    assert repo.check_test().rc == 0             # fixed and green
    repo.write("calc.py", "def add(a, b):\n    return a * b\n")   # regression
    r = repo.check_test()
    assert r.rc != 0 and "regression" in r.text and eid in r.text


def test_c1_fails_on_removed_reproducer(repo):
    eid = reproduced(repo)
    repo.write("tests/test_calc.py", "from calc import add\n")      # test deleted
    r = repo.check_test()
    assert r.rc != 0 and "reproducer removed" in r.text and eid in r.text


def test_c1_fails_when_reproducer_source_changed(repo):
    eid = reproduced(repo)
    src = (repo.path / "tests/test_calc.py").read_text().replace("== 5", "== 4")   # weaken the test
    repo.write("tests/test_calc.py", src)
    r = repo.check_test()
    assert r.rc != 0 and "fingerprint" in r.text and eid in r.text


def test_c1_fails_when_evidence_or_reproducer_edited(repo):
    eid = reproduced(repo)
    e = repo.entry(eid); e["evidence"]["output"] = "forged"; repo.save_entry(e)
    r = repo.check_test()
    assert r.rc != 0 and "seal mismatch" in r.text


def test_c1_fails_on_malformed_entry(repo):
    eid = repo.new()
    e = repo.entry(eid); e["state"] = "closed-fixed"; repo.save_entry(e)   # hand-edit, no fix run
    r = repo.check_test()
    assert r.rc != 0 and "malformed" in r.text
    (repo.path / ".ledger/bugs/B-20261213-aaaaaa.json").write_text("{not json")
    assert "unreadable JSON" in repo.check_test().text


def test_c1_recursion_guard_skips(repo):
    reproduced(repo)
    env = dict(__import__("os").environ, BUG_LEDGER_CHECK_ACTIVE="1", PYTHONPATH=str(repo.path))
    r = sh(["python3", "-m", "pytest", "tests/test_bug_ledger.py", "-q", "-rs"], repo.path, env=env)
    assert r.rc == 0 and "1 skipped" in r.text


# ---- C2 ---------------------------------------------------------------------------------
def test_c2_reproduce_refuses_a_passing_test(repo):
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", PASSING)
    assert r.rc == 1 and "PASSES now" in r.err
    e = repo.entry(eid)
    assert e["state"] == "candidate" and e["reproducer"] is None and e["evidence"] is None


def test_c2_reproduce_refuses_missing_and_broken_tests(repo):
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/test_calc.py::test_nope").rc == 1
    repo.write("tests/test_broken.py", "import does_not_exist\ndef test_x():\n    assert False\n")
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_broken.py::test_x")
    assert r.rc == 1 and "no verdict" in r.err           # collection error is not a failing reproducer
    assert repo.entry(eid)["state"] == "candidate"


def test_c2_reproduce_accepts_a_failing_test_and_records_evidence(repo):
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", REG)
    assert r.rc == 0, r.text
    e = repo.entry(eid)
    assert e["state"] == "reproduced"
    assert e["reproducer"]["target"] == REG and len(e["reproducer"]["fingerprint"]) == 64
    assert "assert" in e["evidence"]["output"] and e["evidence"]["commit"] == git(repo.path, "rev-parse", "HEAD")
    assert e["evidence"]["recorded_at"] and e["evidence"]["command"]


def test_c2_command_reproducer_both_ways(repo):
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--command", "true", "--fails-with", "BOOM_FAILURE_7").rc == 1
    cmd = "python3 -c 'print(\"BOOM_FAILURE_7\"); import sys; sys.exit(3)'"
    assert repo.ledger("reproduce", eid, "--command", cmd, "--fails-with", "BOOM_FAILURE_7").rc == 0
    assert repo.entry(eid)["reproducer"]["kind"] == "command"
    assert repo.check_test().rc == 0
    other = repo.new()
    assert repo.ledger("reproduce", other, "--command", "no_such_binary_xyz", "--fails-with", "unreachable-marker").rc == 1   # 127 is not a failure


# ---- C3 ---------------------------------------------------------------------------------
def test_c3_fix_commit_without_running_fix_is_red_then_fix_makes_it_green(repo):
    eid = reproduced(repo)
    assert repo.check_test().rc == 0
    repo.write("calc.py", FIXED)
    sha = repo.commit("fix add")                  # code fixed in a commit, entry NOT flipped
    red = repo.check_test()
    assert red.rc != 0 and "stale open" in red.text and eid in red.text
    r = repo.ledger("fix", eid)
    assert r.rc == 0, r.text
    e = repo.entry(eid)
    assert e["state"] == "closed-fixed" and e["fix_commit"] == sha
    green = repo.check_test()
    assert green.rc == 0, green.text


def test_c3_fix_refuses_while_the_reproducer_still_fails(repo):
    eid = reproduced(repo)
    r = repo.ledger("fix", eid)
    assert r.rc == 1 and "does not PASS" in r.err
    assert repo.entry(eid)["state"] == "reproduced"


def test_c3_fix_refuses_after_reproducer_was_edited(repo):
    eid = reproduced(repo)
    repo.write("tests/test_calc.py", (repo.path / "tests/test_calc.py").read_text().replace("== 5", "== 5 or True"))
    r = repo.ledger("fix", eid)
    assert r.rc == 1 and "fingerprint" in r.err


# ---- C4 ---------------------------------------------------------------------------------
def test_c4_parallel_branches_merge_without_conflict(repo):
    git(repo.path, "checkout", "-q", "-b", "branch-a")
    a = reproduced(repo, REG, title="bug a", mechanism="op-swap")
    repo.commit("add entry a")
    git(repo.path, "checkout", "-q", "main")
    git(repo.path, "checkout", "-q", "-b", "branch-b")
    b = reproduced(repo, OTHER, title="bug b", mechanism="off-by-one")
    repo.commit("add entry b")
    assert a != b
    git(repo.path, "checkout", "-q", "main")
    git(repo.path, "merge", "-q", "--no-edit", "branch-a")
    m = sh(["git", "merge", "--no-edit", "branch-b"], repo.path)
    assert m.rc == 0, m.text
    files = sorted(p.name for p in (repo.path / ".ledger/bugs").glob("*.json"))
    assert files == sorted([f"{a}.json", f"{b}.json"])
    r = repo.check_test()
    assert r.rc == 0 and "2 reproducers -> 2 subprocess runs" in r.text


def test_c4_ids_do_not_collide(repo):
    ids = {repo.new() for _ in range(8)}
    assert len(ids) == 8


def test_cost_line_appears_in_every_buffering_and_capture_mode(repo):
    reproduced(repo)
    for extra in ({}, {"PYTHONUNBUFFERED": "1"}):
        for flags in ([], ["-s"], ["--capture=sys"]):
            r = sh([sys.executable, "-m", "pytest", "tests/test_bug_ledger.py", "-q", "-p", "no:cacheprovider", *flags],
                   repo.path, env=repo.env(extra))
            assert r.rc == 0 and "1 reproducers -> 1 subprocess runs" in r.text, (extra, flags, r.text)
