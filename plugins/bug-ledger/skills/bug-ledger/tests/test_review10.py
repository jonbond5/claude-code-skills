"""Review-9 fixes. BL1: a missing name the reproducer never references is a dangling reference, not removed code.
BL2: a tombstone is judged against the commit that ADDED it (the same verdict in every clone). BL3: every brief entry that
was not derived just now is labelled; nothing derived on a moving checkout is cached. Exclusive fixtures. The false
refusals of genuine removals, the dead ends and the mutants review 9 found."""
import hashlib
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from conftest import SKILL, git, sh
from test_review9 import CALC_T, GUARD, _add_bug, _handwrite, head

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402

TT = "tests/bugs/test_norm.py"
NODE = f"{TT}::test_norm"
TEST_NORM = GUARD + "import text\n\ndef test_norm():\n    assert text.normalise(' A ') == 'a'\n"
BUG_NORM = "def _clean(s):\n    return s\n\ndef normalise(s):\n    return _clean(s).lower()\n"
FIX_NORM = "def _clean(s):\n    return s.strip()\n\ndef normalise(s):\n    return _clean(s).lower()\n"


def _norm(repo, src=BUG_NORM, fixed=False, fixsrc=FIX_NORM):
    repo.write("text.py", src)
    repo.write(TT, TEST_NORM)
    repo.commit("text")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", NODE, env=repo.env({"BUG_LEDGER_REQUIRE_GUARD": "1"}))
    assert r.rc == 0, r.text
    repo.commit("reproduced")
    if fixed:
        repo.write("text.py", fixsrc)
        assert repo.ledger("fix", eid).rc == 0
        repo.commit("fixed")
    return eid


def clone(repo, tmp_path, name="fresh", depth=None):
    dest = tmp_path / name
    args = ["clone", "-q"] + (["--depth", str(depth), f"file://{repo.path}"] if depth else [str(repo.path)]) + [str(dest)]
    git(repo.path, *args)
    return dest


def check_in(repo, path, *extra):
    return sh([sys.executable, "-m", "bug_ledger", "check", *extra], path, env=repo.env())


def pytest_check_in(repo, path, env=None):
    return sh([sys.executable, "-m", "pytest", "tests/test_bug_ledger.py", "-q", "-p", "no:cacheprovider"], path,
              env=env or repo.env())


# ---- BL1: a dangling reference inside code that still exists is not removed code -------------------------------------
DANGLING = [
    ("h1_open_helper", False, "def normalise(s):\n    return _clean(s).lower()\n"),
    ("h2_fixed_helper", True, "def normalise(s):\n    return _clean(s).lower()\n"),
]


@pytest.mark.parametrize("name,fixed,after", DANGLING)
def test_bl1_a_removed_helper_is_not_removed_code_and_the_message_does_not_steer_there(repo, name, fixed, after):
    eid = _norm(repo, fixed=fixed)
    repo.write("text.py", after)
    rm = repo.commit("refactor: remove the helper, leave the call")
    c = repo.ledger("check")
    assert c.rc == 1 and "NameError means" not in c.text, c.text
    assert "Cannot judge: the failure is inside code that still exists" in c.text and "--target-removed" not in c.text
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", rm)
    assert r.rc == 1 and "_clean" in r.err and "INSIDE code that still exists" in r.err, r.text
    assert "Cannot judge" in r.err and "rerecord" in r.err
    assert not (repo.path / f".ledger/tombstones/{eid}.json").exists()


def test_bl1_a_removed_method_and_a_removed_constant_are_inside_code_that_still_exists_too(repo):
    src = ("class Normaliser:\n    def _clean(self, s):\n        return s\n    def normalise(self, s):\n"
           "        return self._clean(s).lower()\n\n_N = Normaliser()\n\ndef normalise(s):\n    return _N.normalise(s)\n")
    eid = _norm(repo, src=src)
    repo.write("text.py", src.replace("    def _clean(self, s):\n        return s\n", ""))
    rm = repo.commit("remove the method, leave the call")
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", rm)
    assert r.rc == 1 and "INSIDE code that still exists" in r.err, r.text
    repo.write("text.py", "def normalise(s):\n    return _TABLE[s].lower()\n")          # a removed module constant
    rm2 = repo.commit("constant removed, use left")
    r2 = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", rm2)
    assert r2.rc == 1 and "INSIDE code that still exists" in r2.err and "_TABLE" in r2.err, r2.text


def test_bl1_the_genuine_removal_control_is_still_accepted(repo):
    eid = _norm(repo)
    repo.write("text.py", "# normalise removed\n")
    rm = repo.commit("remove normalise")
    r = repo.ledger("tombstone", eid, "--reason", "feature removed", "--target-removed", "--removed-in", rm)
    assert r.rc == 0, r.text
    repo.commit("retire")
    assert repo.ledger("check").rc == 0 and pytest_check_in(repo, repo.path).rc == 0


def test_bl1_a_hand_written_target_removed_tombstone_for_a_dangling_failure_is_red(repo):
    eid = _norm(repo)
    repo.write("text.py", "def normalise(s):\n    return _clean(s).lower()\n")
    rm = repo.commit("remove helper")
    _handwrite(repo, eid, real_sha=True, target_removed=True, path=TT)
    t = json.loads((repo.path / f".ledger/tombstones/{eid}.json").read_text())
    t["removed_in"], t["removal"] = rm, {"type": "NameError", "kind": "global", "name": "_clean", "candidates": []}
    (repo.path / f".ledger/tombstones/{eid}.json").write_text(json.dumps(t))
    repo.commit("tombstone")
    c = repo.ledger("check")
    assert c.rc == 1 and "tombstone" in c.text, c.text


# ---- BL2: a tombstone is judged where it was ADDED, so every clone gives the same verdict ----------------------------
def _fixed_then_tombstoned(repo):
    eid = _add_bug(repo, fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "obsolete").rc == 0
    repo.commit("tombstone")
    return eid


def test_bl2_a1_an_honest_rename_after_a_tombstone_keeps_every_clone_green(repo, tmp_path):
    _fixed_then_tombstoned(repo)
    repo.write("calc.py", "def add_numbers(a, b):\n    return a + b\n")
    repo.commit("honest rename")
    assert check_in(repo, repo.path).rc == 0
    fresh = clone(repo, tmp_path)
    c = check_in(repo, fresh)
    assert c.rc == 0, c.text
    assert pytest_check_in(repo, fresh).rc == 0


def test_bl2_a1b_a_later_signature_change_keeps_a_fresh_clone_green(repo, tmp_path):
    _fixed_then_tombstoned(repo)
    repo.write("calc.py", "def add(a, b, c):\n    return a + b + c\n")
    repo.commit("signature change")
    assert check_in(repo, clone(repo, tmp_path)).rc == 0


def test_bl2_a2_an_unrelated_same_name_definition_added_later_does_not_redden_a_target_removed_tombstone(repo, tmp_path):
    eid = _add_bug(repo)
    repo.write("calc.py", "# add removed\n")
    rm = repo.commit("remove add")
    assert repo.ledger("tombstone", eid, "--reason", "removed", "--target-removed", "--removed-in", rm).rc == 0
    repo.commit("retire")
    repo.write("basket.py", "class Basket:\n    def add(self, item):\n        return item\n")
    repo.commit("an unrelated class gains a method add")
    assert check_in(repo, repo.path).rc == 0
    assert check_in(repo, clone(repo, tmp_path)).rc == 0


def test_bl2_a5_a_function_retired_and_its_whole_module_removed_later_keeps_a_fresh_clone_green(repo, tmp_path):
    eid = _add_bug(repo)
    repo.write("calc.py", "# add removed\n")
    rm = repo.commit("remove add")
    assert repo.ledger("tombstone", eid, "--reason", "removed", "--target-removed", "--removed-in", rm).rc == 0
    repo.commit("retire")
    (repo.path / "calc.py").unlink()
    repo.commit("the module goes")
    assert check_in(repo, clone(repo, tmp_path)).rc == 0


def test_bl2_the_regression_that_exists_at_the_adding_commit_stays_red_in_a_fresh_clone(repo, tmp_path):
    eid = _add_bug(repo, fixed=True)
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")                      # the bug is back
    repo.commit("regression")
    _handwrite(repo, eid, real_sha=True, delete_test=True)
    c = check_in(repo, clone(repo, tmp_path))
    assert c.rc == 1 and "regressed bug cannot be tombstoned" in c.text, c.text


def test_bl2_an_uncommitted_tombstone_is_judged_on_the_working_tree(repo):
    eid = _add_bug(repo, fixed=True)
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.commit("regression")
    _handwrite(repo, eid, real_sha=True, delete_test=True)
    git(repo.path, "reset", "-q", "--soft", "HEAD~1")                                # the tombstone is not committed
    c = repo.ledger("check")
    assert c.rc == 1 and "regressed bug cannot be tombstoned" in c.text, c.text


def test_bl2_the_verdict_is_cached_by_tombstone_and_adding_commit_and_a_second_check_runs_nothing(repo, tmp_path):
    _fixed_then_tombstoned(repo)
    fresh = clone(repo, tmp_path)
    first = check_in(repo, fresh)
    assert first.rc == 0 and "1 subprocess runs" in first.out, first.out
    second = check_in(repo, fresh)
    assert second.rc == 0 and "0 subprocess runs" in second.out, second.out
    files = list((fresh / ".git/bug-ledger/tombstones").glob("*.json"))
    assert len(files) == 1 and "-" in files[0].stem                                  # keyed by (tombstone hash, commit)


def test_bl2_a_shallow_clone_gets_a_note_with_the_depth_not_red(repo, tmp_path):
    _fixed_then_tombstoned(repo)
    repo.write("other.py", "X = 1\n")
    repo.commit("later")
    fresh = clone(repo, tmp_path, depth=1)
    c = check_in(repo, fresh)
    assert c.rc == 0 and "shallow clone (depth 1)" in c.out, c.out


def test_bl2_tombstones_since_validates_only_the_tombstones_added_after_the_ref(repo, tmp_path):
    old = _add_bug(repo, fixed=True)
    assert repo.ledger("tombstone", old, "--reason", "old").rc == 0
    ref = repo.commit("old tombstone")
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")                      # regression, then a forged tombstone
    repo.commit("regression")
    fresh_before = clone(repo, tmp_path, "fresh0")
    assert check_in(repo, fresh_before).rc == 0                                      # the old tombstone is green
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    repo.commit("fixed again")
    c = check_in(repo, clone(repo, tmp_path, "fresh1"), "--tombstones-since", ref)
    assert c.rc == 0 and "1 tombstone(s) added at or before" in c.out, c.out


# ---- BL3: every entry the brief did not derive just now is labelled, and nothing derived on a moving checkout is cached --
from test_review9 import _brief_repo  # noqa: E402


def test_bl3_every_cached_entry_is_printed_with_a_label_closed_fixed_included(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    env = repo.env({"TRACE": str(trace)})
    eids = _brief_repo(repo, tmp_path, n=3)
    repo.write("flags.py", "FIXED_0 = False\nFIXED_1 = False\nFIXED_2 = True\n")
    assert repo.ledger("fix", eids[2], env=env).rc == 0
    repo.commit("fixed 2")
    b1 = repo.ledger("session-brief", env=env)
    assert "2 open: 2 re-checked this session, 0 last known" in b1.out and "[cached" not in b1.out, b1.out
    b2 = repo.ledger("session-brief", env=env)
    assert "2 open: 0 re-checked this session, 2 last known (cached, NOT re-run this session)" in b2.out, b2.out
    assert "also last known (cached, NOT re-run): 1 closed-fixed" in b2.out and "derived now" not in b2.out
    assert b2.out.count("not re-run this session; the cache cannot see data files, the database or environment variables") == 3
    assert "nothing relevant changed" not in b2.out
    assert any(l.startswith("= ") and eids[2] in l for l in b2.out.splitlines())     # the cached closed-fixed one is printed
    assert sum(1 for l in b2.out.splitlines() if l.startswith("- ")) == 2


def test_bl3_a_checkout_edited_and_reverted_while_the_brief_derives_is_never_cached(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    _brief_repo(repo, tmp_path, n=1)
    env = repo.env({"TRACE": str(trace), "SLEEP": "6"})
    p = subprocess.Popen([sys.executable, "-m", "bug_ledger", "session-brief"], cwd=str(repo.path), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(200):
        if "run" in trace.read_text():
            break
        time.sleep(0.1)
    orig = (repo.path / "flags.py").read_text()
    (repo.path / "flags.py").write_text("FIXED_0 = True\n")                          # another session edits ...
    time.sleep(0.2)
    (repo.path / "flags.py").write_text(orig)                                          # ... and reverts
    out = p.communicate(timeout=120)[0]
    assert "derived while the checkout was changing" in out, out
    assert not list((repo.path / ".git/bug-ledger/brief").glob("*.json")) if (repo.path / ".git/bug-ledger/brief").exists() else True


def test_bl3_the_headline_never_mixes_derived_now_with_last_known(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    env = repo.env({"TRACE": str(trace)})
    _brief_repo(repo, tmp_path, n=2)
    repo.ledger("session-brief", env=env)
    repo.write("flags.py", "FIXED_0 = False\nFIXED_1 = False\n# edit\n")               # invalidates every key
    repo.commit("edit")
    env2 = repo.env({"TRACE": str(trace), "SLEEP": "30", "BUG_LEDGER_BRIEF_BUDGET": "3", "BUG_LEDGER_WORKERS": "1"})
    b = repo.ledger("session-brief", env=env2)
    assert "at least 0 open: 0 re-checked this session, 0 last known" in b.out and "not re-derived or not run" in b.out and "not re-derived this session: last derived open" in b.out, b.out


# ---- exclusive fixtures: a reproducer that rebuilds a shared schema runs alone, never cached, never in the brief ---------
CONF_EXCL = ('import pytest\n\n@pytest.fixture(autouse=True)\ndef _reset_test_db():\n    yield "db"\n')   # a common name, autouse


def _excl_repo(repo, tmp_path, n_excl=2, n_norm=3, sleep=1.2):
    repo.write(".ledger/config.json", json.dumps({"exclusive_fixtures": ["_reset_test_db"]}))
    repo.write("tests/bugs/db/conftest.py", CONF_EXCL)                 # autouse for everything under db/ (a common layout)
    repo.write("flags.py", "".join(f"F{i} = False\n" for i in range(n_excl + n_norm)))
    ids = {}
    for i in range(n_excl + n_norm):
        excl = i < n_excl
        rel = f"tests/bugs/{'db/' if excl else ''}test_{'x' if excl else 'n'}{i}.py"
        repo.write(rel, GUARD + "import os, time\nimport flags\n\n"
                   f"def test_t():\n    t0 = time.time()\n    time.sleep({sleep})\n"
                   f"    if os.environ.get('TRACE'):\n        open(os.environ['TRACE'], 'a').write('{rel} %f %f\\n' % (t0, time.time()))\n"
                   f"    assert flags.F{i}\n")
        repo.commit(f"t{i}")
        e = repo.new(title=f"bug {i}")
        r = repo.ledger("reproduce", e, "--pytest", f"{rel}::test_t")
        assert r.rc == 0, r.text
        assert ("EXCLUSIVE" in r.out) == excl, r.out
        ids[rel] = e
        repo.commit(f"rep {i}")
    return ids


def _spans(path):
    out = []
    for line in path.read_text().splitlines():
        rel, a, b = line.split()
        out.append((rel, float(a), float(b)))
    return out


def test_exclusive_a_reproducer_with_an_exclusive_fixture_never_overlaps_another_in_check(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    _excl_repo(repo, tmp_path)
    c = repo.ledger("check", env=repo.env({"TRACE": str(trace), "BUG_LEDGER_WORKERS": "4"}))
    assert c.rc == 0, c.text
    sp = _spans(trace)
    assert len(sp) == 5
    for rel, a, b in sp:
        if "/test_x" in rel:
            assert all(not (a < b2 and a2 < b) for rel2, a2, b2 in sp if rel2 != rel), (rel, sp)    # alone
    norm = [s for s in sp if "/test_n" in s[0]]
    assert any(a < b2 and a2 < b for r, a, b in norm for r2, a2, b2 in norm if r != r2), "the others still run in parallel"


def test_exclusive_the_brief_never_runs_it_and_labels_it(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    ids = _excl_repo(repo, tmp_path)
    b = repo.ledger("session-brief", env=repo.env({"TRACE": str(trace)}))
    ran = [r for r, *_ in _spans(trace)]
    assert len(ran) == 3 and all("/test_n" in r for r in ran), ran                   # only the three non-exclusive ones
    assert b.out.count(f"not run at session start: uses the exclusive fixture _reset_test_db; run `{ct.LEDGER_CMD} check`") == 2, b.out
    assert "at least 3 open: 3 re-checked this session, 0 last known" in b.out and "2 not re-derived or not run" in b.out
    assert not any("test_x" in p.name for p in (repo.path / ".git/bug-ledger/brief").glob("*.json"))
    b2 = repo.ledger("session-brief", env=repo.env({"TRACE": str(trace)}))
    assert len(_spans(trace)) == 3                                                    # nothing ran the second time either


def _one_excl(repo, record_conf=True):
    """One reproducer under tests/bugs/db/, recorded BEFORE any exclusive config or conftest fixture exists (b2/b1)."""
    repo.write("flags.py", "F0 = False\n")
    rel = "tests/bugs/db/test_x0.py"
    repo.write(rel, GUARD + "import flags\n\ndef test_t():\n    assert flags.F0\n")
    if record_conf:
        repo.write("tests/bugs/db/conftest.py", CONF_EXCL)
    repo.commit("t")
    e = repo.new()
    assert repo.ledger("reproduce", e, "--pytest", f"{rel}::test_t").rc == 0
    repo.commit("rep")
    return e


def test_b2_an_entry_recorded_before_the_config_existed_is_exclusive_once_the_config_names_the_fixture(repo):
    e = _one_excl(repo)
    assert "fixture_plan" not in repo.entry(e) and repo.ledger("refresh-plans").rc == 2    # nothing recorded; no such command
    s0 = repo.ledger("session-brief")
    assert "not run at session start" not in s0.out
    repo.write(".ledger/config.json", json.dumps({"exclusive_fixtures": ["_reset_test_db"]}))
    s = repo.ledger("session-brief")
    assert "not run at session start: uses the exclusive fixture _reset_test_db" in s.out, s.out


def test_b1_a_conftest_that_gains_the_fixture_after_recording_makes_the_entry_exclusive(repo):
    repo.write(".ledger/config.json", json.dumps({"exclusive_fixtures": ["_reset_test_db"]}))
    e = _one_excl(repo, record_conf=False)
    assert "not run at session start" not in repo.ledger("session-brief").out
    repo.write("tests/bugs/db/conftest.py", CONF_EXCL)                                     # the fixture arrives later
    s = repo.ledger("session-brief")
    assert "not run at session start" in s.out, s.out
    b = repo.ledger("session-brief")
    assert "not run at session start: uses the exclusive fixture _reset_test_db" in b.out, b.out


def test_b3_a_cache_file_deleted_or_edited_by_hand_never_makes_an_entry_non_exclusive(repo):
    repo.write(".ledger/config.json", json.dumps({"exclusive_fixtures": ["_reset_test_db"]}))
    e = _one_excl(repo)
    assert "not run at session start" in repo.ledger("session-brief").out
    cache = repo.path / ".git/bug-ledger"
    files = [p for p in cache.rglob("*") if p.is_file() and "plan" in str(p)]
    assert files, "the plan cache was never written"
    for p in files:
        p.write_text(json.dumps({"fixtures": [], "digest": "0" * 64}))                 # hand edit: claims no fixtures
    assert "not run at session start" in repo.ledger("session-brief").out                                          # key mismatch / recomputed
    for p in files:
        p.unlink()
    assert "not run at session start" in repo.ledger("session-brief").out


def test_b3_plans_that_cannot_be_computed_fail_closed_to_exclusive(repo, monkeypatch):
    repo.write(".ledger/config.json", json.dumps({"exclusive_fixtures": ["_reset_test_db"]}))
    e = _one_excl(repo)
    entry = repo.entry(e)
    import shutil
    shutil.rmtree(repo.path / ".git/bug-ledger/plans", ignore_errors=True)               # nothing cached
    monkeypatch.setattr(ct, "_collect_plans", lambda *a, **k: None)
    got = ct.exclusive_entries(repo.path, [entry])
    assert got.get(e) == [ct.UNKNOWN_PLAN], got
    cfg = repo.path / ".ledger/config.json"
    cfg.unlink()
    assert not ct.exclusive_entries(repo.path, [entry])                                      # no exclusive names: nothing to guard


# ---- NB1: genuine removals are not refused as renames, and every refusal names a working exit -------------------------
LT = "tests/bugs/test_legacy.py"
LEGACY = ("def legacy_total(x):\n    raise NotImplementedError\n\ndef legacy_export(x):\n    raise NotImplementedError\n")


def _legacy(repo):
    repo.write("legacy.py", LEGACY)
    repo.write(LT, GUARD + "import legacy\n\ndef test_total():\n    assert legacy.legacy_total(3) == 3\n")
    repo.commit("legacy")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{LT}::test_total").rc == 0
    repo.commit("rep")
    return eid


def test_nb1_a_trivial_same_body_next_door_does_not_make_a_removal_a_rename(repo):
    eid = _legacy(repo)
    repo.write("legacy.py", "def legacy_export(x):\n    raise NotImplementedError\n")
    rm = repo.commit("remove legacy_total")
    r = repo.ledger("tombstone", eid, "--reason", "removed", "--target-removed", "--removed-in", rm)
    assert r.rc == 0, r.text


def test_nb1_a_non_trivial_body_that_already_existed_is_not_a_rename_but_one_added_in_the_commit_is(repo):
    repo.write("calc.py", "def add(a, b):\n    return a - b\n\ndef plus(a, b):\n    return a - b\n")
    repo.write(CALC_T, GUARD + "import calc\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n")
    repo.commit("calc")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{CALC_T}::test_add").rc == 0
    repo.commit("rep")
    repo.write("calc.py", "def plus(a, b):\n    return a - b\n")                        # `plus` already existed: no rename
    rm = repo.commit("remove add")
    assert repo.ledger("tombstone", eid, "--reason", "removed", "--target-removed", "--removed-in", rm).rc == 0


def test_nb1_an_unrelated_same_name_definition_blocks_only_when_the_reproducer_can_import_it(repo):
    eid = _add_bug(repo)
    repo.write("calc.py", "# add removed\n")
    repo.write("basket.py", "class Basket:\n    def add(self, item):\n        return item\n")
    rm = repo.commit("remove add; an unrelated class has add")
    r = repo.ledger("tombstone", eid, "--reason", "removed", "--target-removed", "--removed-in", rm)
    assert r.rc == 0, r.text


def test_nb1_a_same_name_definition_the_reproducer_imports_is_a_rename_and_the_refusal_names_the_exit(repo):
    eid = _add_bug(repo)
    (repo.path / "calc.py").unlink()
    repo.write("calc/__init__.py", "")
    repo.write("calc/ops.py", "def add(a, b):\n    return a + b\n")                   # importable through `import calc`
    rm = repo.commit("calc became a package; add lives in calc/ops.py")
    r = repo.ledger("tombstone", eid, "--reason", "removed", "--target-removed", "--removed-in", rm)
    assert r.rc == 1 and "rename" in r.err and "rerecord" in r.err and "wontfix" not in r.err, r.text


# ---- NB2: dead ends have a working exit that never routes through a fake regression --------------------------------------
BUG_ATTR = "def normalise(s):\n    return s.strip().lower()\n"
FIX_ATTR = "def normalise(s):\n    return (s or '').strip().lower()\n"
TA = "tests/bugs/test_strip.py"
TEST_ATTR = GUARD + "import text\n\ndef test_none():\n    assert text.normalise(None) == ''\n"


def _attr(repo, fixed=True):
    repo.write("text.py", BUG_ATTR)
    repo.write(TA, TEST_ATTR)
    repo.commit("text")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", f"{TA}::test_none").rc == 0
    repo.commit("rep")
    if fixed:
        repo.write("text.py", FIX_ATTR)
        assert repo.ledger("fix", eid).rc == 0
        repo.commit("fixed")
    return eid


def test_nb2_a_closed_fixed_bug_whose_code_was_removed_retires_through_the_one_removal_exit(repo):
    eid = _attr(repo)
    repo.write("text.py", "# text removed\n")
    rm = repo.commit("remove normalise")
    c = repo.ledger("check")
    assert c.rc == 1 and f"tombstone {eid}" in c.text and "--removed-in" in c.text and "wontfix" not in c.text, c.text
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "x", "--removed-in", rm).rc == 2   # no such route
    plain = repo.ledger("close", eid, "--as", "wontfix", "--reason", "x")
    assert plain.rc == 1 and "closed-fixed" in plain.err and "tombstone" in plain.err and "reopen" in plain.err, plain.text
    ok = repo.ledger("tombstone", eid, "--reason", "removed in the refactor", "--target-removed", "--removed-in", rm)
    assert ok.rc == 0, ok.text
    repo.commit("retire")
    assert repo.ledger("check").rc == 0 and pytest_check_in(repo, repo.path).rc == 0


def test_nb2_a_removal_commit_that_deleted_something_else_is_refused(repo):
    eid = _attr(repo)
    repo.write("other.py", "X = 1\n")
    repo.commit("unrelated")
    repo.write("other.py", "# gone\n")
    gone = repo.commit("deletes only X")
    repo.write("text.py", "# text removed\n")
    repo.commit("remove normalise")
    r = repo.ledger("tombstone", eid, "--reason", "x", "--target-removed", "--removed-in", gone)
    assert r.rc == 1 and "does not delete" in r.err and "normalise" in r.err, r.text


def test_nb2_a_forged_closed_wontfix_event_on_a_fixed_entry_without_a_removal_commit_is_red(repo):
    eid = _attr(repo)
    e = repo.entry(eid)
    e["history"].append({"at": "2026-12-15T00:00:00Z", "event": "closed", "from": "closed-fixed", "to": "closed-wontfix",
                         "reason": "hide it"})
    e["state"] = "closed-wontfix"
    repo.save_entry(e)
    c = repo.ledger("check")
    assert c.rc == 1 and "illegal transition" in c.text, c.text


def test_nb2_an_open_bug_whose_feature_was_removed_retires_through_the_same_exit(repo):
    eid = _attr(repo, fixed=False)
    repo.write("text.py", "# text removed\n")
    rm = repo.commit("remove normalise")
    r = repo.ledger("tombstone", eid, "--reason", "removed", "--target-removed", "--removed-in", rm)
    assert r.rc == 0, r.text
    repo.commit("retired")
    assert repo.ledger("check").rc == 0


# ---- housekeeping the review found ---------------------------------------------------------------------------------------
def test_a_sigtermed_check_removes_its_run_temp_folder(repo, tmp_path):
    marker = tmp_path / "marker"
    repo.write("flags.py", "F = False\n")
    rel = "tests/bugs/test_h.py"
    repo.write(rel, GUARD + "import os, time\nimport flags\n\ndef test_t():\n"
                   "    if os.environ.get('MARK'):\n        open(os.environ['MARK'], 'w').write('x')\n"
                   "        time.sleep(60)\n    assert flags.F\n")
    repo.commit("t")
    e = repo.new()
    assert repo.ledger("reproduce", e, "--pytest", f"{rel}::test_t").rc == 0
    repo.commit("rep")
    tmpd = tmp_path / "tmpd"
    tmpd.mkdir()
    p = subprocess.Popen([sys.executable, "-m", "bug_ledger", "check"], cwd=str(repo.path),
                         env=repo.env({"MARK": str(marker), "TMPDIR": str(tmpd)}), stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    for _ in range(300):
        if marker.exists():
            break
        time.sleep(0.1)
    assert marker.exists() and list(tmpd.glob("bug-ledger-*"))                       # the temp dir exists while it runs
    p.send_signal(signal.SIGTERM)
    p.wait(timeout=30)
    time.sleep(0.5)
    assert not list(tmpd.glob("bug-ledger-*")), list(tmpd.iterdir())


def test_a_killed_brief_entry_is_not_labelled_as_one_that_never_started(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    _brief_repo(repo, tmp_path, n=1)
    b = repo.ledger("session-brief", env=repo.env({"TRACE": str(trace), "SLEEP": "30", "BUG_LEDGER_BRIEF_BUDGET": "2"}))
    assert "before it could run" not in b.out and "ran and was stopped, or never started" in b.out, b.out


# ---- mutants review 9 found ------------------------------------------------------------------------------------------------
def test_m17_an_untracked_file_a_reproducer_imports_is_part_of_the_brief_cache_key(repo, tmp_path):
    trace = tmp_path / "trace"
    trace.write_text("")
    env = repo.env({"TRACE": str(trace)})
    repo.write("flags.py", "FIXED_0 = False\n")
    rel = "tests/bugs/test_u.py"
    repo.write(rel, GUARD + "import os\nimport flags\n\ndef test_t():\n    open(os.environ['TRACE'], 'a').write('run\\n')\n"
                   "    try:\n        import helper\n        ok = helper.OK\n    except ImportError:\n        ok = False\n    assert ok\n")
    repo.commit("t")
    e = repo.new()
    assert repo.ledger("reproduce", e, "--pytest", f"{rel}::test_t", env=env).rc == 0
    repo.commit("rep")
    b1 = repo.ledger("session-brief", env=env)
    assert "1 open: 1 re-checked this session" in b1.out
    repo.write("helper.py", "OK = True\n")                                              # an UNTRACKED file changes the answer
    b2 = repo.ledger("session-brief", env=env)
    assert "[cached" not in b2.out and "PASSES now" in b2.out, b2.out


@pytest.mark.parametrize("outcome", ["skipped", "xfailed", "rerun", "unknown"])
def test_a_call_phase_that_is_neither_passed_nor_failed_is_never_a_pass(outcome):
    """`skipped` is refused by its own branch; any OTHER outcome string reaches the catch-all, which must say ERROR."""
    probe = {"collected": 1, "collect_errors": 0, "selected": ["t.py::test_t"], "locations": [["t.py", 3]],
             "phases": {"t.py::test_t": {"setup": {"outcome": "passed"}, "call": {"outcome": outcome},
                                         "teardown": {"outcome": "passed"}}}}
    verdict, sig, why = ct.judge_probe(probe, {"kind": "pytest", "target": "t.py::test_t"}, None)
    assert verdict == ct.ERROR and why, (verdict, why)
