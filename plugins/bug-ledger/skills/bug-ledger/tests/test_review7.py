"""Review-6 fixes. B1: `rerecord` cannot launder a weakened reproducer (mandatory reason, every earlier version kept
and re-run by `fix`, explicit `--supersede`, visible everywhere). B2: reproducers live in DEDICATED files (one test
function), with a scaffold. Plus: environment acknowledgement, pytest config / transitive helper hashes, squash-proof
tombstones, hook items (sed grammar, snapshot owners, restored claim exits 2)."""
import hashlib
import json
import os
import subprocess
import sys

import pytest

from conftest import BUGGY, FIXED, SKILL, git, sh
from test_hook_v2 import mem, run_hook  # noqa: F401
from test_review4 import bash

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402
from bug_ledger import core  # noqa: E402

LOAD_BUGGY = ("def load(rows):\n    out = []\n    for r in rows:\n        if r % 10 == 0:\n            out.append(None)\n"
              "        elif r % 25 == 0:\n            out.append(None)\n        else:\n            out.append(r)\n    return out\n")
LOAD_PARTIAL = LOAD_BUGGY.replace("        if r % 10 == 0:\n            out.append(None)\n        elif r % 25 == 0:",
                                  "        if r % 25 == 0:")
LOAD_GOOD = ("def load(rows):\n    return [r for r in rows if r % 10 and r % 25]\n")
LOAD_TEST = ("import calc\n\ndef test_no_null_rows():\n    vals = calc.load(range(1, 101))\n"
             "    assert sum(v is None for v in vals) == 0\n")
NODE = "tests/bugs/test_loader.py::test_no_null_rows"
F = "tests/bugs/test_loader.py"


def _loader(repo):
    repo.write("calc.py", LOAD_BUGGY)
    repo.write(F, LOAD_TEST)
    repo.commit("loader")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", NODE).rc == 0
    repo.commit("reproduced")
    return eid


def _relax(repo):
    repo.write(F, LOAD_TEST.replace("== 0", "<= 5   # tolerate a few"))


# ---- B1: rerecord cannot launder a weakened reproducer ---------------------------------------------------------------
def test_b1_r1b_a_relaxed_test_is_rerecorded_then_a_partial_fix_is_refused_by_the_original_version(repo):
    eid = _loader(repo)
    first = repo.entry(eid)["reproducer"]["recorded_commit"]
    _relax(repo)
    red = repo.ledger("check")
    assert red.rc == 1 and f'rerecord {eid} --reason' in red.text
    assert repo.ledger("rerecord", eid).rc == 2                                    # the reason is mandatory
    r = repo.ledger("rerecord", eid, "--reason", "tolerate a few null rows")
    assert r.rc == 0, r.text
    ev = repo.entry(eid)["history"][-1]
    assert ev["event"] == "rerecorded" and ev["reason"] == "tolerate a few null rows"
    assert ev["previous"]["source"] == LOAD_TEST and ev["previous"]["commit"] == first
    assert ev["previous"]["file_sha256"] == hashlib.sha256(LOAD_TEST.encode()).hexdigest()
    repo.commit("rerecorded")
    repo.write("calc.py", LOAD_PARTIAL); repo.commit("partial fix")
    fx = repo.ledger("fix", eid)
    assert fx.rc == 1 and "still fails" in fx.err and first[:10] in fx.err and "--supersede" in fx.err
    assert repo.entry(eid)["state"] == "reproduced"
    assert sh([sys.executable, "-c", "import calc; print(sum(v is None for v in calc.load(range(1, 101))))"],
              repo.path).out.strip() == "4"                                          # the bug is still there


def test_b1_the_old_version_runs_in_a_temporary_worktree_and_the_working_tree_is_untouched(repo):
    eid = _loader(repo)
    _relax(repo)
    assert repo.ledger("rerecord", eid, "--reason", "r").rc == 0
    repo.commit("rerecorded")
    repo.write("calc.py", LOAD_PARTIAL)                                              # UNCOMMITTED partial fix
    before = (repo.path / F).read_text()
    assert repo.ledger("fix", eid).rc == 1
    assert (repo.path / F).read_text() == before                                     # never written into the user's tree
    assert git(repo.path, "worktree", "list").count("\n") == 0                       # the temporary worktree is gone
    repo.write("calc.py", LOAD_GOOD)                                                 # UNCOMMITTED real fix: seen by the old version
    fx = repo.ledger("fix", eid)
    assert fx.rc == 0, fx.text and repo.entry(eid)["state"] == "closed-fixed"


def test_b1_supersede_is_the_visible_way_out_and_shows_in_status_check_and_the_brief(repo):
    eid = _loader(repo)
    _relax(repo)
    assert repo.ledger("rerecord", eid, "--reason", "threshold was wrong").rc == 0
    repo.commit("rerecorded")
    repo.write("calc.py", LOAD_PARTIAL); repo.commit("partial fix")
    assert repo.ledger("fix", eid).rc == 1
    assert repo.ledger("rerecord", eid, "--supersede").rc == 2                       # reason mandatory here too
    s = repo.ledger("rerecord", eid, "--supersede", "--reason", "the original threshold was unreasonable")
    assert s.rc == 0 and "superseded" in s.out, s.text
    assert repo.ledger("fix", eid).rc == 0
    expect = "fixed against a superseded reproducer (reason: the original threshold was unreasonable)"
    assert expect in repo.ledger("status").out
    assert expect in repo.ledger("check").out
    brief = repo.ledger("session-brief").out
    assert "1 entry relies on a superseded reproducer version" in brief and eid in brief
    assert "reproducer re-recorded" in brief and "threshold was wrong" in brief      # every rerecord is shown
    assert expect in repo.check_test().text


def test_b1_a_complete_fix_needs_no_supersede(repo):
    eid = _loader(repo)
    _relax(repo)
    assert repo.ledger("rerecord", eid, "--reason", "tolerate").rc == 0
    repo.write("calc.py", LOAD_GOOD)                                                 # both versions pass
    assert repo.ledger("fix", eid).rc == 0
    assert "superseded" not in repo.ledger("status").out and "re-recorded" in repo.ledger("status").out


def test_b1_r1_an_unrelated_assertion_is_rerecorded_but_cannot_close_the_bug(repo):
    repo.write("calc.py", BUGGY + "VERSION = 1\n")
    repo.write("tests/bugs/test_add.py", "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n")
    repo.commit("t")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_add.py::test_add").rc == 0
    repo.write("tests/bugs/test_add.py", "import calc\n\ndef test_add():\n    assert calc.VERSION >= 2\n")
    assert repo.ledger("rerecord", eid, "--reason", "version gate").rc == 0           # same AssertionError: accepted
    repo.write("calc.py", BUGGY + "VERSION = 2\n")                                   # trivial change 'fixes' it
    fx = repo.ledger("fix", eid)
    assert fx.rc == 1 and "still fails" in fx.err and repo.entry(eid)["state"] == "reproduced"
    assert sh([sys.executable, "-c", "import calc; print(calc.add(2,3))"], repo.path).out.strip() == "-1"


def test_b1_r2_an_assert_false_rerecord_can_be_repaired_by_a_correct_second_rerecord(repo):
    eid = _loader(repo)
    repo.write(F, "import calc\n\ndef test_no_null_rows():\n    assert False\n")
    assert repo.ledger("rerecord", eid, "--reason", "oops").rc == 0
    repo.write(F, LOAD_TEST)                                                         # the correct test again, still failing
    assert repo.ledger("rerecord", eid, "--reason", "restore the real assertion").rc == 0
    repo.write("calc.py", LOAD_GOOD)
    fx = repo.ledger("fix", eid)
    assert fx.rc == 1 and "still fails" in fx.err                                    # the assert False version cannot pass
    assert repo.ledger("rerecord", eid, "--supersede", "--reason", "version 2 was a mistake").rc == 0
    assert repo.ledger("fix", eid).rc == 0 and repo.entry(eid)["state"] == "closed-fixed"
    assert "fixed against a superseded reproducer" in repo.ledger("check").out


def test_b1_controls_a_different_class_a_passing_edit_and_a_missing_reason_are_refused(repo):
    eid = _loader(repo)
    repo.write(F, LOAD_TEST.replace("assert sum(v is None for v in vals) == 0", "raise KeyError('x')"))
    r = repo.ledger("rerecord", eid, "--reason", "r")
    assert r.rc == 1 and "KeyError" in r.err
    repo.write(F, LOAD_TEST.replace("== 0", ">= 0"))
    r = repo.ledger("rerecord", eid, "--reason", "r")
    assert r.rc == 1 and "PASSES" in r.err
    assert repo.ledger("rerecord", eid, "--reason", "  ").rc == 1


def test_b1_a_rerecord_must_still_match_fails_with_when_the_entry_has_one(repo):
    repo.write("calc.py", LOAD_BUGGY)
    repo.write(F, "import calc\n\ndef test_no_null_rows():\n    vals = calc.load(range(1, 101))\n"
                  "    assert sum(v is None for v in vals) == 0, 'null rows from the loader'\n")
    repo.commit("t")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", NODE, "--fails-with", "null rows from the loader").rc == 0
    assert repo.entry(eid)["reproducer"]["fails_with"] == "null rows from the loader"
    repo.write(F, "import calc\n\ndef test_no_null_rows():\n    assert False, 'something else entirely'\n")
    r = repo.ledger("rerecord", eid, "--reason", "r")
    assert r.rc == 1 and "does not match fails_with" in r.err
    repo.write(F, "import calc\n\ndef test_no_null_rows():\n    vals = calc.load(range(1, 101))\n"
                  "    assert sum(v is None for v in vals) <= 5, 'null rows from the loader (tolerant)'\n")
    assert repo.ledger("rerecord", eid, "--reason", "tolerant message").rc == 0


def test_b1_a_closed_fixed_entry_can_take_a_non_destructive_rerecord_when_every_version_passes(repo):
    eid = _loader(repo)
    repo.write("calc.py", LOAD_GOOD)
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write(F, LOAD_TEST + "\n\ndef _helper():\n    return 1\n")                  # an edit to the dedicated file
    red = repo.ledger("check")
    assert red.rc == 1 and f"rerecord {eid} --reason" in red.text and "git checkout" in red.text
    r = repo.ledger("rerecord", eid, "--reason", "added a helper")
    assert r.rc == 0, r.text
    e = repo.entry(eid)
    assert e["state"] == "closed-fixed" and e["history"][-1]["event"] == "rerecorded"
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0
    repo.commit("rerecorded")
    assert repo.ledger("check").rc == 0                                              # history check accepts the event


def test_b1_closed_fixed_rerecord_is_refused_when_the_edited_test_fails_or_an_old_version_fails(repo):
    eid = _loader(repo)
    repo.write("calc.py", LOAD_GOOD)
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write(F, LOAD_TEST.replace("== 0", "== 99"))                                # fails: a regression, not an edit
    r = repo.ledger("rerecord", eid, "--reason", "r")
    assert r.rc == 1 and "FAILS" in r.err and repo.entry(eid)["state"] == "closed-fixed"
    repo.write(F, LOAD_TEST.replace("== 0", "<= 5"))                                 # passes
    assert repo.ledger("rerecord", eid, "--reason", "relax after the fix").rc == 0   # the original also passes: fine


def test_b1_a_closed_fixed_rerecord_checks_the_earlier_versions_not_only_the_new_one(repo):
    eid = _loader(repo)
    _relax(repo)
    assert repo.ledger("rerecord", eid, "--reason", "tolerate").rc == 0
    repo.commit("rr")
    repo.write("calc.py", LOAD_GOOD)
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write("calc.py", LOAD_PARTIAL)                                              # partial regression: original fails
    c = repo.ledger("check")
    assert c.rc == 1 and "version 1" in c.text and "still fails" in c.text           # the check runs every non-superseded version
    repo.write(F, LOAD_TEST.replace("== 0", "<= 9"))
    r = repo.ledger("rerecord", eid, "--reason", "relax again")
    assert r.rc == 1 and "still fails" in r.err and "--supersede-version 1" in r.err


# ---- B2: dedicated reproducer files -----------------------------------------------------------------------------------
def test_b2_reproduce_refuses_a_file_with_other_tests_and_says_where_to_put_it(repo):
    repo.write("tests/test_shared.py", "from calc import add\n\ndef test_a():\n    assert add(2, 3) == 5\n\n"
                                       "def test_b():\n    assert add(0, 0) == 0\n")
    repo.commit("shared")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_shared.py::test_a")
    assert r.rc == 1 and "DEDICATED" in r.err and "test_b" in r.err
    assert f"tests/bugs/test_{eid.replace('-', '_')}.py" in r.err and "--scaffold-from" in r.err
    assert repo.entry(eid)["state"] == "candidate"
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_shared.py::test_a",
                    env=repo.env({"BUG_LEDGER_REPRO_DIR": "tests/repro"}))
    assert f"tests/repro/test_{eid.replace('-', '_')}.py" in r.err                    # the folder is configurable


def test_b2_a_class_with_other_methods_is_refused_and_fixtures_helpers_imports_are_allowed(repo):
    repo.write("tests/test_cls.py", "from calc import add\n\nclass TestK:\n    def test_a(self):\n        assert add(2, 3) == 5\n"
                                    "    def test_b(self):\n        pass\n")
    repo.write("tests/bugs/test_ok.py",
               "import pytest\nfrom calc import add\n\nK = 5\n\n@pytest.fixture\ndef two():\n    return 2\n\n"
               "def _helper(x):\n    return add(x, 3)\n\ndef test_a(two):\n    assert _helper(two) == K\n")
    repo.commit("c")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/test_cls.py::TestK::test_a").rc == 1
    r = repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_ok.py::test_a")
    assert r.rc == 0, r.text


def test_b2_a_helper_named_test_something_counts_as_a_second_test(repo):
    repo.write("tests/bugs/test_h.py", "from calc import add\n\ndef test_helper_thing():\n    return 1\n\n"
                                       "def test_a():\n    assert add(2, 3) == 5\n")
    repo.commit("c")
    assert repo.ledger("reproduce", repo.new(), "--pytest", "tests/bugs/test_h.py::test_a").rc == 1


def test_b2_fingerprint_is_the_whole_dedicated_module_any_code_change_is_relevant(repo):
    base = "import calc\n\ndef _h():\n    return 1\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n"

    def fp(src):
        import ast
        t = ast.parse(src)
        node = next(n for n in t.body if getattr(n, "name", None) == "test_add")
        return json.dumps([ast.dump(node), ct._module_context(t)])
    assert fp(base + "# a comment\n") == fp(base)
    for edit in (base.replace("return 1", "return 2"), base + "\nX = 1\n", base.replace("import calc", "import calc, os")):
        assert fp(edit) != fp(base)


def test_b2_fp6_s1_edits_to_other_files_never_turn_a_fixed_dedicated_entry_red(repo):
    """The shape review 6 measured: an unrelated test added to the file of a fixed bug. Now that file is the
    reproducer's alone; the unrelated test lives elsewhere and the entry stays green."""
    eid = _loader(repo)
    repo.write("calc.py", LOAD_GOOD)
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write("tests/test_unrelated.py", "import pytest, calc\n\n@pytest.mark.parametrize('a', [1, 2])\n"
                                          "def test_other(a):\n    assert calc.load([a]) == [a]\n")
    repo.write("tests/test_always.py", "# edited\nfrom calc import add\n\ndef test_always_passes():\n    assert add(0, 0) == 0\n")
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0


APP_SHAPED = '''"""Tests for the account-match cache invalidation (app-shaped: module constants, an async fixture, helpers)."""
from __future__ import annotations

import os
import uuid

import pytest

import calc

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "sqlite://x")
PREFIX = "acct-"


def _make_row(name):
    return {"id": PREFIX + uuid.uuid4().hex[:4], "name": name}


@pytest.fixture
def rows():
    yield [_make_row("a"), _make_row("b")]


@pytest.fixture(autouse=True)
def _reset():
    calc.STATE = 0
    yield


def setup_module(module):
    calc.MODE = "strict"


def test_cache_sees_promoted_row(rows):
    assert len(rows) == 2
    assert calc.add(2, 3) == 5


def test_unrelated_one():
    assert PREFIX


class TestOther:
    def test_two(self):
        assert _make_row("z")
'''


def test_b2_scaffold_copies_the_test_and_what_it_reaches_into_a_dedicated_file_without_touching_the_source(repo):
    repo.write("tests/test_app_shaped.py", APP_SHAPED)
    repo.commit("app-shaped file")
    src_before = (repo.path / "tests/test_app_shaped.py").read_bytes()
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--scaffold-from", "tests/test_app_shaped.py::test_cache_sees_promoted_row")
    assert r.rc == 0, r.text
    new = f"tests/test_{eid.replace('-', '_')}.py"                                    # next to the source test
    assert f"scaffolded {new}::test_cache_sees_promoted_row" in r.out and "LIMITS" in r.out
    assert (repo.path / "tests/test_app_shaped.py").read_bytes() == src_before        # the source file is never modified
    text = (repo.path / new).read_text()
    for must in ("def rows()", "def _make_row", "def _reset()", "def setup_module", "PREFIX =", "import uuid",
                 "def test_cache_sees_promoted_row"):
        assert must in text, (must, text)
    for gone in ("test_unrelated_one", "TestOther", "TEST_DATABASE_URL ="):
        assert gone not in text, gone
    assert ct.dedicated_problem(repo.path, f"{new}::test_cache_sees_promoted_row") is None
    ok = repo.ledger("reproduce", eid, "--pytest", f"{new}::test_cache_sees_promoted_row")
    assert ok.rc == 0, ok.text                                                         # fails like the original: a reproducer
    assert repo.ledger("reproduce", eid, "--scaffold-from", "tests/test_app_shaped.py::test_cache_sees_promoted_row").rc == 1


def test_b2_scaffold_reports_unresolved_fixtures_refuses_to_overwrite_and_handles_a_method(repo):
    repo.write("tests/test_m.py", "import calc\n\nclass TestK:\n    def setup_method(self, m):\n        self.k = 1\n\n"
                                  "    def test_a(self, db_engine):\n        assert calc.add(2, 3) == 5\n\n"
                                  "    def test_b(self):\n        pass\n")
    repo.commit("m")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--scaffold-from", "tests/test_m.py::TestK::test_a")
    assert r.rc == 0 and "fixture `db_engine` is not defined" in r.out and "class was rewritten" in r.out
    new = f"tests/test_{eid.replace('-', '_')}.py"
    text = (repo.path / new).read_text()
    assert "def setup_method" in text and "test_a" in text and "test_b" not in text
    assert f"scaffolded {new}::TestK::test_a" in r.out
    assert repo.ledger("reproduce", eid, "--scaffold-from", "tests/test_m.py::TestK::test_a", "--to", new).rc == 1


# ---- NB2/NB3: pytest config, transitive helpers, ack-env --------------------------------------------------------------
def _add_repo(repo, header=""):
    repo.write("tests/bugs/test_add.py", header + "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n")
    repo.commit("t")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_add.py::test_add")
    assert r.rc == 0, r.text
    repo.commit("rep")
    return eid


@pytest.mark.parametrize("fname,v1,v2", [
    ("pytest.ini", "[pytest]\naddopts = -q\n", "[pytest]\naddopts = -q -p no:randomly\n"),
    ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n", "[tool.pytest.ini_options]\naddopts = '-q -p no:randomly'\n"),
    ("setup.cfg", "[tool:pytest]\naddopts = -q\n", "[tool:pytest]\naddopts = -q -p no:randomly\n"),
    ("tox.ini", "[pytest]\naddopts = -q\n", "[pytest]\naddopts = -q -p no:randomly\n"),
])
def test_nb2_a_change_to_pytest_configuration_warns(repo, fname, v1, v2):
    repo.write(fname, v1); repo.commit("cfg")
    _add_repo(repo)
    assert "environment changed" not in repo.check_test().text
    repo.write(fname, v2)
    r = repo.check_test()
    assert r.rc == 0 and "environment changed" in r.text and "ack-env" in r.text


def test_nb2_an_unrelated_section_of_pyproject_does_not_warn_but_the_pytest_section_does(repo):
    repo.write("pyproject.toml", "[project]\nname = 'x'\n\n[tool.pytest.ini_options]\naddopts = '-q'\n"); repo.commit("cfg")
    _add_repo(repo)
    repo.write("pyproject.toml", "[project]\nname = 'y'\nversion = '2'\n\n[tool.pytest.ini_options]\naddopts = '-q'\n")
    assert "environment changed" not in repo.check_test().text
    repo.write("pyproject.toml", "[project]\nname = 'y'\n\n[tool.pytest.ini_options]\naddopts = '-q -x'\n")
    assert "environment changed" in repo.check_test().text


def test_nb2_o1_a_support_module_outside_tests_imported_transitively_warns_but_the_code_under_test_does_not(repo):
    repo.write("testsupport/__init__.py", ""); repo.write("testsupport/patches.py", "X = 1\n")
    repo.write("harness.py", "import testsupport.patches\n")                       # reproducer -> harness -> testsupport
    repo.commit("support")
    eid = _add_repo(repo, header="import harness  # noqa\n")
    assert "testsupport/patches.py" in repo.entry(eid)["reproducer"]["conftests"]
    assert "calc.py" not in repo.entry(eid)["reproducer"]["conftests"]
    repo.write("calc.py", FIXED)                                                    # the fix edits the code under test
    assert "environment changed" not in repo.ledger("check").out
    repo.write("testsupport/patches.py", "import calc\ncalc.add = max\n")
    assert "environment changed" in repo.ledger("check").out


def test_nb3_ack_env_clears_the_warning_records_a_visible_event_and_the_brief_has_one_summary_line(repo):
    eids = []
    repo.write("tests/conftest.py", "# v1\n"); repo.commit("conftest")
    for i in range(3):
        repo.write(f"tests/bugs/test_n{i}.py", f"import calc\n\ndef test_n{i}():\n    assert calc.add(2, 3) == 5\n")
        repo.commit(f"t{i}")
        eid = repo.new(); assert repo.ledger("reproduce", eid, "--pytest", f"tests/bugs/test_n{i}.py::test_n{i}").rc == 0
        eids.append(eid)
    repo.commit("entries")
    repo.write("tests/conftest.py", "# v2 comment only\n")
    check = repo.ledger("check")
    assert check.out.count("environment changed") == 3                              # check and status keep one line each
    brief = repo.ledger("session-brief").out
    assert brief.count("environment changed") == 1 and "3 entries" in brief and "ack-env --all" in brief
    assert repo.ledger("ack-env", "--all").rc == 2                                   # a reason is mandatory
    r = repo.ledger("ack-env", "--all", "--reason", "comment-only edit to conftest")
    assert r.rc == 0 and "3 entries" in r.out, r.text
    assert "environment changed" not in repo.ledger("check").out and "environment changed" not in repo.ledger("session-brief").out
    ev = repo.entry(eids[0])["history"][-1]
    assert ev["event"] == "env_acked" and ev["reason"] == "comment-only edit to conftest" and "tests/conftest.py" in ev["changed"]
    assert repo.ledger("ack-env", eids[0], "--reason", "x").rc == 1                  # nothing left to acknowledge
    repo.commit("acked")
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0
    repo.write("tests/conftest.py", "# v3\n")
    assert "environment changed" in repo.ledger("check").out                        # a NEW change warns again


# ---- NB4: tombstones under squash workflows --------------------------------------------------------------------------
def _lifecycle(repo, prefix=""):
    eid = _loader(repo)
    repo.write("calc.py", LOAD_GOOD)
    assert repo.ledger("fix", eid).rc == 0
    repo.commit(prefix + "fixed")
    assert repo.ledger("tombstone", eid, "--reason", "obsolete").rc == 0
    repo.commit(prefix + "tombstoned")
    return eid


def test_nb4_ts6_squashing_the_fix_and_the_tombstone_together_is_green(repo):
    eid = _lifecycle(repo)
    git(repo.path, "reset", "-q", "--soft", "HEAD~2")
    repo.commit("fix + tombstone squashed")
    c = repo.ledger("check")
    assert c.rc == 0, c.text
    assert "hand-written" not in c.text


def test_nb4_ts6_squash_merge_of_a_branch_and_a_whole_lifecycle_in_one_commit_are_green_with_a_note(repo):
    git(repo.path, "checkout", "-q", "-b", "feat")
    eid = _lifecycle(repo, "feat: ")
    git(repo.path, "checkout", "-q", "main")
    git(repo.path, "merge", "-q", "--squash", "feat")
    repo.commit("squash merge")
    c = repo.ledger("check")
    assert c.rc == 0, c.text
    assert "no committed version" in c.text and eid in c.text                         # warned, not failed
    assert repo.check_test().rc == 0


def test_nb4_ts6_ordinary_flows_stay_green(repo):
    eid = _lifecycle(repo)
    for i in range(2):
        repo.write(f"f{i}.txt", "x"); repo.commit(f"later {i}")
    assert repo.ledger("check").rc == 0
    git(repo.path, "commit", "-q", "--amend", "-m", "reworded")
    assert repo.ledger("check").rc == 0


def test_nb4_the_tombstone_embeds_the_final_entry(repo):
    eid = _lifecycle(repo)
    t = json.loads((repo.path / ".ledger/tombstones" / f"{eid}.json").read_text())
    assert t["entry"]["id"] == eid and t["entry"]["state"] == "closed-fixed" and t["entry"]["history"][-1]["event"] == "fixed"


def _forge(repo, eid, entry, sha=None):
    p = repo.path / ".ledger/tombstones"
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{eid}.json").write_text(json.dumps({"id": eid, "reason": "obsolete", "last_derived": "passing",
                                               "content_sha256": sha or "0" * 64, "entry": entry}) + "\n")


def test_nb4_forgeries_are_red_an_open_embedded_entry_a_truncated_one_and_a_made_up_one(repo):
    eid = _loader(repo)                                                              # open, committed
    good = repo.entry(eid)
    (repo.path / ".ledger/bugs" / f"{eid}.json").unlink()
    _forge(repo, eid, good)                                                          # embeds the OPEN entry
    c = repo.ledger("check")
    assert c.rc == 1 and "derives" in c.text and "open bug cannot be tombstoned" in c.text
    fake = json.loads(json.dumps(good))                                              # open entry + a fabricated fixed event
    fake["history"] = [h for h in fake["history"] if h["event"] != "reproduced"]
    fake["history"].append({"at": "2026-01-01T00:00:00Z", "event": "fixed", "from": "candidate", "to": "closed-fixed"})
    fake["state"], fake["fix_commit"] = "closed-fixed", "abc"
    _forge(repo, eid, fake)
    c = repo.ledger("check")
    assert c.rc == 1                                                                 # lacks the committed `reproduced` event / not a legal chain
    ghost = {"id": "B-20260101-aaaaaa", "title": "t", "mechanism": "m", "class": "defect", "state": "closed-wontfix",
             "close_reason": "x", "history": [{"at": "t", "event": "created", "from": None, "to": "candidate"}]}
    _forge(repo, "B-20260101-aaaaaa", ghost)
    c = repo.ledger("check")
    assert c.rc == 1 and "B-20260101-aaaaaa" in c.text or "derives" in c.text


def test_nb4_t1_the_old_forgery_still_fails(repo):
    eid = _loader(repo)
    rel = f".ledger/bugs/{eid}.json"
    blob = sh(["git", "show", f"HEAD:./{rel}"], repo.path).out
    (repo.path / rel).unlink()
    p = repo.path / ".ledger/tombstones"; p.mkdir(exist_ok=True)
    (p / f"{eid}.json").write_text(json.dumps({"id": eid, "reason": "obsolete", "last_derived": "passing",
                                               "content_sha256": hashlib.sha256(blob.encode()).hexdigest()}) + "\n")
    c = repo.ledger("check")
    assert c.rc == 1 and "open bug cannot be tombstoned" in c.text


# ---- NB6: a restored claim always exits 2 (also with an orphan snapshot) --------------------------------------------------
from test_review6 import CLAIM, _run, _writer  # noqa: E402


def test_nb6_an_orphan_snapshot_of_a_denied_call_does_not_downgrade_a_real_block(mem, tmp_path):
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    (mem / "a.md").write_bytes(b"x\n")
    assert run_hook(bash("true", cwd=tmp_path, tool_use_id="denied-later"), env)[0] == 0     # Pre ran, Post never will
    _writer(tmp_path, f"open(p, 'ab').write(b'{CLAIM}\\n')\n", mem / "a.md")
    pre, post = _run("python3 w.py", tmp_path, env)
    assert post[0] == 2 and "BLOCKED" in post[1] and (mem / "a.md").read_bytes() == b"x\n"
    assert "may not be the one that wrote it" in post[1]                                       # honest about the doubt


# ---- NB7: the read-only allowlist (39 plausible commands review 6 measured) ---------------------------------------------------
READONLY_39 = [
    "cat {F}", "head -20 {F}", "tail -n 5 {F}", "grep -c bug {F}", "grep -rn ledger {M}/", "wc -l {M}/*.md",
    "ls -la {M}/", "find {M} -name '*.md'", "diff {M}/MEMORY.md {F}", "cat -n {F}", "head -c 300 {F}",
    "stat {F}", "rg -n ledger {M}",
    "sed -n '1,5p' {F}", "sed -n '/^- /p' {F}", "sed -n 5p {F}", "sed -n '10,$p' {F}", "sed -n '$p' {F}",
    "sed -n '1,5p;10p' {F}", "sed 's/a/b/' {F}", "sed '1d' {F}", "sed -e 's/x/y/' {F}", "sed -n -e '1,3p' {F}",
    "sed --quiet '1,3p' {F}", "sed -n '/start/,/end/p' {F}", "sed -n '1~2p' {F}", "sed -n '/User/=' {F}",
    "sed -n '2,4p' {F} | head", "cat {F} | sed -n '1,10p'",
    "awk '{{print $1}}' {F}", "awk 'NR<=5' {F}", "sort {F} | uniq -c", "cut -d: -f1 {F}", "nl {F} | sed -n '1,20p'",
    "grep -n fixed {F} | head -5", "for f in {M}/*.md; do echo $f; head -3 $f; done",
    "cat {F} 2>/dev/null", "tr -s ' ' < {F}", "grep -l ledger {M}/*.md | wc -l",
]


def test_nb7_the_39_plausible_read_only_commands_are_not_refused(mem):
    assert len(READONLY_39) == 39
    (mem / "prefs.md").write_text("x\n")
    refused = []
    for c in READONLY_39:
        cmd = c.format(F=mem / "prefs.md", M=mem)
        rc, err, _ = run_hook(bash(cmd, cwd=mem.parent.parent.parent, tool_use_id=f"r{len(refused)}"))
        if rc == 2:
            refused.append((c, err[:120]))
    assert len(refused) <= 2, refused                       # ruling: <= 2/39 (review 6 measured 8/39)
    assert refused == []                                    # and this build refuses none


@pytest.mark.parametrize("cmd", [
    "sed -i 's/a/b/' {F}", "sed -n 'w {M}/b.md' {F}", "sed 's/a/b/w {M}/b.md' {F}", "sed 's/a/b/e' {F}",
    "sed -e p -e 'w {M}/b.md' {F}", "sed -f s.sed {F}", "sed -n '1e id' {F}", "sed -n '/x/r {M}/b.md' {F}",
    "sed 's/a/b/;w o' {F}", "sed -n '1,2P' {F}", "sed 's/a/b/ ; e' {F}", "sed -s -i s/a/b/ {F}",
    "sed 'y/a/b/;1w o' {F}", "sed -n '/a/{{w o}}' {F}", "sed -n $'1p\\nw o' {F}",
])
def test_nb7_the_widened_sed_still_refuses_every_writing_shape(mem, cmd):
    (mem / "prefs.md").write_text("x\n")
    rc = run_hook(bash(cmd.format(F=mem / "prefs.md", M=mem), cwd=mem.parent.parent.parent))[0]
    assert rc == 2


# ---- NB8: review 6's five surviving mutants ----------------------------------------------------------------------------------
def test_nb8_n03_a_finished_vote_leaves_no_stray_descendant(tmp_path):
    pids = tmp_path / "pids"
    exe = tmp_path / "chatty"
    exe.write_text("#!/bin/sh\nsleep 100 >/dev/null 2>&1 &\necho $! >> %s\n"
                   "echo '{\"result\": \"NO_CLAIM\", \"total_cost_usd\": 0, \"usage\": {}}'\n" % pids)
    exe.chmod(0o755)
    env = {**os.environ, "BUG_LEDGER_CLASSIFIER_CMD": str(exe), "TMPDIR": str(tmp_path), "PYTHONPATH": str(SKILL)}
    r = subprocess.run([sys.executable, "-c", "from bug_ledger import classifier as c; print(c.classify_once('x')['verdict'])"],
                       env=env, capture_output=True, text=True)
    assert r.stdout.split() == ["none"], r.stdout + r.stderr                 # a clean NO_CLAIM vote
    import time as _t
    _t.sleep(0.5)
    from test_review6 import _alive
    started = [int(p) for p in pids.read_text().split()]
    assert started and [p for p in started if _alive(p)] == []              # the finished vote's sleep was killed


def test_nb8_n10_a_tombstone_bound_to_a_malformed_committed_entry_is_red(repo):
    eid = repo.new()
    e = repo.entry(eid)
    e["state"], e["close_reason"] = "closed-wontfix", "x"
    e["history"].append({"at": "t", "event": "closed", "from": "candidate", "to": "closed-wontfix", "reason": "x"})
    del e["mechanism"]                                                      # malformed, but not open
    p = repo.path / ".ledger/bugs" / f"{eid}.json"
    p.write_text(json.dumps(e, indent=2) + "\n")
    repo.commit("malformed entry")
    blob = p.read_text()
    p.unlink()
    d = repo.path / ".ledger/tombstones"; d.mkdir(exist_ok=True)
    (d / f"{eid}.json").write_text(json.dumps({"id": eid, "reason": "r", "last_derived": "closed",
                                               "content_sha256": hashlib.sha256(blob.encode()).hexdigest()}) + "\n")
    c = repo.ledger("check")
    assert c.rc == 1 and "the entry it binds is malformed" in c.text


def test_nb8_n12_quarantine_copies_are_private(mem, tmp_path):
    import stat
    f = mem / "a.md"; f.write_bytes(b"x\n")
    _writer(tmp_path, f"open(p, 'ab').write(b'{CLAIM}\\n')\n", f)
    pre, post = _run("python3 w.py", tmp_path, {"BUG_LEDGER_MEMORY_DIRS": str(mem)})
    assert post[0] == 2
    q = next((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))
    assert stat.S_IMODE(q.stat().st_mode) == 0o600


def test_nb8_n13_a_rerecord_refreshes_the_environment_hashes(repo):
    repo.write("tests/conftest.py", "# v1\n"); repo.commit("conftest")
    eid = _loader(repo)
    repo.write("tests/conftest.py", "# v2\n")
    assert "environment changed" in repo.ledger("check").out
    repo.write(F, LOAD_TEST + "\n\ndef _h():\n    return 1\n")
    assert repo.ledger("rerecord", eid, "--reason", "helper").rc == 0
    assert "environment changed" not in repo.ledger("check").out                # recorded together with the new version


def test_nb8_n14_rerecord_refuses_a_history_that_lost_committed_events(repo):
    eid = _loader(repo)
    repo.write(F, LOAD_TEST + "\n\ndef _h():\n    return 1\n")
    assert repo.ledger("rerecord", eid, "--reason", "helper").rc == 0
    repo.commit("rerecorded")
    e = repo.entry(eid)
    e["history"] = e["history"][:-1]                                        # a revert / bad merge dropped the last event
    repo.save_entry(e)
    repo.write(F, LOAD_TEST + "\n\ndef _h():\n    return 2\n")
    r = repo.ledger("rerecord", eid, "--reason", "again")
    assert r.rc == 1 and "lost events" in r.err and f"reopen {eid}" in r.err
