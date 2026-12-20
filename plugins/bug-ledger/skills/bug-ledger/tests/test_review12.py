"""Review-10 fixes (round 11). R1: ONE removal exit (`tombstone --target-removed --removed-in`, from an open or a
closed-fixed entry); R2: the removal error must be RAISED IN THE REPRODUCER'S OWN FRAME and the missing object comes from
the exception's attributes; R3: the --removed-in commit must delete that exact definition (AST diff); R4: refusals say
"cannot judge: the failure is inside code that still exists" and name the real exits. B3: fixture plans are computed at
run time in one batched collection (`-v`), failing closed. Plus env drift, merge-added tombstones, commit names in
messages, the headline, and the mutants review 10 found."""
import json
import re
import os
import subprocess
import sys

import pytest

from conftest import SKILL, git, sh
from test_review9 import GUARD, _handwrite, head

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402

PLAIN = ["-m", "pytest", "-q", "-p", "no:cacheprovider", "--ignore=tests/test_calc.py", "--ignore=tests/test_other.py", "--ignore=tests/test_always.py", "tests"]


def plain_pytest(repo):
    """The project's default suite as a person would run it (the fixture repo's own three calc tests ignored)."""
    return sh([sys.executable, *PLAIN], repo.path, env=repo.env())


def _bug(repo, files, test, name="t", fixed=None, expect_fail=True):
    for rel, text in files.items():
        repo.write(rel, text)
    node = f"tests/bugs/test_{name}.py::test_{name}"
    repo.write(f"tests/bugs/test_{name}.py", GUARD + test.replace("test_t", f"test_{name}"))
    repo.commit(f"{name}")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", node)
    assert r.rc == 0, r.text
    repo.commit("reproduced")
    if fixed:
        for rel, text in fixed.items():
            repo.write(rel, text)
        f = repo.ledger("fix", eid)
        assert f.rc == 0, f.text
        repo.commit("fixed")
    return eid


def tomb(repo, eid, commit, *extra):
    return repo.ledger("tombstone", eid, "--reason", "removed", "--target-removed", "--removed-in", commit, *extra)


# ---- R2: errors raised deeper than the reproducer's own frame are never removal ---------------------------------------
CACHE = "class Cache:\n    def __init__(self):\n        self.d = {'a': 1}\n\n    def get(self, k):\n        return self.d.get(k)\n"
CACHE_NOGET = "class Cache:\n    def __init__(self):\n        self.d = {'a': 1}\n\n    def __getitem__(self, k):\n        return self.d[k]\n"
API_BUG = "from cache import Cache\n\n\ndef lookup_missing():\n    return Cache().get('zz') or 'x'\n"
API_FIX = "from cache import Cache\n\n\ndef lookup_missing():\n    return Cache().get('zz') or 0\n"
T_H6 = "import api\n\ndef test_t():\n    assert api.lookup_missing() == 0\n"


@pytest.mark.parametrize("fixed", [False, True], ids=["H6-open", "H6f-closed-fixed"])
def test_r2_a_method_removed_inside_the_code_under_test_is_never_a_removal_the_reproducer_is_in_name_only(repo, fixed):
    """The reproducer never mentions `get` except through the guard's os.environ.get: names do not matter, frames do."""
    eid = _bug(repo, {"cache.py": CACHE, "api.py": API_BUG}, T_H6, "h6", fixed={"api.py": API_FIX} if fixed else None)
    repo.write("cache.py", CACHE_NOGET)
    rm = repo.commit("refactor: Cache.get -> __getitem__ (the call in api.py is left behind)")
    c = repo.ledger("check")
    assert c.rc == 1 and "Cannot judge: the failure is inside code that still exists (api.py)" in c.text, c.text
    assert "--target-removed" not in c.text and "'get'" in c.text
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "INSIDE code that still exists (api.py)" in r.err and "Cannot judge" in r.err, r.text
    assert "rerecord" in r.err and (f"reopen {eid}" in r.err) == fixed
    assert not (repo.path / ".ledger/tombstones").exists()


def test_r2_a_constant_removed_from_a_helper_while_the_reproducer_has_a_local_of_that_name_is_refused(repo):
    eid = _bug(repo, {"helpers.py": "limit = 3\nfactor = 2\n",
                      "api.py": "import helpers\n\n\ndef cap(xs):\n    return xs[:helpers.limit + 1]\n"},
               "import api\n\ndef test_t():\n    limit = 3\n    assert len(api.cap(list(range(10)))) == limit\n", "h7")
    repo.write("helpers.py", "factor = 2\n")
    rm = repo.commit("refactor: drop helpers.limit (the use in api.py is left behind)")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "INSIDE code that still exists (api.py)" in r.err, r.text


def test_r2_target_gone_needs_the_reproducers_own_frame_and_the_deeper_class_is_named_separately():
    class R:
        def __init__(self, failure, verdict=ct.FAIL, sig="AttributeError", why=""):
            self.failure, self.verdict, self.signature, self.why, self.output = failure, verdict, sig, why, ""
    own = {"type": "AttributeError", "frame": "reproducer", "kind": "attr", "name": "x", "candidates": []}
    deep = dict(own, frame="deeper", frame_file="api.py")
    unknown = dict(own, frame="unknown")
    assert ct.target_gone(R(own), {})[0] is True and ct.deeper_failure(R(own), {}) is None
    for f in (deep, unknown):
        assert ct.target_gone(R(f), {})[0] is False and ct.deeper_failure(R(f), {}) == f
    assert ct.target_gone(R(dict(own, kind=None)), {})[0] is False                  # nothing exact named: not evidence
    assert ct.target_gone(R(dict(own, type="TypeError"), sig="TypeError"), {})[0] is False
    col = R(own, verdict=ct.ERROR, sig=None, why="1 collection error(s)")
    assert ct.target_gone(col, {})[0] is True
    assert ct.target_gone(R(None), {})[0] is False                                  # no structured failure at all


def test_r2_the_probe_reports_which_frame_raised_and_what_the_exception_says_is_missing(repo):
    repo.write("cache.py", CACHE_NOGET)
    repo.write("api.py", API_BUG)
    cases = {
        "deeper": ("import api\n\ndef test_t():\n    api.lookup_missing()\n", "deeper", "get", "Cache.get"),
        "own": ("import cache\n\ndef test_t():\n    cache.Cache().get('x')\n", "reproducer", "get", "Cache.get"),
        "module_attr": ("import cache\n\ndef test_t():\n    cache.nothing\n", "reproducer", "nothing", "nothing"),
        "import_from": ("from cache import Gone\n\ndef test_t():\n    pass\n", "reproducer", "Gone", "Gone"),
        "no_module": ("import nomodule\n\ndef test_t():\n    pass\n", "reproducer", "nomodule", None),
    }
    for name, (src, frame, missing, qual) in cases.items():
        repo.write(f"tests/bugs/test_{name}.py", GUARD + src)
        res = ct.run_reproducer(repo.path, {"kind": "pytest", "target": f"tests/bugs/test_{name}.py::test_t"})
        f = res.failure
        assert f and f["frame"] == frame and f["name"] == missing, (name, f)
        if qual:
            assert f["candidates"][0]["qualname"] == qual and f["candidates"][0]["file"] == "cache.py", (name, f)
        else:
            assert f["kind"] == "module" and f["candidates"] == []


# ---- R1: the one removal exit; the regression message never names it --------------------------------------------------
PR = ("class Prices:\n    def __init__(self):\n        self.d = {'a': 100}\n\n    def get(self, k):\n        return self.d[k]\n\n\n"
      "def discount(k, pct):\n    return Prices().get(k) * (100 - pct) / 100\n")
PR_BUG = PR.replace("(100 - pct)", "(100 + pct)")
PR_REG = ("class Prices:\n    def __init__(self):\n        self.d = {'a': 100}\n\n    def __getitem__(self, k):\n"
          "        return self.d[k]\n\n\ndef discount(k, pct):\n    return Prices()[k] * (100 - pct) / 100 - 1\n")
T_W = "import calc\n\ndef test_t():\n    total = calc.discount('a', 10)\n    assert total == 90\n"


def _regressed(repo):
    eid = _bug(repo, {"calc.py": PR_BUG}, T_W, "w1", fixed={"calc.py": PR})
    repo.write("calc.py", PR_REG)
    rm = repo.commit("refactor prices (also replaces Prices.get; regresses discount)")
    return eid, rm


def test_r1_w1_a_regression_is_never_routed_to_a_removal_exit_and_the_old_close_route_does_not_exist(repo):
    eid, rm = _regressed(repo)
    c = repo.ledger("check")
    assert c.rc == 1 and "(regression)" in c.text and f"reopen {eid}" in c.text and f"rerecord {eid}" in c.text, c.text
    for token in ("wontfix", "--removed-in", "--target-removed", "really was removed"):
        assert token not in c.text, (token, c.text)
    laundered = repo.ledger("close", eid, "--as", "wontfix", "--reason", "removed", "--removed-in", rm)
    assert laundered.rc == 2 and repo.entry(eid)["state"] == "closed-fixed"          # no such option any more
    plain = repo.ledger("close", eid, "--as", "wontfix", "--reason", "removed")
    assert plain.rc == 1 and repo.entry(eid)["state"] == "closed-fixed"
    forced = tomb(repo, eid, rm)
    assert forced.rc == 1 and not (repo.path / ".ledger/tombstones").exists(), forced.text
    assert "wontfix" not in forced.err and "AssertionError" in forced.err


def test_r1_w2_an_older_unrelated_removal_cannot_retire_a_regressed_bug(repo):
    eid = _bug(repo, {"calc.py": "def discount(x, pct):\n    return x * (100 + pct) / 100\n",
                      "report.py": "total = 0\n\n\ndef show():\n    return total\n"},
               "import calc\n\ndef test_t():\n    total = calc.discount(100, 10)\n    assert total == 90\n", "w2",
               fixed={"calc.py": "def discount(x, pct):\n    return x * (100 - pct) / 100\n"})
    repo.write("report.py", "def show():\n    return 0\n")
    old = repo.commit("report: drop the module total")
    repo.write("calc.py", "def discount(x, pct):\n    return x * (100 - pct) / 100 + 1\n")
    repo.commit("rounding change (regresses)")
    r = tomb(repo, eid, old)
    assert r.rc == 1 and "AssertionError" in r.err and "reopen" in r.err, r.text


def test_r1_w3_deleting_the_guards_pytestmark_elsewhere_is_no_removal_evidence(repo):
    eid = _bug(repo, {"calc.py": "def discount(x, pct):\n    return x * (100 + pct) / 100\n",
                      "tests/test_slow.py": "import pytest\n\npytestmark = pytest.mark.slow\n\n\ndef test_s():\n    assert True\n"},
               "import calc\n\ndef test_t():\n    assert calc.discount(100, 10) == 90\n", "w3",
               fixed={"calc.py": "def discount(x, pct):\n    return x * (100 - pct) / 100\n"})
    repo.write("tests/test_slow.py", "import pytest\n\n\ndef test_s():\n    assert True\n")
    old = repo.commit("tests: un-mark slow")
    repo.write("calc.py", "def discount(x, pct):\n    return x * (100 - pct) / 100 + 1\n")
    repo.commit("regresses")
    r = tomb(repo, eid, old)
    assert r.rc == 1 and not (repo.path / ".ledger/tombstones").exists(), r.text


def _hand_close(repo, eid, **extra):
    e = repo.entry(eid)
    e["history"].append({"at": "2026-12-15T00:00:00Z", "event": "closed", "from": "closed-fixed", "to": "closed-wontfix",
                         "commit": None, "reason": "removed", **extra})
    e["state"], e["close_reason"] = "closed-wontfix", "removed"
    repo.save_entry(e)


def test_r1_w4_w5_a_hand_edited_closed_event_hides_nothing_with_or_without_removed_in(repo):
    eid, rm = _regressed(repo)
    assert repo.ledger("check").rc == 1                                              # the regression is red before the edit
    for extra, expect in (({"removed_in": "deadbeef", "removed": ["x"]}, "carries removed_in/removed"),
                          ({}, "illegal transition")):
        git(repo.path, "checkout", "--", ".ledger")
        _hand_close(repo, eid, **extra)
        c = repo.ledger("check")
        assert c.rc == 1 and expect in c.text, (extra, c.text)
        assert repo.check_test().rc != 0                                              # also as the target repo's own test
    assert ("closed-fixed", "closed-wontfix") not in ct.LEGAL


# ---- R3: the commit must delete THAT definition; genuine removals are accepted and the default suite stays green -------
def _remove_and_check_green(repo, eid, rm):
    r = tomb(repo, eid, rm)
    assert r.rc == 0, r.text
    repo.commit("retire")
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0
    p = plain_pytest(repo)
    assert p.rc == 0, p.text                                                          # the deleted reproducer breaks no collection
    return json.loads((repo.path / f".ledger/tombstones/{eid}.json").read_text())


@pytest.mark.parametrize("fixed", [False, True], ids=["C1-open", "C2-closed-fixed"])
def test_r3_a_genuinely_removed_function_retires_an_open_or_a_fixed_bug_and_the_plain_suite_stays_green(repo, fixed):
    eid = _bug(repo, {"calc.py": "def discount(x, pct):\n    return x * (100 + pct) / 100\n"},
               "import calc\n\ndef test_t():\n    assert calc.discount(100, 10) == 90\n", "c1",
               fixed={"calc.py": "def discount(x, pct):\n    return x * (100 - pct) / 100\n"} if fixed else None)
    repo.write("calc.py", "VERSION = 2\n")
    rm = repo.commit("remove discount")
    c = repo.ledger("check")
    assert c.rc == 1 and f"tombstone {eid}" in c.text and "--target-removed" in c.text, c.text
    t = _remove_and_check_green(repo, eid, rm)
    assert t["removal"]["candidates"] == [{"file": "calc.py", "qualname": "discount"}] and t["removed_in"] == rm


def test_r3_a_removal_commit_that_deleted_something_else_is_refused_and_names_the_definition(repo):
    eid = _bug(repo, {"calc.py": "def discount(x, pct):\n    return x * (100 + pct) / 100\n", "other.py": "X = 1\n"},
               "import calc\n\ndef test_t():\n    assert calc.discount(100, 10) == 90\n", "c3")
    repo.write("other.py", "# gone\n")
    wrong = repo.commit("deletes only X")
    repo.write("calc.py", "VERSION = 2\n")
    repo.commit("remove discount")
    r = tomb(repo, eid, wrong)
    assert r.rc == 1 and "does not delete 'discount' from calc.py" in r.err, r.text


TRIVIAL = "def old_default():\n    return 0\n"


def test_r3_a_trivial_body_added_next_to_a_removed_trivial_body_is_not_a_rename(repo):
    """Two `return 0` bodies are alike by chance; only a non-trivial body added in the same commit is a rename."""
    eid = _bug(repo, {"calc.py": TRIVIAL + "\n\ndef other():\n    return 1\n"},
               "import calc\n\ndef test_t():\n    assert calc.old_default() == 1\n", "c4")
    repo.write("calc.py", "def new_default():\n    return 0\n\n\ndef other():\n    return 1\n")
    rm = repo.commit("remove old_default; add an unrelated function that also returns 0")
    assert tomb(repo, eid, rm).rc == 0


def test_r3_a_non_trivial_body_added_in_the_removal_commit_is_a_rename_and_names_rerecord(repo):
    body = "    total = 0\n    for i in range(3):\n        total += i * 2\n    return total\n"
    eid = _bug(repo, {"calc.py": f"def old_sum():\n{body}"},
               "import calc\n\ndef test_t():\n    assert calc.old_sum() == 5\n", "c5")
    repo.write("calc.py", f"def new_sum():\n{body}")
    rm = repo.commit("rename old_sum -> new_sum")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "a rename" in r.err and "rerecord" in r.err, r.text


def test_r3_an_inherited_method_removed_from_its_base_class_is_found_through_the_mro(repo):
    eid = _bug(repo, {"base.py": "class Base:\n    def rate(self):\n        return 0.2\n    def keep(self):\n        return 1\n",
                      "sub.py": "from base import Base\n\n\nclass Sub(Base):\n    pass\n"},
               "import sub\n\ndef test_t():\n    assert sub.Sub().rate() == 0.3\n", "c6")
    repo.write("base.py", "class Base:\n    def keep(self):\n        return 1\n")
    rm = repo.commit("Base.rate removed")
    t = _remove_and_check_green(repo, eid, rm)
    assert {"file": "base.py", "qualname": "Base.rate"} in t["removal"]["candidates"]


def test_r3_a_removed_name_in_a_from_import_and_a_removed_module_are_accepted(repo):
    eid = _bug(repo, {"calc.py": "def discount(x):\n    return x\n"},
               "from calc import discount\n\ndef test_t():\n    assert discount(2) == 3\n", "c7")
    repo.write("calc.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    t = _remove_and_check_green(repo, eid, rm)
    assert t["removal"]["kind"] == "name" and t["removal"]["name"] == "discount"


def test_r3_a_deleted_module_is_accepted_with_the_commit_that_deleted_that_file(repo):
    eid = _bug(repo, {"legacy.py": "def old():\n    return 1\n"},
               "import legacy\n\ndef test_t():\n    assert legacy.old() == 2\n", "c8")
    git(repo.path, "rm", "-q", "legacy.py")
    rm = repo.commit("delete legacy.py")
    t = _remove_and_check_green(repo, eid, rm)
    assert t["removal"]["kind"] == "module" and t["removal"]["name"] == "legacy"


def test_r3_a_removal_the_run_cannot_name_exactly_is_refused(repo):
    """A NameError names no defining file, so there is nothing exact to diff."""
    eid = _bug(repo, {"calc.py": "VALUE = 1\nOTHER = 1\n"}, "import calc\n\ndef test_t():\n    assert calc.OTHER == 1 and VALUE == 2\n", "c9")
    repo.write("calc.py", "OTHER = 1\n")
    rm = repo.commit("remove VALUE")
    r = tomb(repo, eid, rm)
    assert r.rc == 1, r.text                                  # refused (here: the NameError is the bug's own recorded failure)


def test_r3_round13_a_name_error_for_a_star_imported_name_is_diffed_against_the_star_imported_module(repo):
    """Review 12 item 8: closed-fixed removal behind `from calc import *` has a working exit (no dead end)."""
    eid = _bug(repo, {"calc.py": "VALUE = 1\n"}, "from calc import *\n\ndef test_t():\n    assert VALUE == 2\n", "c9s")
    repo.write("calc.py", "OTHER = 1\n")
    rm = repo.commit("remove VALUE")
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")
    assert check_in(repo, repo.path).rc == 0


def test_r3_the_regression_with_the_same_recorded_missing_attribute_is_the_bug_itself_not_a_removal(repo):
    """A bug recorded as 'object has no attribute get' that fails the same way again is a regression."""
    eid = _bug(repo, {"cache.py": CACHE_NOGET},
               "import cache\n\ndef test_t():\n    assert cache.Cache().get('a') == 1\n", "c10",
               fixed={"cache.py": CACHE})
    repo.write("cache.py", CACHE_NOGET)
    rm = repo.commit("get removed again")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "the bug itself" in r.err and f"reopen {eid}" in r.err, r.text


# ---- env drift, merges, commit names, headline ----------------------------------------------------------------------
from test_review9 import _add_bug  # noqa: E402
from test_review10 import check_in, clone, pytest_check_in  # noqa: E402


def test_envdrift_a_tombstone_that_cannot_be_judged_at_its_commit_in_a_fresh_clone_is_red_and_reattest_completes(repo, tmp_path):
    """A dependency upgrade (a module outside the repo drops an API) makes the adding commit unimportable today. Review 13:
    validation is STRICT: the check is RED (never a note) and `reattest` is the exit when the current code is fine."""
    ext = tmp_path / "ext"
    ext.mkdir()
    (ext / "extlib.py").write_text("def old_api(x):\n    return x\n")
    env = repo.env({"PYTHONPATH": f"{SKILL}:{ext}"})
    repo.write("calc.py", "from extlib import old_api\n\n\ndef add(a, b):\n    return old_api(a - b)\n")
    repo.write("tests/bugs/test_add.py", GUARD + "from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n")
    repo.commit("calc")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_add.py::test_add", env=env).rc == 0
    repo.commit("r")
    repo.write("calc.py", "from extlib import old_api\n\n\ndef add(a, b):\n    return old_api(a + b)\n")
    assert repo.ledger("fix", eid, env=env).rc == 0
    repo.commit("fix")
    assert repo.ledger("tombstone", eid, "--reason", "done", env=env).rc == 0
    repo.commit("tombstone")
    (ext / "extlib.py").write_text("def new_api(x):\n    return x\n")                      # extlib 2.0 drops old_api
    repo.write("calc.py", "from extlib import new_api\n\n\ndef add(a, b):\n    return new_api(a + b)\n")
    repo.commit("upgrade extlib")
    fresh = clone(repo, tmp_path, "fresh")
    c = sh([sys.executable, "-m", "bug_ledger", "check"], fresh, env=env)
    assert c.rc == 1 and "FAILS" in c.text or "fails with" in c.text or "cannot run here" in c.text, c.text
    assert f"reattest {eid}" in c.text, c.text
    assert pytest_check_in(repo, fresh, env=env).rc == 1
    # reattest runs the embedded reproducer HERE at HEAD (calc.py now uses new_api and passes): it writes an attestation
    r = sh([sys.executable, "-m", "bug_ledger", "reattest", eid], fresh, env=env)
    assert r.rc == 0 and f".ledger/attestations/{eid}.json" in r.out, r.text
    git(fresh, "config", "user.email", "t@example.test"); git(fresh, "config", "user.name", "t")
    git(fresh, "add", "-A"); git(fresh, "commit", "-qm", "attest")
    assert sh([sys.executable, "-m", "bug_ledger", "check"], fresh, env=env).rc == 0
    # the control: reattest refuses while the code really fails here (the old code regresses and still imports)
    repo.write("calc.py", "from extlib import new_api\n\n\ndef add(a, b):\n    return new_api(a - b)\n")
    repo.commit("regress")
    f2 = clone(repo, tmp_path, "fresh2")
    r2 = sh([sys.executable, "-m", "bug_ledger", "reattest", eid], f2, env=env)
    assert r2.rc == 1 and f"restore {eid}" in r2.err and not (f2 / ".ledger/attestations").exists(), r2.text


def test_tomb10b_a_tombstone_added_on_a_branch_and_merged_or_added_in_a_merge_is_judged_at_its_real_commit(repo, tmp_path):
    git(repo.path, "checkout", "-qb", "feat")
    eid = _add_bug(repo, fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("tombstone on the branch")
    git(repo.path, "checkout", "-q", "main")
    repo.write("other.py", "X = 2\n")
    repo.commit("main moves")
    git(repo.path, "merge", "--no-ff", "-q", "-m", "merge feat", "feat")
    assert check_in(repo, repo.path).rc == 0
    repo.write("calc.py", "def add_numbers(a, b):\n    return a + b\n")
    repo.commit("honest rename later")
    for name in ("m1", "m2"):
        assert check_in(repo, clone(repo, tmp_path, name)).rc == 0                           # no re-judging at later HEADs
    # added in the merge commit itself (carried in through a stash into `merge --no-commit`)
    git(repo.path, "checkout", "-qb", "feat2", "main")
    eid2 = _bug(repo, {"calc2.py": "def sub(a, b):\n    return a + b\n"},
                "import calc2\n\ndef test_t():\n    assert calc2.sub(5, 2) == 3\n", "m", fixed={"calc2.py": "def sub(a, b):\n    return a - b\n"})
    assert repo.ledger("tombstone", eid2, "--reason", "done").rc == 0
    git(repo.path, "stash", "-u", "-q")
    git(repo.path, "checkout", "-q", "main")
    repo.write("other.py", "X = 3\n")
    repo.commit("main moves again")
    git(repo.path, "merge", "--no-ff", "--no-commit", "feat2")
    git(repo.path, "stash", "pop", "-q")
    git(repo.path, "add", "-A")
    git(repo.path, "commit", "-qm", "merge feat2 (+ tombstone)")
    log = git(repo.path, "log", "-m", "--first-parent", "--diff-filter=A", "--format=%H", "--", f".ledger/tombstones/{eid2}.json")
    assert log.strip(), "git must find the merge as the adding commit"
    assert check_in(repo, repo.path).rc == 0
    repo.write("calc2.py", "def subtract(a, b):\n    return a - b\n")
    repo.commit("later rename")
    assert check_in(repo, clone(repo, tmp_path, "m3")).rc == 0


def test_tombstone_messages_name_the_commit_they_ran_at_never_head(repo):
    eid = _add_bug_regressed(repo)
    r = repo.ledger("tombstone", eid, "--reason", "x")
    assert r.rc == 1 and "reopen" in r.err, r.text
    # a hand-written tombstone (the CLI refuses, so write the file the way a person would) is judged where it was added
    _handwrite(repo, eid, real_sha=True)
    added = head(repo)
    c = repo.ledger("check")
    assert c.rc == 1 and " at HEAD" not in c.text, c.text
    assert f"FAILS at {added[:10]}" in c.text, c.text


def _add_bug_regressed(repo):
    repo.write("neg.py", "def neg(a):\n    return a\n")
    repo.write("tests/bugs/test_neg.py", GUARD + "import neg\n\ndef test_neg():\n    assert neg.neg(2) == -2\n")
    repo.commit("neg")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_neg.py::test_neg").rc == 0
    repo.commit("rep neg")
    repo.write("neg.py", "def neg(a):\n    return -a\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fix neg")
    repo.write("neg.py", "def neg(a):\n    return a\n")
    repo.commit("neg regresses")
    return eid


def test_headline_leads_with_the_total_and_its_split_and_never_reads_derived_now_zero_when_entries_are_cached(repo, tmp_path):
    from test_review9 import _brief_repo
    trace = tmp_path / "trace"
    trace.write_text("")
    env = repo.env({"TRACE": str(trace)})
    _brief_repo(repo, tmp_path, n=2)
    repo.ledger("session-brief", env=env)
    b = repo.ledger("session-brief", env=env)
    first = b.out.splitlines()[0]
    assert first.startswith("BUG LEDGER") and "2 open: 0 re-checked this session, 2 last known" in first, first
    assert "derived now: 0" not in b.out


# ---- review 10's behaviour-changing survivors, each with a scenario whose answer differs on the mutant ----------------
def test_n15_exclusive_names_from_the_environment_alone_make_an_entry_exclusive(repo):
    from test_review10 import _one_excl
    _one_excl(repo)                                                                       # no .ledger/config.json at all
    assert "not run at session start" not in repo.ledger("session-brief").out
    b = repo.ledger("session-brief", env=repo.env({"BUG_LEDGER_EXCLUSIVE_FIXTURES": "_reset_test_db"}))
    assert "not run at session start: uses the exclusive fixture _reset_test_db" in b.out, b.out


def test_n07_a_tombstone_is_judged_on_the_commit_that_added_it_not_on_uncommitted_edits(repo):
    eid = _add_bug(repo, fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("tombstone")
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")                          # an UNCOMMITTED regression
    c = repo.ledger("check")
    assert c.rc == 0, c.text                                                              # the tombstone was judged at its commit


def test_n22_an_uncommitted_edit_of_the_tombstone_is_judged_on_the_working_tree(repo):
    eid = _add_bug(repo, fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("tombstone")
    p = repo.path / f".ledger/tombstones/{eid}.json"
    t = json.loads(p.read_text())
    t["reason"] = "edited by hand"
    p.write_text(json.dumps(t, indent=2) + "\n")
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    c = repo.ledger("check")
    assert c.rc == 1 and "edited after the commit that added it" in c.text and "write-once" in c.text, c.text


def test_n04_a_tombstone_added_again_is_judged_at_its_newest_adding_commit(repo, tmp_path):
    eid = _add_bug(repo, fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    first = repo.commit("tombstone")
    git(repo.path, "revert", "--no-edit", first)                                           # the entry and its test come back
    repo.write("calc.py", "def add_numbers(a, b):\n    return a + b\n")                  # an honest rename
    repo.write("tests/bugs/test_add.py", GUARD + "from calc import add_numbers as add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    r = repo.ledger("rerecord", eid, "--reason", "add renamed to add_numbers", "--supersede")
    assert r.rc == 0, r.text
    repo.commit("rename + rerecord")
    t = repo.ledger("tombstone", eid, "--reason", "done again")
    assert t.rc == 0, t.text
    repo.commit("tombstone again")
    c = check_in(repo, clone(repo, tmp_path, "fresh"))
    assert c.rc == 0, c.text


def test_n06_tombstones_since_still_validates_a_tombstone_added_on_a_branch_that_is_not_an_ancestor(repo):
    git(repo.path, "checkout", "-qb", "feat")
    eid = _add_bug(repo, fixed=True)
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")                          # regressed, then tombstoned by hand
    repo.commit("regress")
    _handwrite(repo, eid, real_sha=True)
    assert check_in(repo, repo.path).rc == 1
    c = check_in(repo, repo.path, "--tombstones-since", "main")                           # CI: only what the branch adds
    assert c.rc == 1, c.text


@pytest.mark.parametrize("extra", [{"removed_in": "deadbeef"}, {"removed": ["x"]}], ids=["removed_in-alone", "removed-alone"])
def test_n10_n11_either_removal_key_on_a_hand_edited_closed_event_is_red(repo, extra):
    eid, _ = _regressed(repo)
    git(repo.path, "checkout", "--", ".ledger")
    _hand_close(repo, eid, **extra)
    c = repo.ledger("check")
    assert c.rc == 1 and "carries removed_in/removed" in c.text, c.text


def test_nb6_a_removal_commit_missing_from_a_shallow_clone_is_a_note_not_red(repo, tmp_path):
    eid = _bug(repo, {"calc.py": "def discount(x, pct):\n    return x * (100 + pct) / 100\n"},
               "import calc\n\ndef test_t():\n    assert calc.discount(100, 10) == 90\n", "sh")
    repo.write("calc.py", "VERSION = 2\n")
    rm = repo.commit("remove discount")
    for i in range(2):
        repo.write("filler.py", f"X = {i}\n")
        repo.commit(f"filler {i}")
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")                                                                 # HEAD: the tombstone's own commit
    fresh = clone(repo, tmp_path, "shallow", depth=2)
    assert sh(["git", "cat-file", "-e", rm], fresh).rc != 0                              # the removal commit is NOT in this clone
    c = check_in(repo, fresh)
    assert c.rc == 0 and f"removed_in {rm[:10]} is not in this shallow clone" in c.out, c.text
    assert check_in(repo, clone(repo, tmp_path, "full")).rc == 0                          # and green in a full clone
