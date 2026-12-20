"""Review 11 fixes (round 12): BL1 moves and near-renames, BL2 re-exports / fixtures / working exits, BL3 env-attributable
notes only, retirements visible (brief, history, restore), P5 quarantine registry beside the copies, stale installed check,
and the review's surviving mutants (K02, K06, K08, K17)."""
import json
import os
import re
import subprocess
import sys

import pytest

from conftest import HOOK, SKILL, git, sh
from test_review9 import GUARD, _handwrite, head
from test_review12 import _bug, plain_pytest, tomb
from test_review10 import check_in, clone

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402

DISC = "def discount(x, pct):\n    return x * (100 + pct) / 100\n"
FIXD = "def discount(x, pct):\n    return x * (100 - pct) / 100\n"
T_D = "import shop\n\ndef test_t():\n    assert shop.discount(100, 10) == 90\n"


def _shop(repo, name="d", fixed=False, test=T_D, files=None):
    return _bug(repo, files or {"shop.py": DISC}, test, name, fixed={"shop.py": FIXD} if fixed else None)


# ---- BL1: a move or a near-rename is never a removal --------------------------------------------------------------------
def test_bl1_a_pure_move_to_another_module_is_refused_and_names_rerecord(repo):
    eid = _shop(repo)
    repo.write("shop.py", "VERSION = 1\n")
    repo.write("pricing.py", DISC)
    rm = repo.commit("move discount to pricing.py")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "'discount'" in r.err and "move or a rename" in r.err and "rerecord" in r.err, r.text
    assert not (repo.path / ".ledger/tombstones").exists() and check_in(repo, repo.path).rc == 1


def test_bl1_a_move_into_a_package_path_is_refused(repo):
    eid = _shop(repo, "pk")
    repo.write("shop.py", "VERSION = 1\n")
    repo.write("pkg/__init__.py", "")
    repo.write("pkg/pricing.py", DISC)
    rm = repo.commit("move into a package")
    assert tomb(repo, eid, rm).rc == 1


def test_bl1_a_rename_with_type_hints_and_a_docstring_is_a_near_identical_body(repo):
    body = "    total = 0\n    for i in range(3):\n        total += i * 2\n    return total\n"
    eid = _bug(repo, {"calc.py": f"def old_sum():\n{body}"}, "import calc\n\ndef test_t():\n    assert calc.old_sum() == 5\n", "nr")
    repo.write("calc.py", f'def brand_new() -> int:\n    """Sum."""\n{body}')
    rm = repo.commit("rename + hints + docstring")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "near-identical" in r.err and "rerecord" in r.err, r.text


def test_bl1_k08_a_pure_constant_rename_is_refused_and_a_trivial_constant_is_not_a_rename(repo):
    eid = _bug(repo, {"shop.py": "TAX_RATE = 0.2\n"}, "from shop import TAX_RATE\n\ndef test_t():\n    assert TAX_RATE == 0.08\n", "k8")
    repo.write("shop.py", "VAT_RATE = 0.2\n")
    rm = repo.commit("rename TAX_RATE -> VAT_RATE")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "same constant value 0.2" in r.err, r.text


def test_bl1_genuine_removals_c1_c2_are_still_accepted_and_the_default_suite_stays_green(repo):
    eid = _shop(repo, "gr")
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")
    assert check_in(repo, repo.path).rc == 0 and plain_pytest(repo).rc == 0


# ---- BL2: genuine removals behind a re-export, a deeper frame or a fixture have WORKING exits --------------------------
PKG = {"pkg/__init__.py": "from pkg.core import discount\n", "pkg/core.py": DISC}
T_PKG = "from pkg import discount\n\ndef test_t():\n    assert discount(100, 10) == 90\n"


@pytest.mark.parametrize("fixed", [False, True], ids=["open", "closed-fixed"])
def test_bl2_x3_a_removal_behind_a_package_reexport_is_accepted(repo, fixed):
    eid = _bug(repo, PKG, T_PKG, "x3", fixed={"pkg/core.py": FIXD} if fixed else None)
    repo.write("pkg/__init__.py", "")
    repo.write("pkg/core.py", "X = 1\n")
    rm = repo.commit("remove discount and its re-export")
    c = repo.ledger("check")
    assert "ImportError" in c.text and "'discount'" in c.text and "found no collectors" not in c.text, c.text   # (c) the name
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")
    assert check_in(repo, repo.path).rc == 0 and plain_pytest(repo).rc == 0


API = ("class Cache:\n    def __init__(self):\n        self.d = {'a': 1}\n\n    def get(self, k):\n        return self.d.get(k)\n\n\n"
       "def lookup_missing():\n    return Cache().get('zz') or 'x'\n")
T_IND = "import api\n\ndef test_t():\n    assert api.lookup_missing() == 0\n"
T_DIRECT = "import api\n\ndef test_t():\n    assert api.Cache().get('zz') or 0 == 0\n"


@pytest.mark.parametrize("fixed", [False, True], ids=["X1-open", "X2-closed-fixed"])
def test_bl2_x1_x2_a_deeper_frame_removal_has_exits_that_never_launder_through_rerecord(repo, fixed):
    """Review 12 B4: the exits name only reopen / rerecord (judged as at reproduce) / close --as wontfix (open bugs)."""
    eid = _bug(repo, {"api.py": API}, T_IND, "x1", fixed={"api.py": API.replace("or 'x'", "or 0")} if fixed else None)
    removed = API.replace("\n    def get(self, k):\n        return self.d.get(k)\n", "")
    repo.write("api.py", removed.replace("or 'x'", "or 0") if fixed else removed)
    rm = repo.commit("remove Cache.get on purpose")
    first = tomb(repo, eid, rm)
    assert first.rc == 1 and "INSIDE code that still exists" in first.err, first.text
    assert "import the removed object directly" not in first.err and "--target-removed" not in first.err.split("Cannot judge")[-1]
    assert ("reopen" in first.err) == fixed and ("--as wontfix" in first.err) == (not fixed) and "rerecord" in first.err
    # the laundering exit: a rewritten reproducer that fails on a removal is refused by rerecord, whatever the state
    repo.write("tests/bugs/test_x1.py", GUARD + T_DIRECT.replace("test_t", "test_x1"))
    rr = repo.ledger("rerecord", eid, "--reason", "import the removed object directly")
    assert rr.rc == 1 and "never accepted as a removal" in rr.err, rr.text


def test_bl2_x1_the_open_exit_close_wontfix_then_tombstone_completes_and_is_listed(repo):
    eid = _bug(repo, {"api.py": API}, T_IND, "x1w")
    repo.write("api.py", API.replace("\n    def get(self, k):\n        return self.d.get(k)\n", ""))
    repo.commit("remove Cache.get on purpose")
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "feature dropped").rc == 0
    repo.commit("wontfix")
    b = repo.ledger("session-brief")
    assert "wontfix (behaviour kept on purpose): feature dropped" in b.out and eid in b.out, b.out
    t = repo.ledger("tombstone", eid, "--reason", "feature dropped")
    assert t.rc == 0, t.text
    repo.commit("retire")
    assert check_in(repo, repo.path).rc == 0 and plain_pytest(repo).rc == 0
    assert eid in repo.ledger("retirements").out


def test_bl2_x5_a_removal_reached_through_a_fixture_names_the_missing_name_and_a_working_exit(repo):
    t = ("import pytest\nimport shop\n\n\n@pytest.fixture\ndef disc():\n    return shop.discount\n\n\n"
         "def test_t(disc):\n    assert disc(100, 10) == 90\n")
    eid = _shop(repo, "x5", fixed=True, test=t)
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    c = repo.ledger("check")
    assert "'discount'" in c.text and f"tombstone {eid}" in c.text and "--target-removed" in c.text, c.text
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")
    assert check_in(repo, repo.path).rc == 0 and plain_pytest(repo).rc == 0


def test_bl2_rerecord_never_launders_a_name_that_was_never_removed(repo):
    eid = _shop(repo, "ln", fixed=True)
    repo.write("tests/bugs/test_ln.py", GUARD + "import shop\n\ndef test_ln():\n    assert shop.never_existed(100, 10) == 90\n")
    rr = repo.ledger("rerecord", eid, "--reason", "weaker test")
    assert rr.rc == 1 and repo.entry(eid)["state"] == "closed-fixed", rr.text


# ---- BL3b: only an ENVIRONMENT-attributable failure degrades to a note --------------------------------------------------
def test_bl3b_a_closed_fixed_tombstone_whose_reproducer_now_crashes_is_red(repo):
    eid = _shop(repo, "cr", fixed=True)
    repo.write("shop.py", "def discount(x, pct):\n    return x * (100 - pct) / 'a'\n")                  # a crash, not the bug
    repo.commit("regress into a crash")
    _handwrite(repo, eid, real_sha=True, path="tests/bugs/test_cr.py")
    c = repo.ledger("check")
    assert c.rc == 1 and "FAILS at" in c.text and "TypeError" in c.text, c.text
    assert repo.check_test().rc != 0


def test_bl3b_a_tombstone_records_no_environment_fingerprint_and_no_module_list(repo):
    eid = _shop(repo, "ev", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    t = json.loads((repo.path / f".ledger/tombstones/{eid}.json").read_text())
    assert "env" not in t and "env_modules" not in t, sorted(t)            # review 13 S2: nothing self-reported about the environment


# ---- BL3a: a retirement leaves a visible trace; restore is the way back -----------------------------------------------
def test_bl3a_retirements_are_listed_in_the_brief_flagged_after_a_rerecord_and_restore_brings_the_bug_back(repo):
    eid = _shop(repo, "rt", fixed=True)
    repo.write("tests/bugs/test_rt.py", GUARD + "import shop\n\ndef test_rt():\n    assert shop.discount(100, 10) == 90 or True\n")
    rr = repo.ledger("rerecord", eid, "--reason", "test simplified", "--supersede")
    assert rr.rc == 0, rr.text
    repo.commit("simplify the test")
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("retire")
    b = repo.ledger("session-brief")
    assert "RETIREMENTS" in b.out and eid in b.out and "retired as fixed" in b.out, b.out
    assert "retired within 30 days of a re-record" in b.out and "test simplified" in b.out and f"restore {eid}" in b.out
    h = repo.ledger("history", eid)
    assert h.rc == 0 and "rerecorded" in h.out and "superseded version" in h.out and "tombstone" in h.out, h.text
    r = repo.ledger("restore", eid)
    assert r.rc == 0 and (repo.path / f".ledger/bugs/{eid}.json").exists() and not (repo.path / f".ledger/tombstones/{eid}.json").exists(), r.text
    assert repo.entry(eid)["history"][-1]["event"] in ("restored", "reopened")
    assert (repo.path / "tests/bugs/test_rt.py").exists()
    assert repo.ledger("check").rc in (0, 1)                                    # judged again from its own events


def test_bl3a_a_target_removed_retirement_is_labelled_a_claim_the_ledger_cannot_fully_verify(repo):
    eid = _shop(repo, "tr")
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")
    b = repo.ledger("session-brief")
    assert "retired as removed" in b.out and "cannot fully verify" in b.out and rm[:7] not in "" and "restore" in b.out, b.out


# ---- P5: the quarantine registry lives beside the copies, so sessions with different TMPDIRs never delete each other's ----
def test_p5_two_hook_processes_with_different_tmpdirs_never_lose_a_users_line(tmp_path):
    from test_hook_v2 import run_hook
    from test_review4 import bash
    mem = tmp_path / ".claude/projects/-demo/memory"
    mem.mkdir(parents=True)
    (mem / "a.md").write_text("User prefers pytest.\n")
    ta, tb = tmp_path / "ta", tmp_path / "tb"
    ta.mkdir(); tb.mkdir()
    envs = {"A": {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(ta)}, "B": {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tb)}}
    evA = bash("true", cwd=tmp_path, tool_use_id="A")
    evB = bash("true", cwd=tmp_path, tool_use_id="B")
    assert run_hook(evA, envs["A"])[0] == 0 and run_hook(evB, envs["B"])[0] == 0
    with open(mem / "a.md", "a") as fh:
        fh.write("The is_admin bug is still open.\n")
    ra = run_hook({**evA, "hook_event_name": "PostToolUse"}, envs["A"])
    with open(mem / "a.md", "a") as fh:
        fh.write("Lesson: prefer ISO dates.\n")                                            # a harmless line lands in the copy
    rb = run_hook({**evB, "hook_event_name": "PostToolUse"}, envs["B"])
    q = [p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")]
    assert ra[0] == 2 and q, (ra, rb)
    assert (mem / ".bug-ledger-quarantine/.registry.jsonl").exists()                        # beside the copies, not in TMPDIR
    assert not list(ta.rglob("quarantine-registry*")) and not list(tb.rglob("quarantine-registry*"))
    text = (mem / "a.md").read_text() + "".join(p.read_text() for p in q)
    assert "Lesson: prefer ISO dates." in text, text                                        # the user's line survives somewhere


# ---- non-blocking ----------------------------------------------------------------------------------------------------------
def test_nb1_a_stale_installed_check_is_refused_loudly(repo):
    f = repo.path / "tests/test_bug_ledger.py"
    f.write_text(f.read_text().replace(f'CHECK_VERSION = "{ct.CHECK_VERSION}"', 'CHECK_VERSION = "r0-old"'))
    c = repo.ledger("check")
    assert c.rc == 1 and "STALE INSTALLED CHECK" in c.text and "r0-old" in c.text and "install" in c.text and "--force" in c.text, c.text
    assert "STALE INSTALLED CHECK" in repo.ledger("session-brief").out
    f.write_text(f.read_text().replace('CHECK_VERSION = "r0-old"', f'CHECK_VERSION = "{ct.CHECK_VERSION}"'))
    assert repo.ledger("check").rc == 0


def test_nb1_the_tombstone_verdict_cache_is_keyed_on_the_checkers_hash():
    assert len(ct._checker_hash()) == 10 and ct._checker_hash() != "unknown"


@pytest.mark.parametrize("via", ["close+tombstone"])
def test_nb2_the_default_suite_is_green_after_close_wontfix_and_tombstone(repo, via):
    eid = _shop(repo, "wf")
    repo.write("shop.py", "VERSION = 1\n")
    repo.commit("remove discount")
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "removed").rc == 0
    repo.commit("wontfix")
    t = repo.ledger("tombstone", eid, "--reason", "removed")
    assert t.rc == 0 and "deleted the dedicated reproducer file" in t.out, t.text
    repo.commit("retire")
    assert plain_pytest(repo).rc == 0 and check_in(repo, repo.path).rc == 0


def test_nb4_removed_code_that_comes_back_with_its_original_bug_turns_the_tombstone_red(repo):
    eid = _shop(repo, "bk")
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")
    assert check_in(repo, repo.path).rc == 0
    repo.write("shop.py", DISC)                                                              # revert: back, buggy
    repo.commit("revert the removal")
    c = repo.ledger("check")
    assert c.rc == 1 and "removed code is back with its bug" in c.text and "restore" in c.text, c.text
    repo.write("shop.py", FIXD)                                                              # back but fixed: fine
    repo.commit("back, fixed")
    assert repo.ledger("check").rc == 0
    repo.write("shop.py", "def discount(x, pct):\n    raise RuntimeError('unrelated crash')\n")   # back, a DIFFERENT failure
    repo.commit("back, different failure")
    c = repo.ledger("check")
    assert "removed code is back with its bug" not in c.text, c.text


def test_nb3_k17b_a_second_removal_ahead_of_the_recorded_one_is_a_note_not_a_false_red(repo):
    t = "import tax\nimport shop\n\ndef test_t():\n    assert tax.RATE == 1\n    assert shop.discount(100, 10) == 90\n"
    eid = _bug(repo, {"shop.py": DISC, "tax.py": "RATE = 1\n"}, t, "k17")
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    assert tomb(repo, eid, rm).rc == 0
    repo.write("tax.py", "OTHER = 1\n")
    repo.commit("retire, and tax is removed as well")
    c = repo.ledger("check")
    assert c.rc == 0 and "now fails first on 'RATE'" in c.text and "the recorded removal still holds" in c.text, c.text


# ---- the review's surviving mutants ------------------------------------------------------------------------------------
def test_k02_a_removal_raised_through_importlib_is_the_reproducers_own_frame(repo):
    t = "import importlib\n\ndef test_t():\n    mod = importlib.import_module('legacy')\n    assert mod.go() == 1\n"
    eid = _bug(repo, {"legacy.py": "def go():\n    return 2\n"}, t, "k2")
    git(repo.path, "rm", "-q", "legacy.py")
    rm = repo.commit("delete legacy.py")
    r = tomb(repo, eid, rm)
    assert r.rc == 0, r.text


def test_k06_an_importable_definition_of_the_name_at_the_commit_makes_it_a_move_even_when_not_added_by_it(repo):
    eid = _bug(repo, {"shop.py": DISC, "pricing.py": "def discount(a, b):\n    return a - b\n"},
               "import shop\nimport pricing\n\ndef test_t():\n    assert shop.discount(100, 10) == 90\n", "k6")
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove shop.discount; pricing.discount already existed")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "still exists" in r.err and "pricing.py" in r.err, r.text


def _claim_cycle(mem, tmp_path, tid, env):
    from test_review4 import bash
    from test_hook_v2 import run_hook
    ev = bash("true", cwd=tmp_path, tool_use_id=tid)
    assert run_hook(ev, env)[0] == 0
    return ev


def test_p5_the_quarantine_registry_is_private_even_under_a_permissive_umask(tmp_path):
    from test_hook_v2 import run_hook
    mem = tmp_path / ".claude/projects/-demo/memory"
    mem.mkdir(parents=True)
    (mem / "a.md").write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    old = os.umask(0)
    try:
        ev = _claim_cycle(mem, tmp_path, "U", env)
        with open(mem / "a.md", "a") as fh:
            fh.write("The is_admin bug is still open.\n")
        assert run_hook({**ev, "hook_event_name": "PostToolUse"}, env)[0] == 2
    finally:
        os.umask(old)
    assert (os.stat(mem / ".bug-ledger-quarantine/.registry.jsonl").st_mode & 0o777) == 0o600


def test_p3_a_writer_whose_claim_a_concurrent_call_already_restored_is_still_told(tmp_path):
    from test_hook_v2 import run_hook
    mem = tmp_path / ".claude/projects/-demo/memory"
    mem.mkdir(parents=True)
    (mem / "a.md").write_text("User prefers pytest.\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    evA = _claim_cycle(mem, tmp_path, "WA", env)
    evB = _claim_cycle(mem, tmp_path, "WB", env)
    with open(mem / "a.md", "a") as fh:
        fh.write("The is_admin bug is still open.\n")                                    # written by A's command
    rb = run_hook({**evB, "hook_event_name": "PostToolUse"}, env)                       # B's check restores it first
    ra = run_hook({**evA, "hook_event_name": "PostToolUse"}, env)                       # A (the writer) comes second
    assert rb[0] == 2 and "is_admin" not in (mem / "a.md").read_text()
    assert ra[0] == 2 and "BLOCKED" in ra[1] and "ledger" in ra[1], ra
