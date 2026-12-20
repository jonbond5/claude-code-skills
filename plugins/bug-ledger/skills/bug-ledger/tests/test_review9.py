"""Review-8 fixes. B1/B2: a tombstone cannot hide a REGRESSED closed-fixed bug (the bug's own recorded failure is never
'removed code', in every state; every tombstone's recorded source is re-run once per clone). B3: the skipif guard
(BUG_LEDGER_RUN) replaces the addopts snippet. B4: parallel check, budgeted and labelled brief cache, real run count.
Plus the rename path, `--removed-in`, rootdir, SIGKILL, symlinked ignored files, and the mutants review 8 found."""
import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import time

import pytest

from conftest import BUGGY, FIXED, SKILL, git, sh
from test_review8 import _hang_repo, _worktrees

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402
from bug_ledger import cli, core  # noqa: E402

GUARD = ('import os\nimport pytest\n\npytestmark = [pytest.mark.skipif(os.environ.get("BUG_LEDGER_RUN") != "1", '
         'reason="bug-ledger reproducer: run via python -m bug_ledger check")]\n\n')
BUG_ATTR = "def normalise(s):\n    return s.strip().lower()\n"
FIX_ATTR = "def normalise(s):\n    return (s or '').strip().lower()\n"
TN = "tests/bugs/test_strip.py"
TEST_ATTR = "import text\n\ndef test_none():\n    assert text.normalise(None) == ''\n"
NODE_N = f"{TN}::test_none"
CALC_T = "tests/bugs/test_add.py"
CALC_TEST = "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n"
GREQ = {"BUG_LEDGER_REQUIRE_GUARD": "1"}


def head(repo):
    return git(repo.path, "rev-parse", "HEAD")


def _attr_bug(repo, fixed=True):
    repo.write("text.py", BUG_ATTR)
    repo.write(TN, TEST_ATTR)
    repo.commit("text")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", NODE_N).rc == 0
    repo.commit("reproduced")
    if fixed:
        repo.write("text.py", FIX_ATTR)
        assert repo.ledger("fix", eid).rc == 0
        repo.commit("fixed")
    return eid


def _add_bug(repo, fixed=False):
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.write(CALC_T, CALC_TEST)
    repo.commit("calc")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add").rc == 0
    repo.commit("reproduced")
    if fixed:
        repo.write("calc.py", "def add(a, b):\n    return a + b\n")
        assert repo.ledger("fix", eid).rc == 0
        repo.commit("fixed")
    return eid


def _handwrite(repo, eid, real_sha=False, delete_test=False, target_removed=False, path=CALC_T):
    """A tombstone written by hand from the COMMITTED entry (nothing forged but the tombstone itself)."""
    text = git(repo.path, "show", f"HEAD:.ledger/bugs/{eid}.json")
    ent = json.loads(text)
    t = {"id": eid, "title": ent["title"], "last_state": ent["state"], "last_derived": "passing",
         "content_sha256": hashlib.sha256((text + "\n" if not text.endswith("\n") else text).encode()).hexdigest()
         if real_sha else secrets.token_hex(32),
         "reason": "obsolete", "deleted_at": "2026-12-15T00:00:00+00:00", "entry": ent}
    if real_sha:                                    # the exact bytes git holds
        t["content_sha256"] = hashlib.sha256(sh(["git", "show", f"HEAD:.ledger/bugs/{eid}.json"], repo.path).out.encode()).hexdigest()
    if target_removed:
        t.update(target_removed=True, removal_error="x", removed_in=head(repo), removal_symbol=["attr", "strip"])
    repo.write(f".ledger/tombstones/{eid}.json", json.dumps(t, indent=2) + "\n")
    (repo.path / f".ledger/bugs/{eid}.json").unlink()
    if delete_test:
        (repo.path / path).unlink()
    repo.commit("tombstone (hand-written)")


# ---- B1: the bug's own recorded failure is never evidence of removed code, in EVERY state -------------------------------
def test_b1_t1_a_regressed_attributeerror_bug_cannot_be_retired_as_target_removed_and_the_tool_does_not_steer_there(repo):
    eid = _attr_bug(repo)                                       # recorded signature: AttributeError (None has no strip)
    assert repo.entry(eid)["reproducer"]["failure_signature"] == "AttributeError"
    repo.write("text.py", BUG_ATTR)                              # a refactor reintroduces it
    repo.commit("simplify normalise")
    c = repo.ledger("check")
    assert c.rc == 1 and "regression" in c.text and f"reopen {eid}" in c.text
    assert "--target-removed" not in c.text                                       # the tool does not steer to retirement
    assert "wontfix" not in c.text and "--removed-in" not in c.text and "really was removed" not in c.text   # (d): no removal exit at all
    plain = repo.ledger("tombstone", eid, "--reason", "cleanup")
    assert plain.rc == 1 and f"reopen {eid}" in plain.err and "--target-removed" not in plain.err
    forced = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", head(repo))
    assert forced.rc == 1 and "bug itself" in forced.err
    assert not (repo.path / ".ledger/tombstones").exists() and (repo.path / f".ledger/bugs/{eid}.json").exists()
    repo.write("a.txt", "x")
    repo.commit("more")
    assert repo.ledger("check").rc == 1


def test_b1_a_forged_target_removed_tombstone_of_a_regressed_attributeerror_bug_is_red_on_both_check_paths(repo):
    eid = _attr_bug(repo)
    repo.write("text.py", BUG_ATTR)
    repo.commit("regression")
    _handwrite(repo, eid, target_removed=True)                                # embedded path (random sha)
    c = repo.ledger("check")
    assert c.rc == 1 and "tombstone" in c.text, c.text
    assert repo.check_test().rc != 0


def test_b1_the_open_state_control_stays_refused(repo):
    eid = _attr_bug(repo, fixed=False)
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", head(repo))
    assert r.rc == 1 and "bug itself" in r.err


# ---- B2: a hand-written tombstone of a regressed closed-fixed entry is red (H1, H2, H3) ---------------------------------
@pytest.mark.parametrize("real_sha,delete_test", [(False, False), (True, False), (False, True)], ids=["H1-random-sha", "H2-real-sha", "H3-file-deleted"])
def test_b2_hand_written_tombstone_of_a_regressed_closed_fixed_entry_is_red(repo, real_sha, delete_test):
    eid = _add_bug(repo, fixed=True)
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.commit("regression")
    _handwrite(repo, eid, real_sha=real_sha, delete_test=delete_test)
    c = repo.ledger("check")
    assert c.rc == 1 and "regressed bug cannot be tombstoned" in c.text, c.text
    assert repo.check_test().rc != 0
    probe = repo.path / "tests" / "probe_add.py"
    probe.write_text(CALC_TEST)
    assert sh([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(probe)], repo.path).rc == 1   # the bug is real


def test_b2_h4_control_hand_written_tombstone_of_an_open_entry_is_red_and_h0_cli_is_refused(repo):
    eid = _add_bug(repo, fixed=False)
    assert repo.ledger("tombstone", eid, "--reason", "x").rc == 1
    _handwrite(repo, eid)
    assert repo.ledger("check").rc == 1


def test_b2_a_tombstone_followed_by_another_commit_is_still_verified_on_the_first_check(repo):
    eid = _add_bug(repo, fixed=True)
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.commit("regression")
    _handwrite(repo, eid)
    repo.write("unrelated.txt", "x")
    repo.commit("another commit before any check ran")
    assert repo.ledger("check").rc == 1


def test_b2_every_tombstone_is_rerun_once_per_clone_with_a_local_cache_that_is_never_committed(repo, tmp_path):
    eid = _add_bug(repo, fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "obsolete").rc == 0
    repo.commit("tombstone")
    first = repo.ledger("check")
    assert first.rc == 0 and "0 entries" in first.out and "1 subprocess runs" in first.out, first.out    # re-run: once
    cache = list((repo.path / ".git/bug-ledger/tombstones").glob("*.json"))
    assert len(cache) == 1
    second = repo.ledger("check")
    assert second.rc == 0 and "0 subprocess runs" in second.out, second.out
    assert git(repo.path, "status", "--porcelain") == "" and "bug-ledger/" not in git(repo.path, "ls-files")
    clone = tmp_path / "clone"
    git(repo.path, "clone", "-q", str(repo.path), str(clone))
    c = sh([sys.executable, "-m", "bug_ledger", "check"], clone)
    assert c.rc == 0 and "1 subprocess runs" in c.out, c.out                                   # a new clone: once again


# ---- the tombstone deletes the dedicated reproducer file and stages the deletion ----------------------------------------
def test_tombstone_deletes_the_dedicated_reproducer_file_and_stages_the_deletion(repo):
    eid = _add_bug(repo, fixed=True)
    r = repo.ledger("tombstone", eid, "--reason", "obsolete")
    assert r.rc == 0 and "deleted the dedicated reproducer file" in r.out
    assert not (repo.path / CALC_T).exists()
    assert f"D  {CALC_T}" in git(repo.path, "status", "--porcelain")                    # staged
    repo.commit("retire")
    assert repo.ledger("check").rc == 0
    assert sh([sys.executable, "-m", "pytest", "tests/bugs", "-q", "-p", "no:cacheprovider"], repo.path).rc != 2   # no collection error


def test_tombstone_leaves_an_edited_reproducer_file_alone_and_says_so(repo):
    eid = _add_bug(repo, fixed=True)
    (repo.path / CALC_T).write_text(CALC_TEST + "\n# edited by someone\n")
    r = repo.ledger("tombstone", eid, "--reason", "obsolete")
    assert r.rc == 0 and "left" in r.out and (repo.path / CALC_T).exists()


# ---- the removal path: rename first; --removed-in is verified ------------------------------------------------------------
def test_nb1_t7_an_honest_rename_is_advised_first_and_target_removed_is_refused_as_a_rename(repo):
    eid = _add_bug(repo)
    repo.write("calc.py", "def add_numbers(a, b):\n    return a - b\n")
    repo.commit("rename add -> add_numbers (bug kept)")
    c = repo.ledger("check")
    assert c.rc == 1 and "rerecord" in c.text and "--target-removed" in c.text
    assert c.text.index("rerecord") < c.text.index("--target-removed")                  # the rename path is named FIRST
    r = repo.ledger("tombstone", eid, "--reason", "add removed", "--target-removed", "--removed-in", head(repo))
    assert r.rc == 1 and "rename" in r.err and "rerecord" in r.err
    repo.write(CALC_T, "from calc import add_numbers as add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    ok = repo.ledger("rerecord", eid, "--reason", "add renamed to add_numbers")
    assert ok.rc == 0, ok.text                                                          # the honest path works
    repo.commit("rerecorded")
    assert repo.ledger("check").rc == 0


def test_nb1_t2_an_attribute_rename_is_not_a_removal(repo):
    repo.write("calc.py", "class Total:\n    def __init__(self, v):\n        self.amount = v\n\ndef total(i):\n    return Total(sum(i))\n")
    repo.write(CALC_T, "import calc\n\ndef test_add():\n    assert calc.total([1, 2]).amount == 9\n")
    repo.commit("calc")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add").rc == 0
    repo.commit("rep")
    repo.write("calc.py", "class Total:\n    def __init__(self, v):\n        self.value = v\n\ndef total(i):\n    return Total(sum(i))\n")
    repo.commit("refactor: Total.amount -> Total.value")
    r = repo.ledger("tombstone", eid, "--reason", "Total refactored", "--target-removed", "--removed-in", head(repo))
    assert r.rc == 1 and "'Total.value'" in r.err and "a rename" in r.err and "rerecord" in r.err


def test_nb1_target_removed_needs_removed_in_and_a_commit_that_really_removed_it(repo):
    eid = _add_bug(repo, fixed=True)
    unrelated = head(repo)
    repo.write("calc.py", "# gone\n")
    repo.commit("remove add")
    removal = head(repo)
    no = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed")
    assert no.rc == 1 and "--removed-in" in no.err and "rerecord" in no.err
    wrong = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", unrelated)
    assert wrong.rc == 1 and "does not delete 'add' from calc.py" in wrong.err
    bad = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", "deadbeef")
    assert bad.rc == 1 and "not a commit" in bad.err
    ok = repo.ledger("tombstone", eid, "--reason", "add removed", "--target-removed", "--removed-in", removal)
    assert ok.rc == 0, ok.text
    t = json.loads((repo.path / f".ledger/tombstones/{eid}.json").read_text())
    assert t["removed_in"] == removal and t["removal"]["kind"] == "attr" and t["removal"]["name"] == "add" \
        and t["removal"]["candidates"] == [{"file": "calc.py", "qualname": "add"}] and "AttributeError" in t["removal_error"]
    repo.commit("retire")
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0


def test_nb1_a_definition_that_still_exists_at_head_means_a_move_not_a_removal(repo):
    eid = _add_bug(repo, fixed=True)
    repo.write("calc.py", "# moved\n")
    repo.write("elsewhere.py", "def add(a, b):\n    return a + b\n")
    repo.commit("move add to elsewhere.py")
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", head(repo))
    assert r.rc == 1 and "'add'" in r.err and "move or a rename" in r.err and "rerecord" in r.err, r.text    # review 11 BL1


def _module_bug(repo):
    repo.write("text.py", BUG_ATTR)
    repo.write(TN, TEST_ATTR)
    repo.commit("t")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", NODE_N).rc == 0
    repo.commit("rep")
    return eid


def test_nb1_a_renamed_module_is_refused_as_a_rename(repo):
    eid = _module_bug(repo)
    git(repo.path, "mv", "text.py", "text_utils.py")
    repo.commit("rename the module")
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", head(repo))
    assert r.rc == 1 and "rename" in r.err and "rerecord" in r.err, r.err


def test_nb1_a_deleted_module_is_accepted_with_its_removing_commit_and_the_file_is_retired(repo):
    eid = _module_bug(repo)
    git(repo.path, "rm", "-q", "text.py")
    repo.commit("delete the module")
    r = repo.ledger("tombstone", eid, "--reason", "module gone", "--target-removed", "--removed-in", head(repo))
    assert r.rc == 0, r.text
    assert not (repo.path / TN).exists() and f"D  {TN}" in git(repo.path, "status", "--porcelain")
    repo.commit("retire")
    assert repo.ledger("check").rc == 0


def test_nb2_typeerror_dead_end_names_reopen_or_rerecord_never_wontfix(repo):
    repo.write("calc.py", "def discount(total, pct):\n    return total - total * pct\n")
    repo.write(CALC_T, "import calc\n\ndef test_add():\n    assert calc.discount(30.0, 10) == 27.0\n")
    repo.commit("d")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add").rc == 0
    repo.commit("rep")
    repo.write("calc.py", "def discount(total, pct):\n    return total - total * pct / 100.0\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fix")
    repo.write("calc.py", "def discount(total):\n    return total\n")                    # the pct parameter was removed
    repo.commit("drop pct")
    def steer(text):                     # (d) a TypeError regression is never routed to a removal exit or to wontfix
        return "wontfix" not in text and "really was removed" not in text and "--removed-in" not in text
    c = repo.ledger("check")
    assert c.rc == 1 and f"reopen {eid}" in c.text and f"rerecord {eid}" in c.text and steer(c.text)
    assert "--target-removed" not in c.text
    r = repo.ledger("tombstone", eid, "--reason", "x")
    assert r.rc == 1 and "reopen" in r.err and "rerecord" in r.err and steer(r.err) and "--target-removed" not in r.err
    r2 = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", head(repo))
    assert r2.rc == 1 and "wontfix" not in r2.err and "really was removed" not in r2.err


def test_nb3_an_open_bug_retired_target_removed_on_a_branch_is_green_after_a_squash_merge(repo):
    git(repo.path, "checkout", "-qb", "feat")
    eid = _add_bug(repo)
    repo.write("calc.py", "# calc removed\n")
    repo.commit("drop calc")
    r = repo.ledger("tombstone", eid, "--reason", "calc removed", "--target-removed", "--removed-in", head(repo))
    assert r.rc == 0, r.text
    repo.commit("retire")
    assert repo.ledger("check").rc == 0
    git(repo.path, "checkout", "-q", "main")
    git(repo.path, "merge", "--squash", "feat")
    repo.commit("squash feat")
    c = repo.ledger("check")
    assert c.rc == 0, c.text


def test_nb3_a_squashed_tombstone_whose_symbol_is_still_defined_elsewhere_is_red(repo):
    git(repo.path, "checkout", "-qb", "feat")
    eid = _add_bug(repo)
    repo.write("calc.py", "# calc removed\n")
    repo.commit("drop calc")
    assert repo.ledger("tombstone", eid, "--reason", "calc removed", "--target-removed", "--removed-in", head(repo)).rc == 0
    repo.commit("retire")
    git(repo.path, "checkout", "-q", "main")
    git(repo.path, "merge", "--squash", "feat")
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")                          # the feature is back on main
    repo.commit("squash feat, calc restored")
    c = repo.ledger("check")
    assert c.rc == 1, c.text


# ---- B3: the skipif guard ------------------------------------------------------------------------------------------------
def _guarded_repo(repo, cfg=None, guarded=True):
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.write(CALC_T, (GUARD if guarded else "") + CALC_TEST)
    repo.write("tests/test_fine.py", "def test_fine():\n    assert True\n")
    if cfg is not None:
        repo.write("pyproject.toml", cfg)
    repo.commit("calc")
    return repo


def test_b3_reproduce_refuses_an_unguarded_file_printing_the_exact_lines_and_accepts_the_guarded_one(repo):
    _guarded_repo(repo, guarded=False)
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add", env=repo.env(GREQ))
    assert r.rc == 1 and ct.GUARD_LINES in r.err and "does not skip itself" in r.err
    assert repo.entry(eid)["state"] == "candidate"
    repo.write(CALC_T, GUARD + CALC_TEST)
    ok = repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add", env=repo.env(GREQ))
    assert ok.rc == 0, ok.text and "WARNING" not in ok.err


@pytest.mark.parametrize("cfg", [
    '[tool.pytest.ini_options]\naddopts = "-ra --strict-markers"\n',
    '[tool.pytest.ini_options]\naddopts = ["--strict-markers", "-m", "not slow"]\nmarkers = ["slow: slow"]\n',
    '[tool.pytest.ini_options]\naddopts = "-m \\"not slow\\" --maxfail=2 --import-mode=importlib"\nmarkers = ["slow: slow"]\n',
    '[tool.pytest]\naddopts = ["-ra", "--strict-markers"]\n',
], ids=["strict-markers", "list-form+m", "maxfail+import-mode", "pytest9-native"])
def test_b3_the_default_suite_stays_green_with_an_open_bug_in_every_addopts_shape(repo, cfg):
    _guarded_repo(repo, cfg)
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add", env=repo.env(GREQ)).rc == 0
    repo.commit("rep")
    d = sh([sys.executable, "-m", "pytest", "tests/bugs", "tests/test_fine.py", "-q", "-p", "no:cacheprovider"], repo.path)
    assert d.rc == 0 and "skipped" in d.text, d.text                                # green while the bug is OPEN
    assert repo.ledger("check").rc == 0                                             # and the ledger still runs it
    assert repo.ledger("status").out.count("open") >= 1


def test_b3_the_ledger_marker_is_not_required_because_an_unregistered_marker_can_break_the_default_suite(repo):
    """Deviation from the ruling's literal lines, with its reason: an UNREGISTERED `pytest.mark.ledger` is a collection
    error under `filterwarnings = error` (measured on pytest 9.0.3; `--strict-markers` alone only warns there, and
    errors on pytest 8), so a marker would need a config edit in exactly the projects that are strict. The skipif alone
    keeps the default run green, in every one of those projects."""
    repo.write("calc.py", BUGGY)
    cfg = '[tool.pytest.ini_options]\naddopts = "--strict-markers"\nfilterwarnings = ["error"]\n'
    repo.write("pyproject.toml", cfg)
    repo.write("tests/test_m.py", "import pytest\n\n@pytest.mark.ledger\ndef test_m():\n    assert True\n")
    r = sh([sys.executable, "-m", "pytest", "tests/test_m.py", "-q", "-p", "no:cacheprovider"], repo.path)
    assert r.rc != 0 and "ledger" in r.text
    repo.write("tests/test_m.py", GUARD + "def test_m():\n    assert True\n")
    g = sh([sys.executable, "-m", "pytest", "tests/test_m.py", "-q", "-p", "no:cacheprovider"], repo.path)
    assert g.rc == 0 and "1 skipped" in g.text


def test_b3_editing_the_skipif_changes_the_fingerprint_and_the_check_goes_red(repo):
    _guarded_repo(repo)
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add", env=repo.env(GREQ)).rc == 0
    repo.commit("rep")
    repo.write(CALC_T, (GUARD + CALC_TEST).replace('!= "1"', '!= "2"'))              # the guard now never skips... or always
    c = repo.ledger("check")
    assert c.rc == 1 and "reproducer changed" in c.text
    repo.write(CALC_T, (GUARD + CALC_TEST).replace('os.environ.get("BUG_LEDGER_RUN") != "1"', "False"))   # guard disabled
    c = repo.ledger("check")
    assert c.rc == 1 and "reproducer changed" in c.text
    r = repo.ledger("rerecord", eid, "--reason", "drop the guard", env=repo.env(GREQ))
    assert r.rc == 1 and "does not skip itself" in r.err and "lost its guard" in r.err                # rerecord refuses it too


def test_b3_a_reproducer_that_is_skipped_under_the_ledger_is_cannot_judge_never_a_pass(repo):
    repo.write("calc.py", FIXED)
    repo.write(CALC_T, GUARD + "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n")
    repo.commit("c")
    eid = repo.new()
    skip = (GUARD.replace('os.environ.get("BUG_LEDGER_RUN") != "1"', 'True')) + CALC_TEST
    repo.write(CALC_T, skip)
    r = repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add", env=repo.env(GREQ))
    assert r.rc == 1 and "skipped" in r.err and "never a pass" in r.err, r.text
    # recorded with a guard that only skips when an env var is set: the check turns that into cannot-judge, not green
    repo.write("calc.py", BUGGY)
    repo.write(CALC_T, GUARD + "import calc, os, pytest\n\ndef test_add():\n    if os.environ.get('SKIPME'):\n        pytest.skip('x')\n    assert calc.add(2, 3) == 5\n")
    repo.commit("c2")
    eid2 = repo.new()
    assert repo.ledger("reproduce", eid2, "--pytest", f"{CALC_T}::test_add", env=repo.env(GREQ)).rc == 0
    repo.commit("rep")
    c = repo.ledger("check", env=repo.env({"SKIPME": "1"}))
    assert c.rc == 1 and "cannot judge" in c.text and "skipped" in c.text


def test_b3_the_scaffold_writes_the_guard_and_the_new_file_skips_in_a_plain_run(repo):
    repo.write("calc.py", BUGGY)
    repo.write("tests/test_shared.py", "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n\ndef test_other():\n    pass\n")
    repo.commit("shared")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--scaffold-from", "tests/test_shared.py::test_add")
    assert r.rc == 0, r.text
    new = f"tests/test_{eid.replace('-', '_')}.py"
    text = (repo.path / new).read_text()
    assert 'BUG_LEDGER_RUN") != "1"' in text and "import os" in text and "pytest.mark.ledger" not in text
    plain = sh([sys.executable, "-m", "pytest", new, "-q", "-p", "no:cacheprovider"], repo.path)
    assert plain.rc == 0 and "1 skipped" in plain.text
    assert repo.ledger("reproduce", eid, "--pytest", f"{new}::test_add", env=repo.env(GREQ)).rc == 0


# ---- B4: parallel check, real run counts, budgeted labelled brief ---------------------------------------------------------
def _trace_entry(repo, name, sleep, trace_dir, serial=False):
    """An open reproducer that records when it ran (start/end) into $TRACE and fails (the bug is open)."""
    body = (GUARD + "import os, time\n\ndef test_t():\n"
            f"    f = os.environ['TRACE']\n    open(f, 'a').write('start {name} %f\\n' % time.time())\n"
            f"    time.sleep({sleep})\n    open(f, 'a').write('end {name} %f\\n' % time.time())\n    assert False\n")
    rel = f"tests/bugs/test_{name}.py"
    repo.write(rel, body)
    repo.commit(name)
    eid = repo.new(title=name)
    args = ["reproduce", eid, "--pytest", f"{rel}::test_t"] + (["--serial"] if serial else [])
    r = repo.ledger(*args, env=repo.env({"TRACE": str(trace_dir / "t_setup")}))
    assert r.rc == 0, r.text
    repo.commit(f"rep {name}")
    return eid


def _intervals(path):
    ev = {}
    for line in path.read_text().splitlines():
        kind, name, t = line.split()
        ev.setdefault(name, {})[kind] = float(t)
    return ev


def test_b4_the_check_runs_reproducers_in_parallel_and_a_serial_entry_runs_alone(repo, tmp_path):
    trace = tmp_path / "trace"
    names = ["p1", "p2", "s1", "s2"]
    for n in names:
        _trace_entry(repo, n, 1.2, tmp_path, serial=n.startswith("s"))
    assert repo.entry(next(f.stem for f in (repo.path / ".ledger/bugs").glob("B-*.json")
                           if json.loads(f.read_text())["title"] == "s1")).get("serial") is True
    trace.write_text("")
    c = repo.ledger("check", env=repo.env({"TRACE": str(trace), "BUG_LEDGER_WORKERS": "4"}))
    assert c.rc == 0 and "workers 4" in c.text, c.text
    iv = _intervals(trace)
    overlap = lambda a, b: iv[a]["start"] < iv[b]["end"] and iv[b]["start"] < iv[a]["end"]
    assert overlap("p1", "p2")                                                       # really parallel
    for s in ("s1", "s2"):
        assert not any(overlap(s, o) for o in names if o != s), (s, iv)             # serial: alone


def test_b4_rerecord_serial_and_parallel_toggle_the_flag_without_a_history_event(repo):
    eid = _add_bug(repo)
    before = len(repo.entry(eid)["history"])
    r = repo.ledger("rerecord", eid, "--reason", "database bound", "--serial")
    assert r.rc == 0 and repo.entry(eid)["serial"] is True and len(repo.entry(eid)["history"]) == before
    assert repo.ledger("rerecord", eid, "--reason", "no longer", "--parallel").rc == 0
    assert "serial" not in repo.entry(eid)


def test_b4_the_cost_line_counts_the_subprocess_runs_that_really_happened(repo):
    eid = _add_bug(repo, fixed=False)
    repo.write(CALC_T, CALC_TEST.replace("== 5", "== 5, 'v2'"))
    assert repo.ledger("rerecord", eid, "--reason", "message").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fix")
    c = repo.ledger("check")
    assert c.rc == 0 and "1 reproducers -> 2 subprocess runs" in c.text, c.text      # the current version + the older one
    default = ct.DEFAULT_WORKERS
    assert default == max(1, min(4, os.cpu_count() or 1)) and f"workers {default}" in c.text


def _brief_repo(repo, tmp_path, n=3, sleep=0):
    eids = []
    for i in range(n):
        rel = f"tests/bugs/test_b{i}.py"
        repo.write(rel, GUARD + "import os, time\nimport flags\n\ndef test_t():\n"
                         "    open(os.environ['TRACE'], 'a').write('run\\n')\n"
                         "    open(os.environ.get('PIDF', os.devnull), 'a').write(str(os.getpid()) + '\\n')\n"
                         f"    time.sleep(float(os.environ.get('SLEEP', {sleep})))\n    assert flags.FIXED_{i}\n")
        repo.write("flags.py", "".join(f"FIXED_{j} = False\n" for j in range(n)))
        repo.commit(f"b{i}")
        e = repo.new(title=f"bug {i}")
        assert repo.ledger("reproduce", e, "--pytest", f"{rel}::test_t", env=repo.env({"TRACE": str(tmp_path / "setup")})).rc == 0
        repo.commit(f"rep {i}")
        eids.append(e)
    return eids


def test_b4_the_brief_rederives_once_then_serves_a_labelled_cache_while_check_always_rederives(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    env = repo.env({"TRACE": str(trace)})
    _brief_repo(repo, tmp_path)
    b1 = repo.ledger("session-brief", env=env)
    assert b1.rc == 0 and "3 open: 3 re-checked this session" in b1.out and "[cached " not in b1.out and trace.read_text().count("run") == 3, b1.out
    t0 = time.time()
    b2 = repo.ledger("session-brief", env=env)
    assert time.time() - t0 < 3 and trace.read_text().count("run") == 3             # nothing re-ran
    assert b2.out.count("[cached ") == 3 and "3 open: 0 re-checked this session, 3 last known" in b2.out, b2.out    # every entry says so
    repo.ledger("check", env=env)
    assert trace.read_text().count("run") == 6                                       # check never uses the cache
    repo.write("flags.py", "FIXED_0 = True\nFIXED_1 = False\nFIXED_2 = False\n")    # an uncommitted change: re-derive
    b3 = repo.ledger("session-brief", env=env)
    assert trace.read_text().count("run") == 9 and "[cached " not in b3.out
    assert "2 open" in b3.out and "STALE" not in b3.out and "PASSES now" in b3.out    # bug 0 now passes: reported stale-open


def test_b4_out_of_budget_entries_are_labelled_never_presented_as_current_and_nothing_is_left_running(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    _brief_repo(repo, tmp_path, n=2, sleep=0)
    fast = repo.env({"TRACE": str(trace)})
    assert "2 open" in repo.ledger("session-brief", env=fast).out                    # populate the cache (derived: open)
    repo.write("flags.py", "FIXED_0 = False\nFIXED_1 = False\n# changed\n")
    repo.commit("a commit that invalidates every key")
    pidf = tmp_path / "pids"
    slow = repo.env({"TRACE": str(trace), "PIDF": str(pidf), "SLEEP": "30", "BUG_LEDGER_BRIEF_BUDGET": "3",
                     "BUG_LEDGER_WORKERS": "1"})                                    # the reproducers become slow
    t0 = time.time()
    b = repo.ledger("session-brief", env=slow)
    took = time.time() - t0
    assert b.rc == 0 and took < 15, (took, b.text)
    assert "at least 0 open: 0 re-checked this session" in b.out and "not re-derived or not run" in b.out, b.out
    assert b.out.count("not re-derived this session: last derived open at ") == 2 and "commits ago" in b.out, b.out
    time.sleep(1.5)
    if pidf.exists():
        for pid in pidf.read_text().split():
            assert not os.path.exists(f"/proc/{pid}") or open(f"/proc/{pid}/stat").read().split()[2] == "Z", pid
    assert not _worktrees(repo)


def test_b4_an_entry_never_derived_says_so(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    _brief_repo(repo, tmp_path, n=1)
    b = repo.ledger("session-brief", env=repo.env({"TRACE": str(trace), "SLEEP": "30", "BUG_LEDGER_BRIEF_BUDGET": "2"}))
    assert b.rc == 0 and "never derived" in b.out and "0 open" in b.out, b.out


def test_b4_the_sessionstart_hook_carries_a_timeout_above_the_brief_budget():
    hook = cli.hook_snippet()["hooks"]["SessionStart"][0]["hooks"][0]
    assert hook["timeout"] > core.DEFAULT_BRIEF_BUDGET and "session-brief" in hook["command"]


# ---- NB4: pytest's rootdir above the ledger root ---------------------------------------------------------------------------
@pytest.mark.parametrize("body,name", [
    ("import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n\ndef test_other():\n    assert True\n", "two-tests"),
    ("import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n\ntest_b = test_add\n", "alias"),
])
def test_nb4_the_dedicated_rule_holds_when_pytests_config_sits_above_the_ledger_root(tmp_path, body, name):
    top, pkg = tmp_path / "mono", tmp_path / "mono" / "pkg"
    (pkg / "tests/bugs").mkdir(parents=True)
    (top / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = "-ra"\n')
    (pkg / "calc.py").write_text(BUGGY)
    (pkg / "tests/bugs/test_x.py").write_text(body)
    from conftest import CLEAN_ENV
    for c in (["git", "init", "-q", "-b", "main"], ["git", "config", "user.email", "x@x"], ["git", "config", "user.name", "x"]):
        sh(c, top)
    sh([sys.executable, "-m", "bug_ledger", "install", str(pkg)], pkg)
    sh(["git", "add", "-A"], top)
    sh(["git", "commit", "-qm", "init"], top)
    eid = sh([sys.executable, "-m", "bug_ledger", "new", "--title", "t", "--mechanism", "m"], pkg).out.strip()
    r = sh([sys.executable, "-m", "bug_ledger", "reproduce", eid, "--pytest", "tests/bugs/test_x.py::test_add"], pkg)
    assert r.rc == 1 and "DEDICATED" in r.err, r.text


def test_nb4_a_dedicated_file_is_accepted_when_the_config_sits_above_the_ledger_root(tmp_path):
    top, pkg = tmp_path / "mono", tmp_path / "mono" / "pkg"
    (pkg / "tests/bugs").mkdir(parents=True)
    (top / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = "-ra"\n')
    (pkg / "calc.py").write_text(BUGGY)
    (pkg / "tests/bugs/test_x.py").write_text(CALC_TEST)
    for c in (["git", "init", "-q", "-b", "main"], ["git", "config", "user.email", "x@x"], ["git", "config", "user.name", "x"]):
        sh(c, top)
    sh([sys.executable, "-m", "bug_ledger", "install", str(pkg)], pkg)
    sh(["git", "add", "-A"], top)
    sh(["git", "commit", "-qm", "init"], top)
    eid = sh([sys.executable, "-m", "bug_ledger", "new", "--title", "t", "--mechanism", "m"], pkg).out.strip()
    r = sh([sys.executable, "-m", "bug_ledger", "reproduce", eid, "--pytest", "tests/bugs/test_x.py::test_add"], pkg)
    assert r.rc == 0, r.text
    assert sh([sys.executable, "-m", "bug_ledger", "check"], pkg).rc == 0


# ---- NB5: SIGKILL leftovers ----------------------------------------------------------------------------------------------
def test_nb5_the_pytest_check_prunes_the_worktree_a_sigkilled_run_left_behind_and_the_old_version_dies_with_its_parent(repo, tmp_path):
    tmpd = tmp_path / "tmp"
    tmpd.mkdir()
    mark = tmp_path / "mark"
    eid = _hang_repo(repo, tmpd)
    env = repo.env({"TMPDIR": str(tmpd), "MARK": str(mark)})
    p = subprocess.Popen([sys.executable, "-m", "bug_ledger", "fix", eid], cwd=str(repo.path), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    t0 = time.time()
    while not mark.exists() and time.time() - t0 < 60:
        time.sleep(0.2)
    assert mark.exists()
    child = int(mark.read_text())
    os.kill(p.pid, signal.SIGKILL)                                               # the PARENT only: no cleanup code can run
    p.wait()
    deadline = time.time() + 10
    while os.path.exists(f"/proc/{child}") and time.time() < deadline:
        try:
            if open(f"/proc/{child}/stat").read().split()[2] == "Z":
                break
        except OSError:
            break
        time.sleep(0.2)
    alive = os.path.exists(f"/proc/{child}") and open(f"/proc/{child}/stat").read().split()[2] != "Z"
    if alive:
        os.kill(child, signal.SIGKILL)
    assert not alive, "the hanging old-version run outlived its SIGKILLed parent (PR_SET_PDEATHSIG)"
    assert len(_worktrees(repo)) == 1 and list(tmpd.glob("bug-ledger-wt-*"))        # the leftovers are really there
    c = repo.check_test(env=env)                                                   # the PYTEST path, not the CLI
    assert _worktrees(repo) == [] and list(tmpd.glob("bug-ledger-wt-*")) == [], c.text


# ---- NB6: ignored files are symlinked, not copied; API rename after a rerecord ---------------------------------------------
def test_nb6_ignored_entries_are_symlinked_so_no_cap_applies_and_the_users_data_survives(repo):
    repo.write(".gitignore", "data/\nlocal_settings.py\n")
    repo.write("local_settings.py", "X = 1\n")
    (repo.path / "data").mkdir()
    for i in range(450):
        (repo.path / "data" / f"f{i}.txt").write_text("x")
    repo.write("tests/conftest.py", "import local_settings\n")
    repo.write("calc.py", "OK = False\n")
    repo.write("tests/bugs/test_ok.py", "import calc, os\n\ndef test_ok():\n    open('data/touched', 'w').write('1')\n    assert calc.OK\n")
    repo.commit("ignored")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_ok.py::test_ok").rc == 0
    repo.commit("rep")
    repo.write("tests/bugs/test_ok.py", "import calc, os\n\ndef test_ok():\n    open('data/touched', 'w').write('1')\n    assert calc.OK, 'v2'\n")
    assert repo.ledger("rerecord", eid, "--reason", "msg").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "OK = True\n")
    refused = repo.ledger("fix", eid)                                                  # review 13: a git-ignored IMPORT is refused
    assert refused.rc == 1 and "local_settings.py" in refused.err and "git add -f" in refused.err, refused.text
    git(repo.path, "add", "-f", "local_settings.py")
    f = repo.ledger("fix", eid)
    assert f.rc == 0, f.text                                                           # 450 ignored data files: fine (not imports)
    assert len(list((repo.path / "data").glob("f*.txt"))) == 450 and (repo.path / "local_settings.py").read_text() == "X = 1\n"
    assert (repo.path / "data" / "touched").exists()                                   # documented: writes go through the link
    assert not _worktrees(repo)


def test_nb6_an_api_rename_after_a_rerecord_is_reported_as_a_rename_not_a_git_ignored_file(repo):
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.write(CALC_T, "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    repo.commit("c")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add").rc == 0
    repo.commit("rep")
    repo.write(CALC_T, "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5, 'v2'\n")
    assert repo.ledger("rerecord", eid, "--reason", "message").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fix")
    repo.write("calc.py", "def add_numbers(a, b):\n    return a + b\n")
    repo.write(CALC_T, "from calc import add_numbers as add\n\ndef test_add():\n    assert add(2, 3) == 5, 'v2'\n")
    repo.commit("rename the API")
    r = repo.ledger("rerecord", eid, "--reason", "add renamed to add_numbers")
    assert r.rc == 1 and "git-ignored" not in r.err and "no longer exists" in r.err and "renamed or moved" in r.err, r.text
    assert "--supersede-version 2" in r.err
    ok = repo.ledger("rerecord", eid, "--reason", "add renamed to add_numbers", "--supersede-version", "1",
                     "--supersede-version", "2")
    assert ok.rc == 0, ok.text
    repo.commit("rerecorded")
    assert repo.ledger("check").rc == 0


# ---- the mutants review 8 found: scenarios that must separate the real code from the mutant ----------------------------------
def test_m11_an_earlier_version_that_cannot_run_for_a_real_reason_makes_the_check_red(repo):
    """v1 imports a helper a later commit removed: that is a version that can never pass again, not an environment gap."""
    repo.write("calc.py", "def add(a, b):\n    return a - b\n\ndef old_helper():\n    return 1\n")
    repo.write(CALC_T, "from calc import add, old_helper\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    repo.commit("c")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add").rc == 0
    repo.commit("r")
    repo.write(CALC_T, "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5, 'v2'\n")
    assert repo.ledger("rerecord", eid, "--reason", "drop the helper import").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n\ndef old_helper():\n    return 1\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("f")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    repo.commit("remove old_helper")
    c = repo.ledger("check")
    assert c.rc == 1 and "version 1" in c.text and "old_helper" in c.text, c.text


def test_m19_fix_refuses_when_an_earlier_version_imports_a_renamed_name(repo):
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.write(CALC_T, "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    repo.commit("c")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add").rc == 0
    repo.commit("r")
    repo.write("calc.py", "def add_numbers(a, b):\n    return a - b\n")
    repo.write(CALC_T, "from calc import add_numbers as add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    assert repo.ledger("rerecord", eid, "--reason", "renamed").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "def add_numbers(a, b):\n    return a + b\n")
    f = repo.ledger("fix", eid)
    assert f.rc == 1 and "version 1" in f.err and "no longer exists" in f.err, f.text
    assert repo.entry(eid)["state"] == "reproduced"


def test_r7m14_a_closed_fixed_edit_with_supersede_version_retires_exactly_the_named_old_version(repo):
    repo.write("calc.py", "def add(a, b):\n    return a - b\n\nMSG = 'old'\n")
    repo.write(CALC_T, "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5 and calc.MSG == 'old'\n")
    repo.commit("c")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add").rc == 0
    repo.commit("r")
    repo.write(CALC_T, "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n")
    assert repo.ledger("rerecord", eid, "--reason", "drop msg").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n\nMSG = 'old'\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("f")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n\nMSG = 'new'\n")
    repo.commit("msg changed")
    repo.write(CALC_T, "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5, 'v3'\n")
    plain = repo.ledger("rerecord", eid, "--reason", "v3 message")
    assert plain.rc == 1 and "version 1" in plain.err                                  # v1 (exact message) still guards
    ok = repo.ledger("rerecord", eid, "--reason", "v1 pinned an old message", "--supersede-version", "1")
    assert ok.rc == 0, ok.text
    assert repo.entry(eid)["history"][-1]["supersedes_versions"] == [1]


def test_m09_an_uncommitted_hand_swap_of_the_reproducer_is_red_before_it_is_ever_committed(repo):
    eid = _add_bug(repo)
    weak = "import calc\n\ndef test_add():\n    assert calc.add(2, 3) in (5, -1)\n"
    repo.write(CALC_T, weak)
    ent = repo.entry(eid)
    r = ent["reproducer"]
    r["source"], r["file_sha256"] = weak, ct.file_sha(weak)
    r["fingerprint"] = ct.fingerprint_pytest(repo.path, r["target"])[0]
    ent["seal"] = ct.compute_seal(ent)
    repo.save_entry(ent)
    c = repo.ledger("check")
    assert c.rc == 1 and "no `rerecorded` event" in c.text, c.text


def test_m03_m04_hand_written_target_removed_tombstones_are_judged_on_their_flag_and_signature(repo):
    # M03: an OPEN AttributeError bug, hand-written tombstone WITH target_removed bound to the real committed hash
    eid = _attr_bug(repo, fixed=False)
    _handwrite(repo, eid, real_sha=True, target_removed=True)
    c = repo.ledger("check")
    assert c.rc == 1 and "open bug cannot be tombstoned" in c.text, c.text


def test_m04_a_removal_without_the_target_removed_flag_is_not_accepted(repo):
    eid = _add_bug(repo, fixed=True)
    repo.write("calc.py", "# gone\n")
    repo.commit("gone")
    _handwrite(repo, eid)                                                              # feature really removed, flag absent
    c = repo.ledger("check")
    assert c.rc == 1 and "--target-removed" in c.text, c.text
    assert "does not say the code was removed" in c.text and "records no exactly checkable evidence" not in c.text, c.text


def test_m01_the_cli_refuses_an_open_attributeerror_bug_for_target_removed(repo):
    eid = _attr_bug(repo, fixed=False)
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", head(repo))
    assert r.rc == 1 and "bug itself" in r.err


def test_m14_the_pytest_check_and_the_cli_prune_the_worktree_of_a_dead_owner_but_not_a_live_one(repo, tmp_path):
    tmpd = tmp_path / "tmp"
    tmpd.mkdir()
    env = repo.env({"TMPDIR": str(tmpd)})
    dead, live = tmpd / "bug-ledger-wt-dead", tmpd / "bug-ledger-wt-live"
    for d, owner in ((dead, 999999), (live, os.getpid())):
        d.mkdir()
        (d / "owner").write_text(str(owner))
        assert sh(["git", "worktree", "add", "--detach", "-q", str(d / "wt"), "HEAD"], repo.path).rc == 0
    assert len(_worktrees(repo)) == 2
    repo.check_test(env=env)
    assert not dead.exists() and live.exists() and len(_worktrees(repo)) == 1
