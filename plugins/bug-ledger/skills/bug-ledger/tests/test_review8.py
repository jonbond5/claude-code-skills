"""Review-7 fixes. B1: a forged or hand-written tombstone cannot hide an OPEN bug (the embedded reproducer is run),
and `tombstone --target-removed` is the sanctioned retirement when the code under test was removed. Plus: version-chain
integrity at check time, per-version supersede, the ledger marker, scaffold fixture plans, worktree cleanup on signals,
pytest-9 config hashing, pytest-collection based dedicated files, the stdin-sed hole, and the mutants review 7 found."""
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time

import pytest

from conftest import BUGGY, FIXED, SKILL, git, sh
from test_hook_v2 import mem, run_hook  # noqa: F401
from test_review4 import bash

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402

DISC = "def discount(total, pct):\n    return total - total * pct\n"
DISC_FIXED = "def discount(total, pct):\n    return total - total * pct / 100.0\n"
T = "tests/bugs/test_disc.py"
DISC_TEST = "import calc\n\ndef test_disc():\n    assert calc.discount(30.0, 10) == 27.0\n"
NODE = f"{T}::test_disc"


def _disc(repo, fixed=True):
    repo.write("calc.py", DISC)
    repo.write(T, DISC_TEST)
    repo.commit("disc")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", NODE).rc == 0
    repo.commit("reproduced")
    if fixed:
        repo.write("calc.py", DISC_FIXED)
        assert repo.ledger("fix", eid).rc == 0
        repo.commit("fixed")
    return eid


def _forge_tombstone(repo, eid, *, fixed=True, target_removed=False, delete_test=False, removal=None, removed_in=None):
    ent = repo.entry(eid)
    if fixed:
        ent["history"].append({"at": "2026-12-14T00:00:00+00:00", "event": "fixed", "from": ent["state"],
                               "to": "closed-fixed", "commit": "0" * 40})
        ent["state"], ent["fix_commit"] = "closed-fixed", "0" * 40
    t = {"id": eid, "title": "t", "last_state": ent["state"], "last_derived": "passing",
         "content_sha256": secrets.token_hex(32), "reason": "feature removed", "deleted_at": "x", "entry": ent}
    if target_removed:
        t.update(target_removed=True, removal_error="AttributeError: forged")
        if removal is not None:
            t.update(removal=removal, removed_in=removed_in)
    repo.write(f".ledger/tombstones/{eid}.json", json.dumps(t, indent=2) + "\n")
    (repo.path / f".ledger/bugs/{eid}.json").unlink()
    if delete_test:
        (repo.path / T).unlink()
    repo.commit("forged tombstone")


# ---- B1: a hand-written tombstone cannot hide an open bug (ts7 F1, F1b, F1d) --------------------------------------------
def test_b1_f1_a_forged_fixed_event_with_a_random_hash_is_red_because_the_embedded_reproducer_still_fails(repo):
    eid = _disc(repo, fixed=False)
    _forge_tombstone(repo, eid)
    c = repo.ledger("check")
    assert c.rc == 1 and "the bug is still open" in c.text and re.search(r"reproducer FAILS at [0-9a-f]{10}\b", c.text)
    assert repo.check_test().rc != 0                                    # also as the target repo's own test
    assert "0 open" not in repo.ledger("session-brief").out or "tombstone" in repo.ledger("check").text


def test_b1_f1b_also_with_the_reproducer_file_deleted_and_f1d_after_a_committed_patch(repo):
    eid = _disc(repo, fixed=False)
    _forge_tombstone(repo, eid, delete_test=True)
    c = repo.ledger("check")
    assert c.rc == 1 and "claims a fix that no committed version" in c.text              # the recorded source is run, not the file


def test_b1_f1d_forged_fixed_after_a_committed_patched_event(repo):
    eid = _disc(repo, fixed=False)
    assert repo.ledger("patch", eid).rc == 0
    repo.commit("patched")
    _forge_tombstone(repo, eid)
    assert repo.ledger("check").rc == 1


def test_b1_controls_an_embedded_entry_that_derives_open_and_the_cli_on_an_open_entry_stay_refused(repo):
    eid = _disc(repo, fixed=False)
    r = repo.ledger("tombstone", eid, "--reason", "x")
    assert r.rc == 1 and "still open" in r.err and "--target-removed" not in r.err      # AssertionError: not removed code
    _forge_tombstone(repo, eid, fixed=False)
    assert repo.ledger("check").rc == 1


def test_b1_a_legitimate_squash_where_the_fix_is_in_the_tombstone_commit_stays_green(repo):
    """ts6 TD: the fix commit and the tombstone commit are squashed into one: the closed-fixed entry was never
    committed on its own, so the embedded reproducer is run at HEAD (the fix is there) and PASSES."""
    eid = _disc(repo, fixed=False)
    repo.write("calc.py", DISC_FIXED)
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fix")
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("tombstone")
    git(repo.path, "reset", "-q", "--soft", "HEAD~2")
    repo.commit("fix + tombstone squashed")
    c = repo.ledger("check")
    assert c.rc == 0, c.text


# ---- B1: the feature-removal walkthrough, CLI alone ---------------------------------------------------------------------
def test_b1_walkthrough_feature_removed_then_retire_the_bug_with_two_ledger_commands(repo):
    eid = _disc(repo)
    repo.write("calc.py", "# discount removed\n")
    rm = repo.commit("remove the discount feature")
    red = repo.ledger("check")
    assert red.rc == 1 and "--target-removed" in red.text and "AttributeError" in red.text   # check and CLI agree
    refused = repo.ledger("tombstone", eid, "--reason", "feature removed")
    assert refused.rc == 1 and "--target-removed" in refused.err and "--removed-in" in refused.err
    assert "the bug is open" not in refused.err
    ok = repo.ledger("tombstone", eid, "--reason", "discount feature removed", "--target-removed", "--removed-in", rm)
    assert ok.rc == 0, ok.text
    t = json.loads((repo.path / f".ledger/tombstones/{eid}.json").read_text())
    assert t["target_removed"] is True and "AttributeError" in t["removal_error"] and "discount" in t["removal_error"]
    repo.commit("remove the discount feature and retire its bug")
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0


def test_b1_walkthrough_the_reproducer_file_is_deleted_with_the_feature(repo):
    eid = _disc(repo)
    repo.write("calc.py", "# discount removed\n")
    (repo.path / T).unlink()
    rm = repo.commit("remove feature and its test")
    red = repo.ledger("check")
    assert red.rc == 1 and "--target-removed" in red.text
    assert repo.ledger("tombstone", eid, "--reason", "feature removed", "--target-removed", "--removed-in", rm).rc == 0
    repo.commit("retire")
    assert repo.ledger("check").rc == 0


def test_b1_an_open_bug_whose_code_was_removed_can_be_retired_and_the_check_revalidates_it(repo):
    eid = _disc(repo, fixed=False)
    repo.write("calc.py", "# discount removed\n")
    rm = repo.commit("remove feature")
    assert repo.ledger("tombstone", eid, "--reason", "feature removed", "--target-removed", "--removed-in", rm).rc == 0
    repo.commit("retire")
    assert repo.ledger("check").rc == 0
    repo.write("calc.py", DISC)                                                         # the feature is back: the bug is open again
    repo.commit("feature restored")
    c = repo.ledger("check")                     # review 11 NB4: judged where it was ADDED, except when removed code is BACK with its bug
    assert c.rc == 1 and "removed code is back with its bug" in c.text, c.text


def test_b1_target_removed_is_refused_while_the_reproducer_passes_or_fails_with_an_assertion(repo):
    eid = _disc(repo)
    head = git(repo.path, "rev-parse", "HEAD")
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", head)
    assert r.rc == 1 and "PASSES" in r.err                                              # the code still exists
    repo.write("calc.py", "def discount(total, pct):\n    return total\n")             # regression: AssertionError
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", head)
    assert r.rc == 1 and ("still open" in r.err or "still there" in r.err or "FAILS" in r.err)


def test_b1_a_forged_target_removed_on_a_feature_that_still_exists_is_red(repo):
    eid = _disc(repo, fixed=False)
    _forge_tombstone(repo, eid, target_removed=True)                                    # reproducer fails with AssertionError
    c = repo.ledger("check")
    assert c.rc == 1 and "bug is still open" in c.text


def test_b1_a_forged_target_removed_where_the_feature_really_is_gone_is_accepted_as_a_retirement(repo):
    eid = _disc(repo, fixed=False)
    repo.write("calc.py", "# gone\n")
    gone = repo.commit("feature gone")
    removal = {"type": "AttributeError", "kind": "attr", "name": "discount", "owner_module": "calc",
               "candidates": [{"file": "calc.py", "qualname": "discount"}]}
    _forge_tombstone(repo, eid, target_removed=True, removal=removal, removed_in=gone)
    c = repo.ledger("check")
    assert c.rc == 0 and "retired as target-removed" in c.text                           # a visible note, not silence


def test_b1_a_hand_written_removal_that_records_no_checkable_evidence_is_red(repo):
    eid = _disc(repo, fixed=False)
    repo.write("calc.py", "# gone\n")
    repo.commit("feature gone")
    _forge_tombstone(repo, eid, target_removed=True)                                     # no `removal`, no removed_in
    c = repo.ledger("check")
    assert c.rc == 1 and "records no exactly checkable evidence" in c.text, c.text


def test_nb3_the_regression_message_names_its_remedy_and_reopen_does_not_talk_about_reverts(repo):
    eid = _disc(repo)
    repo.write("calc.py", "def discount(total, pct):\n    return total\n")
    c = repo.ledger("check")
    assert c.rc == 1 and "(regression)" in c.text and f"reopen {eid}" in c.text and "--target-removed" not in c.text
    r = repo.ledger("reopen", eid)
    assert r.rc == 0 and "revert" not in r.out and "regression is recorded" in r.out


# ---- NB1: the version chain is verified at CHECK time -------------------------------------------------------------------
LOAD_BUGGY = ("def load(rows):\n    out = []\n    for r in rows:\n        if r % 10 == 0:\n            out.append(None)\n"
              "        elif r % 25 == 0:\n            out.append(None)\n        else:\n            out.append(r)\n    return out\n")
LOAD_PARTIAL = LOAD_BUGGY.replace("        if r % 10 == 0:\n            out.append(None)\n        elif r % 25 == 0:",
                                  "        if r % 25 == 0:")
LOAD_GOOD = "def load(rows):\n    return [r for r in rows if r % 10 and r % 25]\n"
LF = "tests/bugs/test_load.py"
LOAD_TEST = ("import calc\n\ndef test_no_null_rows():\n    vals = calc.load(range(1, 101))\n"
             "    assert sum(v is None for v in vals) == 0\n")
LOAD_NODE = f"{LF}::test_no_null_rows"


def _loader(repo):
    repo.write("calc.py", LOAD_BUGGY)
    repo.write(LF, LOAD_TEST)
    repo.commit("loader")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", LOAD_NODE).rc == 0
    repo.commit("reproduced")
    return eid


def _rerecorded(repo, eid):
    repo.write(LF, LOAD_TEST.replace("== 0", "<= 5"))
    r = repo.ledger("rerecord", eid, "--reason", "tolerate a few")
    assert r.rc == 0, r.text


def _hand_close(repo, eid):
    ent = repo.entry(eid)
    head = git(repo.path, "rev-parse", "HEAD")
    ent["history"].append({"at": "2026-12-14T00:00:00+00:00", "event": "fixed", "from": ent["state"], "to": "closed-fixed",
                           "commit": head})
    ent["state"], ent["fix_commit"] = "closed-fixed", head
    repo.save_entry(ent)


@pytest.mark.parametrize("edit", [
    lambda ent: ent["history"][-1]["previous"].__setitem__("file_sha256", ent["reproducer"]["file_sha256"]),       # L1
    lambda ent: ent["history"][-1]["previous"].__setitem__("source", LOAD_TEST.replace("== 0", "<= 5") + "\n"),    # L2
    lambda ent: ent["history"][-1]["previous"].__setitem__("source", None),                                        # L2b
], ids=["L1-sha-field", "L2-source-weakened", "L2b-source-null"])
def test_nb1_a_hand_edited_version_chain_is_red_at_check_time_even_with_a_partial_fix(repo, edit):
    eid = _loader(repo)
    _rerecorded(repo, eid)
    ent = repo.entry(eid)
    edit(ent)
    repo.save_entry(ent)
    repo.write("calc.py", LOAD_PARTIAL)
    fx = repo.ledger("fix", eid)                                           # (may close: the check is what must refuse)
    repo.commit("fix attempt")
    c = repo.ledger("check")
    assert c.rc == 1 and ("edited by hand" in c.text or "no recorded source" in c.text
                          or "no `rerecorded` event" in c.text), (fx.text, c.text)


def test_nb1_l3_a_hand_swapped_reproducer_committed_together_with_the_fix_is_red(repo):
    eid = _loader(repo)
    repo.write(LF, LOAD_TEST.replace("== 0", "<= 5"))
    ent = repo.entry(eid)
    fp, _ = ct.fingerprint_reproducer(repo.path, "pytest", ent["reproducer"]["target"])
    src = (repo.path / LF).read_text()
    ent["reproducer"].update(fingerprint=fp, source=src, file_sha256=ct.file_sha(src))
    ent["seal"] = ct.compute_seal(ent)
    repo.save_entry(ent)
    repo.write("calc.py", LOAD_PARTIAL)
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("swap + fix in one commit")
    c = repo.ledger("check")
    assert c.rc == 1 and "no `rerecorded` event" in c.text


def test_nb1_l4_a_hand_written_fixed_event_after_a_sanctioned_rerecord_is_red_because_version_1_still_fails(repo):
    eid = _loader(repo)
    _rerecorded(repo, eid)
    repo.commit("rerecorded")
    repo.write("calc.py", LOAD_PARTIAL)
    assert repo.ledger("fix", eid).rc == 1                                  # refused: version 1 still fails
    _hand_close(repo, eid)
    repo.commit("hand-written fixed")
    c = repo.ledger("check")
    assert c.rc == 1 and "version 1" in c.text and "still fails" in c.text and f"--supersede-version 1" in c.text


def test_nb1_the_sanctioned_path_stays_green_and_the_check_runs_every_older_version(repo):
    eid = _loader(repo)
    _rerecorded(repo, eid)
    repo.commit("rerecorded")
    repo.write("calc.py", LOAD_GOOD)
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    c = repo.ledger("check")
    assert c.rc == 0, c.text
    assert "1 reproducers -> 2 subprocess runs" in c.out                     # the older version really runs: counted
    assert repo.check_test().rc == 0


# ---- NB2: supersede retires ONLY the named version, and every surface says which ---------------------------------------
def _three_versions(repo):
    eid = _loader(repo)
    repo.write(LF, LOAD_TEST.replace("    vals = calc.load(range(1, 101))\n    assert sum(v is None for v in vals) == 0\n",
                                     "    assert False, 'wip'\n"))
    assert repo.ledger("rerecord", eid, "--reason", "wip placeholder").rc == 0
    repo.write(LF, LOAD_TEST.replace("== 0", "<= 5"))
    assert repo.ledger("rerecord", eid, "--reason", "back to a real assertion, relaxed").rc == 0
    repo.commit("three versions")
    repo.write("calc.py", LOAD_PARTIAL)
    return eid


def test_nb2_supersede_version_retires_only_the_placeholder_and_the_strong_original_still_blocks(repo):
    eid = _three_versions(repo)
    f1 = repo.ledger("fix", eid)
    assert f1.rc == 1 and "version 1" in f1.err and "--supersede-version 1" in f1.err      # the failing version is named
    s = repo.ledger("rerecord", eid, "--supersede-version", "2", "--reason", "the assert-False placeholder can never pass")
    assert s.rc == 0 and "version(s) 2 superseded" in s.out
    f2 = repo.ledger("fix", eid)
    assert f2.rc == 1 and "version 1" in f2.err                                             # the original is NOT retired by accident
    st = repo.ledger("status")
    assert "superseded reproducer version(s) 2" in st.text and "assert-False placeholder" in st.text
    assert "ORIGINAL" not in st.text


def test_nb2_retiring_the_original_is_flagged_on_status_check_and_brief(repo):
    eid = _three_versions(repo)
    assert repo.ledger("rerecord", eid, "--supersede-version", "1", "--supersede-version", "2",
                       "--reason", "v1 asserted the wrong spec").rc == 0
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed against retired versions")
    for out in (repo.ledger("status").text, repo.ledger("check").text, repo.ledger("session-brief").text):
        assert "fixed against a superseded reproducer" in out and "ORIGINAL" in out and "version(s): 1, 2" in out, out


def test_nb2_default_supersede_is_the_immediately_previous_version_and_bad_numbers_are_refused(repo):
    eid = _three_versions(repo)
    assert repo.ledger("rerecord", eid, "--supersede-version", "7", "--reason", "x").rc == 1
    assert repo.ledger("rerecord", eid, "--supersede-version", "3", "--reason", "x").rc == 1     # the current one: needs an edit
    r = repo.ledger("rerecord", eid, "--supersede", "--reason", "retire the one before the current")
    assert r.rc == 0 and "version(s) 2 superseded" in r.out
    assert repo.ledger("rerecord", eid, "--supersede-version", "2", "--reason", "again").rc == 1   # already superseded


CODE = "LIMIT = 0\ndef bad(n):\n    return n % 10 == 0 or n % 25 == 0\n"
B = "tests/bugs/test_b.py"


def _v(k):
    return f"import calc\n\ndef test_b():\n    assert sum(calc.bad(n) for n in range(1, 101)) <= {k}\n"


def test_m01_every_earlier_version_is_run_not_only_the_last_one(repo):
    repo.write("calc.py", CODE)
    repo.write(B, _v(0))
    repo.commit("b")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{B}::test_b").rc == 0
    repo.commit("rep")
    repo.write(B, _v(4))
    assert repo.ledger("rerecord", eid, "--reason", "r1").rc == 0
    repo.write(B, _v(5))
    assert repo.ledger("rerecord", eid, "--reason", "r2").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "def bad(n):\n    return n % 25 == 0\n")       # 4 bad: passes v2 (<=4) and v3 (<=5), fails v1
    f = repo.ledger("fix", eid)
    assert f.rc == 1 and "version 1" in f.err and repo.entry(eid)["state"] == "reproduced"


def test_m02_an_earlier_version_that_cannot_be_judged_refuses_the_fix(repo):
    repo.write("calc.py", "OK = False\n")
    repo.write(B, "import calc, os, pytest\n\ndef test_b():\n    if os.environ.get('V1_SKIP'):\n        pytest.skip('x')\n    assert calc.OK\n")
    repo.commit("b")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{B}::test_b").rc == 0
    repo.commit("rep")
    repo.write(B, "import calc\n\ndef test_b():\n    assert calc.OK, 'v2'\n")
    assert repo.ledger("rerecord", eid, "--reason", "msg").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "OK = True\n")
    f = repo.ledger("fix", eid, env=repo.env({"V1_SKIP": "1"}))
    assert f.rc == 1 and "cannot judge version 1" in f.err and "--supersede" not in f.err    # an environment matter, not a retire
    assert repo.ledger("fix", eid).rc == 0                                                     # judged normally: closes


def test_m06_a_closed_fixed_rerecord_checks_the_version_it_replaces(repo):
    repo.write("calc.py", "def bad(n):\n    return False\n")
    repo.write(B, _v(0))
    repo.commit("b")
    eid = repo.new()
    repo.write("calc.py", CODE)
    assert repo.ledger("reproduce", eid, "--pytest", f"{B}::test_b").rc == 0
    repo.commit("rep")
    repo.write("calc.py", "def bad(n):\n    return False\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fix")
    repo.write("calc.py", "def bad(n):\n    return n % 25 == 0\n")          # the code regresses: the current file fails v1
    repo.write(B, _v(4))                                                      # ...and the file is relaxed so it passes
    r = repo.ledger("rerecord", eid, "--reason", "relax")
    assert r.rc == 1 and "version" in r.err and "still fails" in r.err
    assert repo.entry(eid)["state"] == "closed-fixed" and len(repo.entry(eid)["history"]) == 3


def test_m14_superseding_with_an_edit_retires_the_replaced_version_so_the_fix_can_close(repo):
    repo.write("calc.py", CODE)
    repo.write(B, _v(0))
    repo.commit("b")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{B}::test_b").rc == 0
    repo.commit("rep")
    repo.write("calc.py", "def bad(n):\n    return n % 25 == 0\n")
    repo.write(B, _v(3))
    r = repo.ledger("rerecord", eid, "--supersede", "--reason", "v1 asserted the wrong spec")
    assert r.rc == 0, r.text
    assert repo.entry(eid)["history"][-1]["supersedes_versions"] == [1]
    repo.commit("rr")
    repo.write("calc.py", "def bad(n):\n    return n in (25, 50, 75)\n")
    f = repo.ledger("fix", eid)
    assert f.rc == 0, f.text


# ---- NB4 (superseded in review 9): the addopts snippet is gone; the skipif guard is tested in test_review9.py ------------
def test_nb4_a_scaffolded_reproducer_carries_the_marker(repo):
    repo.write("calc.py", DISC)
    repo.write("tests/test_shared.py", "import calc\n\ndef test_disc():\n    assert calc.discount(30.0, 10) == 27.0\n\n"
                                       "def test_other():\n    assert True\n")
    repo.commit("shared")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--scaffold-from", "tests/test_shared.py::test_disc")
    assert r.rc == 0, r.text
    new = f"tests/test_{eid.replace('-', '_')}.py"
    text = (repo.path / new).read_text()
    assert "import pytest" in text and "BUG_LEDGER_RUN" in text and "skipif" in text


# ---- NB5: the scaffold lands next to its source and refuses a different fixture plan -------------------------------------
def _conftests(repo, root_db=1, api_db=2):
    repo.write("calc.py", DISC)
    repo.write("tests/__init__.py", "")
    repo.write("tests/conftest.py", f"import pytest\n\n@pytest.fixture\ndef db():\n    return {root_db}\n")
    repo.write("tests/api/__init__.py", "")
    repo.write("tests/api/conftest.py", f"import pytest\n\n@pytest.fixture\ndef db():\n    return {api_db}\n")
    repo.write("tests/api/test_x.py", "import calc\n\ndef test_disc(db):\n    assert db == 99\n\ndef test_other(db):\n    pass\n")
    repo.commit("conftests")


def test_nb5_the_scaffold_defaults_to_the_source_directory_so_a_subdirectory_conftest_fixture_resolves_the_same(repo):
    _conftests(repo)
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--scaffold-from", "tests/api/test_x.py::test_disc")
    assert r.rc == 0, r.text
    assert f"tests/api/test_{eid.replace('-', '_')}.py::test_disc" in r.out and "fixture plan identical" in r.out
    assert repo.ledger("reproduce", eid, "--pytest", f"tests/api/test_{eid.replace('-', '_')}.py::test_disc").rc == 0


def test_nb5_a_scaffold_whose_fixture_would_resolve_elsewhere_is_refused_and_nothing_is_written(repo):
    _conftests(repo)
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--scaffold-from", "tests/api/test_x.py::test_disc", "--to", "tests/bugs/test_moved.py")
    assert r.rc == 1 and "`db` resolves to tests/api/conftest.py in the original but tests/conftest.py" in r.err
    assert not (repo.path / "tests/bugs/test_moved.py").exists()


def test_nb5_a_future_import_stays_first_in_the_scaffold(repo):
    repo.write("calc.py", DISC)
    repo.write("tests/test_f.py", "from __future__ import annotations\n\nimport calc\n\n"
                                  "def test_disc():\n    assert calc.discount(30.0, 10) == 27.0\n\ndef test_o():\n    pass\n")
    repo.commit("f")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--scaffold-from", "tests/test_f.py::test_disc")
    assert r.rc == 0, r.text
    text = (repo.path / f"tests/test_{eid.replace('-', '_')}.py").read_text()
    assert text.index("from __future__") < text.index("import pytest")
    assert repo.ledger("reproduce", eid, "--pytest", f"tests/test_{eid.replace('-', '_')}.py::test_disc").rc == 0


# ---- NB6: temporary worktrees are cleaned on SIGTERM / SIGHUP; stale ones are pruned; env failures are not versions ------
HANG_V1 = ("import calc, time, os\n\ndef test_flag():\n    if calc.FIXED:\n        open(os.environ['MARK'], 'w').write(str(os.getpid()))\n"
           "        time.sleep(60)\n        assert calc.OLD_OK\n    assert calc.FIXED\n")


def _hang_repo(repo, tmpd):
    repo.write("calc.py", "FIXED = False\nOLD_OK = False\n")
    repo.write("tests/bugs/test_flag.py", HANG_V1)
    repo.commit("flag")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_flag.py::test_flag").rc == 0
    repo.commit("rep")
    repo.write("tests/bugs/test_flag.py", "import calc\n\ndef test_flag():\n    assert calc.FIXED, 'v2'\n")
    assert repo.ledger("rerecord", eid, "--reason", "simplify").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "FIXED = True\nOLD_OK = False\n")
    return eid


def _worktrees(repo):
    out = sh(["git", "worktree", "list", "--porcelain"], repo.path).out
    return [l for l in out.splitlines() if l.startswith("worktree ")][1:]


@pytest.mark.parametrize("sig,group", [(signal.SIGTERM, False), (signal.SIGTERM, True), (signal.SIGHUP, True)])
def test_nb6_a_signal_while_an_older_version_runs_removes_the_worktree_and_kills_pytest(repo, tmp_path, sig, group):
    tmpd = tmp_path / "tmp"
    tmpd.mkdir()
    mark = tmp_path / "mark"
    eid = _hang_repo(repo, tmpd)
    env = repo.env({"TMPDIR": str(tmpd), "MARK": str(mark)})
    p = subprocess.Popen([sys.executable, "-m", "bug_ledger", "fix", eid], cwd=str(repo.path), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    t0 = time.time()
    while time.time() - t0 < 240 and not (mark.exists() and mark.read_text().strip().isdigit()):
        time.sleep(0.2)                                                      # readiness: the old version is running
    assert mark.exists() and len(_worktrees(repo)) == 1                      # the old version is running in a worktree
    child = int(mark.read_text())
    (os.killpg if group else os.kill)(p.pid, sig)
    p.communicate(timeout=240)                                               # generous: a loaded host is slow, not wrong
    t1 = time.time()
    while os.path.exists(f"/proc/{child}") and time.time() - t1 < 60:        # wait for the child to be gone, not a fixed nap
        time.sleep(0.2)
    alive = os.path.exists(f"/proc/{child}")
    if alive:
        os.kill(child, signal.SIGKILL)
    assert not alive and _worktrees(repo) == [] and list(tmpd.glob("bug-ledger-wt-*")) == []


def test_nb6_a_stale_worktree_of_a_dead_process_is_pruned_at_the_start_of_the_next_command(repo, tmp_path):
    tmpd = tmp_path / "tmp"
    tmpd.mkdir()
    env = repo.env({"TMPDIR": str(tmpd)})
    stale = tmpd / "bug-ledger-wt-dead"
    stale.mkdir()
    (stale / "owner").write_text("999999")                                   # no such process
    assert sh(["git", "worktree", "add", "--detach", "-q", str(stale / "wt"), "HEAD"], repo.path).rc == 0
    live = tmpd / "bug-ledger-wt-live"
    live.mkdir()
    (live / "owner").write_text(str(os.getpid()))                            # this very test process: alive
    assert len(_worktrees(repo)) == 1
    assert repo.ledger("status", env=env).rc == 0
    assert _worktrees(repo) == [] and not stale.exists() and live.exists()


def test_nb6_a_conftest_importing_a_git_ignored_file_blocks_the_fix_until_it_is_tracked(repo):
    repo.write(".gitignore", "local_settings.py\n")
    repo.write("local_settings.py", "X = 1\n")
    repo.write("tests/conftest.py", "import local_settings\n")
    repo.write("calc.py", "OK = False\n")
    repo.write("tests/bugs/test_ok.py", "import calc\n\ndef test_ok():\n    assert calc.OK\n")
    repo.commit("ignored")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_ok.py::test_ok").rc == 0
    repo.commit("rep")
    repo.write("tests/bugs/test_ok.py", "import calc\n\ndef test_ok():\n    assert calc.OK, 'v2'\n")
    assert repo.ledger("rerecord", eid, "--reason", "msg").rc == 0
    repo.commit("rr")
    repo.write("calc.py", "OK = True\n")
    refused = repo.ledger("fix", eid)                  # review 13 S2: an imported file that git ignores is not in any clone
    assert refused.rc == 1 and "local_settings.py" in refused.err and "git add -f" in refused.err, refused.text
    git(repo.path, "add", "-f", "local_settings.py")
    assert repo.ledger("fix", eid).rc == 0


def test_nb6_an_import_the_worktree_cannot_satisfy_is_an_environment_failure_that_never_names_supersede():
    class R:
        verdict, why = ct.ERROR, "setup phase failed"
        output = "E   ModuleNotFoundError: No module named 'local_secrets'\n"
    kind, text = ct.version_outcome({"n": 1, "commit": "abc"}, R())
    assert kind == "env" and "local_secrets" in text and "supersede" not in text and "environment limit" in text


# ---- NB7: pytest-9 configuration, test-support classification, env_acked visibility ---------------------------------------
def _cfg_repo(repo):
    repo.write("calc.py", BUGGY)
    repo.write("tests/bugs/test_add.py", "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n")
    repo.commit("add")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_add.py::test_add").rc == 0
    repo.commit("rep")
    return eid


@pytest.mark.parametrize("name,text", [
    ("pyproject.toml", "[tool.pytest]\naddopts = ['-p', 'plug']\n"),
    ("pytest.toml", "[pytest]\naddopts = ['-p', 'plug']\n"),
    (".pytest.toml", "[pytest]\naddopts = ['-p', 'plug']\n"),
    ("pyproject.toml", "[tool]\npytest.ini_options.addopts = '-p plug'\n"),
    ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-p plug'\n"),
], ids=["tool.pytest", "pytest.toml", ".pytest.toml", "dotted", "ini_options"])
def test_nb7_every_spelling_of_pytest_configuration_is_hashed(repo, name, text):
    eid = _cfg_repo(repo)
    repo.write(name, text)
    repo.write("plug.py", "")
    c = repo.ledger("check")
    assert "reproducer environment changed" in c.text, c.text


def test_nb7_an_unrelated_pyproject_section_does_not_warn_and_a_src_harness_module_is_not_test_support(repo):
    repo.write("calc.py", BUGGY)
    repo.write("src/pkg/__init__.py", "")
    repo.write("src/pkg/harness_core.py", "X = 1\n")
    repo.write("tests/bugs/test_add.py", "import calc\nfrom src.pkg import harness_core\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n")
    repo.write("pyproject.toml", "[tool.black]\nline-length = 100\n")
    repo.commit("add")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_add.py::test_add").rc == 0
    repo.commit("rep")
    repo.write("pyproject.toml", "[tool.black]\nline-length = 88\n")
    repo.write("src/pkg/harness_core.py", "X = 2\n")
    assert "environment changed" not in repo.ledger("check").text


def test_nb7_ack_env_is_visible_in_status_check_and_the_session_brief(repo):
    eid = _cfg_repo(repo)
    repo.write("tests/conftest.py", "# changed\n")
    assert "environment changed" in repo.ledger("check").text
    assert repo.ledger("ack-env", eid, "--reason", "reformatted the conftest").rc == 0
    for out in (repo.ledger("status").text, repo.ledger("check").text, repo.ledger("session-brief").text):
        assert "environment acknowledged" in out and "reformatted the conftest" in out, out


# ---- NB8: the dedicated-file rule is enforced by pytest's own collection ------------------------------------------------
SHAPES = {
    "alias": "test_b = test_add\n",
    "if": "if True:\n    def test_b():\n        pass\n",
    "try": "try:\n    def test_b():\n        pass\nexcept Exception:\n    pass\n",
    "with": "import contextlib\nwith contextlib.suppress(Exception):\n    def test_b():\n        pass\n",
    "exec": "exec('def test_b():\\n    pass')\n",
    "lambda": "test_b = lambda: None\n",
    "globals": "globals()['test_b'] = lambda: None\n",
    "type": "TestGen = type('TestGen', (), {'test_x': lambda self: None})\n",
}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_nb8_shapes_the_static_reading_missed_are_refused_by_collection(repo, shape):
    repo.write("calc.py", BUGGY)
    repo.write("tests/bugs/test_x.py", "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n" + SHAPES[shape])
    repo.commit("x")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_x.py::test_add")
    assert r.rc == 1 and "DEDICATED" in r.err and "collects" in r.err and repo.entry(eid)["state"] == "candidate", r.text


def test_nb8_an_imported_and_a_star_imported_test_are_refused_and_parametrize_ids_are_allowed(repo):
    repo.write("calc.py", BUGGY)
    repo.write("tests/bugs/shared.py", "def test_shared():\n    pass\n")
    repo.write("tests/bugs/test_imp.py", "import calc\nfrom tests.bugs.shared import test_shared\n\ndef test_add():\n"
                                         "    assert calc.add(2, 3) == 5\n")
    repo.write("tests/bugs/test_star.py", "import calc\nfrom tests.bugs.shared import *\n\ndef test_add():\n"
                                          "    assert calc.add(2, 3) == 5\n")
    repo.write("tests/bugs/test_par.py", "import calc, pytest\n\n@pytest.mark.parametrize('a', [1, 2])\ndef test_add(a):\n"
                                         "    assert calc.add(a, 3) == 5\n")
    repo.write("tests/__init__.py", "")
    repo.write("tests/bugs/__init__.py", "")
    repo.commit("x")
    for f in ("test_imp", "test_star"):
        e = repo.new()
        r = repo.ledger("reproduce", e, "--pytest", f"tests/bugs/{f}.py::test_add")
        assert r.rc == 1 and "DEDICATED" in r.err, (f, r.text)
    e = repo.new()
    assert repo.ledger("reproduce", e, "--pytest", "tests/bugs/test_par.py::test_add[2]").rc == 0


def test_nb8_rerecord_refuses_a_second_test_added_after_recording_and_the_check_warns_on_a_late_sibling(repo):
    repo.write("calc.py", BUGGY)
    repo.write("tests/bugs/test_g.py", "import calc, os\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n"
                                       "if os.environ.get('LATE_SIBLING'):\n    def test_b():\n        pass\n")
    repo.commit("g")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_g.py::test_add").rc == 0   # accepted: no sibling yet
    repo.commit("rep")
    c = repo.ledger("check", env=repo.env({"LATE_SIBLING": "1"}))
    assert c.rc == 0 and "pytest collects 1 other test node(s)" in c.text                          # a WARNING, not red
    repo.write("tests/bugs/test_g.py", "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n\ndef test_other():\n    pass\n")
    r = repo.ledger("rerecord", eid, "--reason", "added a sibling")
    assert r.rc == 1 and "other test node(s)" in r.err


# ---- NB9: sed on a pipe (the SED_WRITE backreference hole) -------------------------------------------------------------
STDIN_SHAPES = [
    "cat {F} | sed -n 'W {M}/x.md'", "cat {F} | sed '1e sh ./evil.sh'", "cat {F} | sed 's/.*/sh .\\/evil.sh/e'",
    "cat {F} | sed -n 's/User/X/w {M}/x.md'", "cat {F} | sed -n 's|User|X|w {M}/x.md'",
    "cat {F} | sed -n '/User/{{w {M}/x.md\n}}'", "cat {F} | sed -n $'p\\nw {M}/x.md'",
    "cat {F} | sed -n 's/user/X/Iw {M}/x.md'", "cat {F} | sed -n 's/e/E/2w {M}/x.md'",
    "cat {F} | sed -n -e p -e 'W {M}/x.md'", "cat {F} | sed -n 's/.*/sh .\\/evil.sh/pe'",
    "cat {F} | sed 's/.*/sh .\\/evil.sh/me'", "cat {F} | sed -n 'w /dev/stdout' >> {M}/x.md",
    "cat {F} | sed -n 's/User/X/w\t{M}/x.md'",
]


@pytest.mark.parametrize("cmd", STDIN_SHAPES)
def test_nb9_sed_on_a_pipe_refuses_every_one_of_the_14_writing_or_executing_shapes(mem, cmd):
    f = mem / "prefs.md"
    f.write_text("User prefers pytest.\n")
    rc = run_hook(bash(cmd.format(F=f, M=mem), cwd=mem.parent.parent.parent))[0]
    assert rc == 2


@pytest.mark.parametrize("cmd", [
    "sed -n '/;w /p' {F}", "sed 's/User/w x/' {F}", "sed -n '/User/{{p}}' {F}", "sed -n 'l' {F}",
    "cat {F} | sed -n '/;w /p'", "cat {F} | sed 's/a/b/g'",
])
def test_nb9_read_only_sed_shapes_the_old_regex_refused_are_allowed(mem, cmd):
    f = mem / "prefs.md"
    f.write_text("User prefers pytest.\n")
    assert run_hook(bash(cmd.format(F=f, M=mem), cwd=mem.parent.parent.parent))[0] == 0


def test_nb9_the_sed_parser_handles_blocks_and_list(mem):
    sys.path.insert(0, str(SKILL / "hooks"))
    import memory_guard as g
    ok = ["{p}", "/a/{p;d}", "l;p", "s/a;w/b/", "s/x/w y/", "1,3p;5d"]
    bad = ["p}", "{p", "p;w x", "/a/{w x}", "w x", "s/a/b/w x", "s/a/b/e", "1e id", "r f"]
    assert [g.sed_script_safe(x) for x in ok] == [True] * len(ok)
    assert [g.sed_script_safe(x) for x in bad] == [False] * len(bad)
