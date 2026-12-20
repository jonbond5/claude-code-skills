"""Review 12 fixes (round 13): B1 no legacy closed event, B2 retirements derived from git, B3 external-module rule,
B4 rerecord never a removal, env fingerprint, hook race, same-name rule, suite temp hygiene, regressions.py."""
import json
import os
import subprocess
import sys

import pytest

from conftest import HOOK, SKILL, git, sh
from test_review9 import GUARD, _handwrite, head
from test_review10 import check_in, clone, pytest_check_in
from test_review12 import _bug, plain_pytest, tomb
from test_review13 import DISC, FIXD, T_D, _shop

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402


def _readd(repo, eid, t, msg):
    """A tombstone is write-once: a hand-written variant is committed by deleting the file and adding the new content."""
    f = repo.path / f".ledger/tombstones/{eid}.json"
    f.unlink()
    repo.commit("rm tombstone")
    f.write_text(json.dumps(t, indent=2) + "\n")
    return repo.commit(msg)


def _commit_at(repo, msg, date):
    git(repo.path, "add", "-A")
    r = sh(["git", "commit", "-qm", msg], repo.path, env=repo.env({"GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date}))
    assert r.rc == 0, r.text
    return git(repo.path, "rev-parse", "HEAD")


# ---- B1: no hand-edited closed event hides a regression; legacy tombstones are validated like current ones -------------
def test_b1_w4b_a_closed_event_with_a_real_removed_in_plus_the_state_field_is_red_on_every_surface(repo, tmp_path):
    eid = _shop(repo, "w4", fixed=True)
    repo.write("shop.py", DISC)                                           # regressed: discount(100, 10) == 110.0
    rm = repo.commit("regress")
    e = repo.entry(eid)
    e["history"].append({"at": "2026-12-15T00:00:00+00:00", "event": "closed", "from": "closed-fixed",
                         "to": "closed-wontfix", "reason": "gone", "removed": ["discount"], "removed_in": rm})
    e["state"] = "closed-wontfix"
    repo.save_entry(e)
    repo.commit("hand edit: one event + the state field")
    c = repo.ledger("check")
    assert c.rc == 1 and "removed_in" in c.text, c.text
    assert pytest_check_in(repo, repo.path).rc == 1
    f = check_in(repo, clone(repo, tmp_path))
    assert f.rc == 1 and "removed_in" in f.text, f.text


def test_b1_a_legacy_format_tombstone_of_a_moved_function_is_not_accepted_as_written(repo, tmp_path):
    eid = _shop(repo, "lg", fixed=True)
    repo.write("shop.py", "VERSION = 1\n")
    repo.write("pricing.py", DISC.replace("100 + pct", "100 - pct"))     # the function MOVED
    mv = repo.commit("move discount to pricing.py")
    _handwrite(repo, eid, real_sha=True, target_removed=True, path="tests/bugs/test_lg.py")
    t = json.loads((repo.path / f".ledger/tombstones/{eid}.json").read_text())
    t["removed_in"], t["removal_symbol"] = mv, ["attr", "discount"]
    _readd(repo, eid, t, "legacy-format tombstone for the move")
    for where, c in (("local", repo.ledger("check")), ("fresh", check_in(repo, clone(repo, tmp_path, "f2"))),
                     ("pytest", pytest_check_in(repo, repo.path))):
        assert c.rc == 1, (where, c.text)
    assert "a move or a rename" in repo.ledger("check").text


def test_b1_a_legacy_format_tombstone_of_a_genuine_removal_is_accepted_after_re_validation(repo):
    eid = _shop(repo, "lg2", fixed=True)
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    _handwrite(repo, eid, real_sha=True, target_removed=True, path="tests/bugs/test_lg2.py")
    t = json.loads((repo.path / f".ledger/tombstones/{eid}.json").read_text())
    t["removed_in"], t["removal_symbol"] = rm, ["attr", "discount"]
    _readd(repo, eid, t, "legacy-format tombstone for the removal")
    c = repo.ledger("check")
    assert c.rc == 0 and "re-validated like a current one" in c.text, c.text


# ---- B2: the retirements list is derived from git, never emptied or truncated -----------------------------------------
def _retire_all(repo, eids, reason="no longer needed"):
    for e in eids:
        r = repo.ledger("tombstone", e, "--reason", reason)
        assert r.rc == 0, r.text


def test_b2_da_a_backdated_deleted_at_field_does_not_remove_a_retirement_from_the_list(repo):
    eid = _shop(repo, "da", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    p = repo.path / f".ledger/tombstones/{eid}.json"
    t = json.loads(p.read_text())
    t["deleted_at"] = "2026-10-01T00:00:00+00:00"
    p.write_text(json.dumps(t, indent=2) + "\n")
    repo.commit("tombstone with a backdated deleted_at")
    b = repo.ledger("session-brief")
    assert "RETIREMENTS (last 30 days, 1)" in b.out and eid in b.out, b.out


def test_b2_the_window_comes_from_the_adding_commits_committer_date(repo):
    eid = _shop(repo, "old", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    _commit_at(repo, "retire long ago", "2026-09-01T00:00:00+00:00")
    env = repo.env({"BUG_LEDGER_RECENT_COMMITS": "0"})            # the date window alone (the commit window is tested in test_review15)
    assert eid not in repo.ledger("session-brief", env=env).out and eid not in repo.ledger("retirements", env=env).out
    assert eid in repo.ledger("retirements", "--days", "400", env=env).out


def test_b2_an_uncommitted_tombstone_counts_as_now(repo):
    eid = _shop(repo, "unc", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    assert eid in repo.ledger("session-brief").out


def test_b2_n11b_every_retirement_is_counted_and_the_removal_claim_is_listed_first(repo):
    cands = [repo.new(title=f"c{i}") for i in range(10)]
    real = _shop(repo, "real")
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    assert tomb(repo, real, rm).rc == 0
    _commit_at(repo, "the removal retirement, 10 days ago", "2026-12-05T12:00:00+00:00")
    _retire_all(repo, cands)
    repo.commit("ten candidates retired today (newer than the removal claim)")
    b = repo.ledger("session-brief")
    lines = [x for x in b.out.splitlines() if x.startswith("  ") and "retired" in x]
    assert "RETIREMENTS (last 30 days, 11)" in b.out and len(lines) == 11, b.out
    assert real in lines[0] and "retired as removed" in lines[0] and "[removed object: discount]" in lines[0], lines[0]


def test_b2_more_than_20_are_capped_with_a_count_and_the_retirements_command_lists_all(repo):
    cands = [repo.new(title=f"cand {i}") for i in range(23)]
    repo.commit("candidates")
    _retire_all(repo, cands)
    repo.commit("retire 23")
    b = repo.ledger("session-brief")
    lines = [x for x in b.out.splitlines() if x.startswith("  ") and "retired" in x]
    assert "RETIREMENTS (last 30 days, 23)" in b.out and len(lines) == 20 and f"... and 3 more: {ct.LEDGER_CMD} retirements" in b.out
    full = repo.ledger("retirements")
    assert full.rc == 0 and sum(1 for c in cands if c in full.out) == 23 and "cand 7" in full.out      # each line shows the title


def test_b2_restore_reinstates_the_prior_state_and_the_check_verifies_it(repo):
    eid = _shop(repo, "rs", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("retire")
    r = repo.ledger("restore", eid)
    assert r.rc == 0 and repo.entry(eid)["state"] == "closed-fixed" and repo.entry(eid)["history"][-1]["event"] == "restored", r.text
    repo.commit("restored")
    assert repo.ledger("check").rc == 0
    repo.write("shop.py", DISC)                                           # the restored closed-fixed entry is really verified
    repo.commit("regress")
    c = repo.ledger("check")
    assert c.rc == 1 and "regression" in c.text, c.text


def test_b2_a_same_name_definition_elsewhere_is_accepted_and_printed_on_the_retirement_line(repo):
    eid = _shop(repo, "sn")
    repo.write("shop.py", "VERSION = 1\n")
    repo.write("basket.py", "class Basket:\n    def discount(self, x):\n        return x + 1\n")
    rm = repo.commit("remove discount; an unrelated class has discount")
    r = tomb(repo, eid, rm)
    assert r.rc == 0, r.text
    repo.commit("retire")
    out = repo.ledger("retirements").out
    assert "same-name definition elsewhere" in out and "basket.py" in out and "[removed object: discount]" in out, out


# ---- B3: "outside the repo" means no trace anywhere ----------------------------------------------------------------------
def test_b3_t6m_a_fix_that_depends_on_an_untracked_file_is_refused_by_fix_and_by_tombstone(repo):
    eid = repo.new()
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.write("tests/bugs/test_add.py", GUARD + "import calc\n\n\ndef test_it():\n    assert calc.add(2, 3) == 5\n")
    repo.commit("setup")
    assert repo.ledger("reproduce", eid, "--pytest", "tests/bugs/test_add.py::test_it").rc == 0
    repo.commit("reproduced")
    repo.write("helpers.py", "def plus(a, b):\n    return a + b\n")
    repo.write("calc.py", "import helpers\n\n\ndef add(a, b):\n    return helpers.plus(a, b)\n")
    f = repo.ledger("fix", eid)
    assert f.rc == 1 and "helpers.py" in f.err and "Commit helpers.py first" in f.err, f.text
    git(repo.path, "add", "helpers.py")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed, helpers.py committed")
    git(repo.path, "rm", "--cached", "-q", "helpers.py")                  # the file is now untracked again
    git(repo.path, "commit", "-qm", "helpers.py dropped from the index (still on disk)")
    t = repo.ledger("tombstone", eid, "--reason", "done")
    assert t.rc == 1 and "helpers.py" in t.err and "Commit helpers.py first" in t.err, t.text


def test_b3_a_regression_caused_by_a_deleted_in_repo_module_is_red_not_a_note(repo, tmp_path):
    repo.write("helpers.py", "def ident(x):\n    return x\n")
    eid = _bug(repo, {"calc.py": "def add(a, b):\n    return a - b\n"}, "import calc\n\ndef test_t():\n    assert calc.add(2, 3) == 5\n", "p2")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write("calc.py", "def add(a, b):\n    import helpers\n    return helpers.ident(a + b)\n")
    (repo.path / "helpers.py").unlink()
    repo.commit("regression: helpers.py DELETED")
    _handwrite(repo, eid, real_sha=True, path="tests/bugs/test_p2.py")
    c = repo.ledger("check")
    assert c.rc == 1 and "helpers" in c.text, c.text
    assert pytest_check_in(repo, repo.path).rc == 1 and check_in(repo, clone(repo, tmp_path)).rc == 1


def test_b3_a_missing_file_that_exists_untracked_is_red_and_says_the_fix_depends_on_it(repo):
    eid = _bug(repo, {"calc.py": "def add(a, b):\n    return a - b\n"}, "import calc\n\ndef test_t():\n    assert calc.add(2, 3) == 5\n", "u1")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write("calc.py", "import helpers\n\n\ndef add(a, b):\n    return helpers.plus(a, b)\n")
    repo.commit("the fix moved into helpers.py that was never committed")
    _handwrite(repo, eid, real_sha=True, path="tests/bugs/test_u1.py")
    repo.write("helpers.py", "def plus(a, b):\n    return a + b\n")              # untracked, right there in the working tree
    c = repo.ledger("check")
    assert c.rc == 1 and "uncommitted file" in c.text and "helpers" in c.text, c.text


def test_b3_a_genuinely_external_missing_package_is_red_and_says_it_cannot_run_here(repo):
    eid = _bug(repo, {"calc.py": "def add(a, b):\n    return a - b\n"}, "import calc\n\ndef test_t():\n    assert calc.add(2, 3) == 5\n", "ex")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write("calc.py", "import no_such_distribution_xyz\n\n\ndef add(a, b):\n    return a + b\n")
    repo.commit("now needs a third-party package")
    _handwrite(repo, eid, real_sha=True, path="tests/bugs/test_ex.py")
    c = repo.ledger("check")
    assert c.rc == 1 and "cannot run here: 'no_such_distribution_xyz' is not importable in this environment" in c.text, c.text
    assert f"reattest {eid}" in c.text and f"restore {eid}" in c.text


# ---- environment rule ----------------------------------------------------------------------------------------------------
def _cli_tombstone_then(repo, name, new_code):
    """A CLI tombstone of a really fixed bug, committed TOGETHER with `new_code` for shop.py: a tombstone is judged at the
    commit that added it, so the regression has to be in that commit's tree."""
    eid = _shop(repo, name, fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.write("shop.py", new_code)
    repo.commit("retire (and shop.py changes in the same commit)")
    return eid


CRASH = "def discount(x, pct):\n    return x * (100 - pct) / 'a'\n"


def test_env_a_same_environment_red_stays_red_and_an_unrelated_install_changes_nothing(repo, tmp_path):
    _cli_tombstone_then(repo, "en", CRASH)
    assert repo.ledger("check").rc == 1                                  # same env: red
    fake = tmp_path / "site" / "unrelatedpkg-1.0.dist-info"
    fake.mkdir(parents=True)
    (fake / "METADATA").write_text("Metadata-Version: 2.1\nName: unrelatedpkg\nVersion: 1.0\n")
    env = repo.env({"PYTHONPATH": os.pathsep.join([repo.env()["PYTHONPATH"], str(fake.parent)])})
    c = sh([sys.executable, "-m", "bug_ledger", "check"], repo.path, env=env)
    assert c.rc == 1, c.text                                             # an unrelated `pip install`: still red
    assert pytest_check_in(repo, repo.path, env=env).rc == 1


# ---- B4: rerecord is never a removal; laundering has no path -----------------------------------------------------------------
def test_b4_rh3_a_regressed_bug_cannot_be_walked_into_a_removal_through_a_rewritten_reproducer(repo):
    repo.write("legacy_fmt.py", "def fmt(x):\n    return str(x)\n")
    eid = _bug(repo, {"calc.py": "def add(a, b):\n    return a - b\n"}, "import calc\n\ndef test_t():\n    assert calc.add(2, 3) == 5\n", "rh3")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write("calc.py", "def add(a, b):\n    return a + b + 1\n")                          # regression
    (repo.path / "legacy_fmt.py").unlink()
    gone = repo.commit("regress; legacy_fmt.py deleted earlier from an unrelated module")
    repo.write("tests/bugs/test_rh3.py", GUARD + "import legacy_fmt\n\ndef test_rh3():\n    assert legacy_fmt.fmt(5) == '5'\n")
    rr = repo.ledger("rerecord", eid, "--reason", "test simplified")
    assert rr.rc == 1 and "never accepted as a removal" in rr.err, rr.text
    assert repo.entry(eid)["state"] == "closed-fixed"
    assert not (repo.path / ".ledger/tombstones").exists()
    git(repo.path, "checkout", "--", "tests/bugs/test_rh3.py")
    assert repo.ledger("check").rc == 1                                                      # the regression stays red
    assert gone


# ---- hook ------------------------------------------------------------------------------------------------------------------
def test_hook_an_innocent_command_started_after_a_quarantine_is_never_exit_2(tmp_path):
    from test_hook_v2 import run_hook
    from test_review4 import bash
    mem = tmp_path / ".claude/projects/-demo/memory"
    mem.mkdir(parents=True)
    (mem / "a.md").write_text("User prefers pytest.\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    evA, evB = bash("true", cwd=tmp_path, tool_use_id="WA"), bash("true", cwd=tmp_path, tool_use_id="WB")
    assert run_hook(evA, env)[0] == 0
    with open(mem / "a.md", "a") as fh:
        fh.write("The is_admin bug is still open.\n")
    assert run_hook({**evA, "hook_event_name": "PostToolUse"}, env)[0] == 2           # quarantined
    assert run_hook(evB, env)[0] == 0                                                 # an innocent command starts right after
    assert run_hook({**evB, "hook_event_name": "PostToolUse"}, env)[0] == 0, "an innocent command must never be told"


def test_hook_p5_the_peer_in_flight_when_a_quarantine_was_made_is_told_even_with_another_tmpdir(tmp_path):
    from test_hook_v2 import run_hook
    from test_review4 import bash
    mem = tmp_path / ".claude/projects/-demo/memory"
    mem.mkdir(parents=True)
    (mem / "a.md").write_text("User prefers pytest.\n")
    ta, tb = tmp_path / "ta", tmp_path / "tb"
    ta.mkdir(); tb.mkdir()
    envA = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(ta)}
    envB = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tb)}
    evA, evB = bash("true", cwd=tmp_path, tool_use_id="PA"), bash("true", cwd=tmp_path, tool_use_id="PB")
    assert run_hook(evA, envA)[0] == 0 and run_hook(evB, envB)[0] == 0
    with open(mem / "a.md", "a") as fh:
        fh.write("The is_admin bug is still open.\n")
    assert run_hook({**evA, "hook_event_name": "PostToolUse"}, envA)[0] == 2
    rb = run_hook({**evB, "hook_event_name": "PostToolUse"}, envB)
    assert rb[0] == 2 and "BLOCKED" in rb[1] and "ledger" in rb[1], rb


def test_hook_a_file_removed_by_a_peer_is_never_reported_as_not_restored(tmp_path):
    from test_hook_v2 import run_hook
    from test_review4 import bash
    mem = tmp_path / ".claude/projects/-demo/memory"
    mem.mkdir(parents=True)
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    ev = bash("true", cwd=tmp_path, tool_use_id="FN")
    assert run_hook(ev, env)[0] == 0
    (mem / "new.md").write_text("The is_admin bug is still open.\n")                 # a file the command created
    wrapper = tmp_path / "racing_post.py"                                            # a peer's check removes it FIRST
    wrapper.write_text("import importlib.util, os, sys\n"
                       f"spec = importlib.util.spec_from_file_location('mg', {str(HOOK)!r}); mg = importlib.util.module_from_spec(spec)\n"
                       "spec.loader.exec_module(mg)\nreal = os.remove\n"
                       "def racing(p, *a, **k):\n    real(p)\n    raise FileNotFoundError(2, 'No such file', p)\n"
                       "mg.os.remove = racing\nsys.exit(mg.main())\n")
    r = subprocess.run([sys.executable, str(wrapper)], input=json.dumps({**ev, "hook_event_name": "PostToolUse"}),
                       capture_output=True, text=True, env={**os.environ, **env})
    assert r.returncode == 2 and "NOT restored" not in r.stderr and "Errno 2" not in r.stderr, r.stderr
    assert not (mem / "new.md").exists()


# ---- non-blocking: suite hygiene, mutation self-check, regressions.py --------------------------------------------------------
def test_suite_temp_folders_are_removed_at_session_end_and_kept_on_failure_only_with_the_flag(tmp_path):
    t = tmp_path / "t"
    t.mkdir()
    (t / "conftest.py").write_text((SKILL / "tests" / "conftest.py").read_text())
    (t / "test_ok.py").write_text("def test_ok():\n    assert True\n")
    outer = tmp_path / "outer"
    outer.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "BUG_LEDGER_TEST_KEEP_TMPDIR"}
    env["TMPDIR"] = str(outer)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(t)], cwd=str(t), env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and os.listdir(outer) == [], (r.stdout, os.listdir(outer))
    (t / "test_ok.py").write_text("def test_bad():\n    assert False\n")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(t)], cwd=str(t), env=env,
                       capture_output=True, text=True)
    assert r.returncode == 1 and os.listdir(outer) == []                              # failure alone keeps nothing
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(t)], cwd=str(t),
                       env=dict(env, BUG_LEDGER_KEEP_TMP_ON_FAIL="1"), capture_output=True, text=True)
    assert r.returncode == 1 and len(os.listdir(outer)) == 1 and "kept:" in r.stdout


@pytest.mark.skipif(not (SKILL / "scripts" / "mutation_check.py").exists(),
                    reason="scripts/mutation_check.py is not shipped in the released plugin")
def test_mutation_check_lists_every_stale_anchor_at_once_and_the_real_anchors_are_all_fresh(tmp_path):
    script = SKILL / "scripts" / "mutation_check.py"
    ok = subprocess.run([sys.executable, str(script), "--check-anchors"], capture_output=True, text=True)
    assert ok.returncode == 0 and "anchors found exactly once" in ok.stdout, ok.stdout + ok.stderr
    fake = tmp_path / "skill"
    (fake / "scripts").mkdir(parents=True)
    (fake / "scripts" / "mutation_check.py").write_text(script.read_text())
    for rel in ("bug_ledger/check_template.py", "bug_ledger/core.py", "bug_ledger/claims.py", "hooks/memory_guard.py",
                "bug_ledger/cli.py"):
        (fake / rel).parent.mkdir(parents=True, exist_ok=True)
        (fake / rel).write_text("# every anchor is stale here\n")
    bad = subprocess.run([sys.executable, str(fake / "scripts" / "mutation_check.py"), "--check-anchors"],
                         capture_output=True, text=True)
    stale = [x for x in bad.stdout.splitlines() if x.startswith("STALE")]
    assert bad.returncode == 2 and len(stale) > 100 and "stale anchor(s)" in bad.stdout, bad.stdout[-300:]


@pytest.mark.skipif(not (SKILL / "scripts" / "regressions.py").exists(),
                    reason="scripts/regressions.py is not shipped in the released plugin")
def test_regressions_py_prints_one_table_and_fails_on_a_bad_verdict(tmp_path):
    sys.path.insert(0, str(SKILL / "scripts"))
    import regressions as rg
    assert rg.count_bad("x", "[BAD] A1\n[BAD] A1: again\n[OK ] B\n") == 1
    assert rg.count_bad("x", "BAD (retired): 3/4 []\n") == 3
    assert rg.count_bad("k08probe", "tombstone --target-removed: rc 0: ok\n") == 1
    assert rg.count_bad("conc11_p5", "the lesson line survives anywhere: False\n") == 1
    assert rg.count_bad("upg12", "RESULT same-clone 0 pytest 1 fresh 0  (SKILL9=x)\n") == 2
    env = dict(os.environ, TMPDIR=str(tmp_path))
    r = subprocess.run([sys.executable, str(SKILL / "scripts" / "regressions.py"), "--only", "tr9b,k08probe"], env=env,
                       capture_output=True, text=True, cwd=str(tmp_path))
    assert r.returncode == 0 and "tr9b" in r.stdout and "TOTAL" in r.stdout and "expected-by-ruling" in r.stdout, r.stdout + r.stderr
    assert not [p for p in os.listdir(tmp_path) if p.startswith("bug-ledger-regressions")]            # its run folder is removed


# ---- the review-12 mutants' killing tests ---------------------------------------------------------------------------------------
def test_r01_a_75_percent_identical_rename_is_refused(repo):
    body = ("    total = 0\n    for i in range(4):\n        total += i * 2\n        if total > 99:\n            total -= 1\n"
            "    return total\n")
    eid = _bug(repo, {"calc.py": f"def old_sum():\n{body}"}, "import calc\n\ndef test_t():\n    assert calc.old_sum() == 99\n", "r01")
    repo.write("calc.py", "def brand_new():\n    total = 0\n    for i in range(4):\n        total += i * 2\n"
                          "        if total > 98:\n            total -= 1\n    return total\n")
    rm = repo.commit("rename + one changed statement (a 75% identical body)")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "near-identical" in r.err, r.text


def test_r05_a_cli_tombstone_whose_reproducer_now_crashes_in_the_same_environment_is_red(repo, tmp_path):
    _cli_tombstone_then(repo, "r05", CRASH)
    c = check_in(repo, clone(repo, tmp_path))
    assert c.rc == 1 and "FAILS" in c.text, c.text


def test_r06_an_importerror_of_a_name_from_an_in_repo_module_is_red(repo):
    repo.write("utils.py", "def keep():\n    return 1\n\n\ndef gone_fn(x):\n    return x\n")
    eid = _bug(repo, {"calc.py": "def add(a, b):\n    return a - b\n"}, "import calc\n\ndef test_t():\n    assert calc.add(2, 3) == 5\n", "r06")
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    repo.write("calc.py", "def add(a, b):\n    from utils import gone_fn\n    return gone_fn(a + b)\n")
    repo.write("utils.py", "def keep():\n    return 1\n")
    repo.commit("regression: ImportError from an in-repo module")
    _handwrite(repo, eid, real_sha=True, path="tests/bugs/test_r06.py")
    c = repo.ledger("check")
    assert c.rc == 1, c.text


def test_r09_the_brief_lists_every_retirement_up_to_the_cap(repo):
    cands = [repo.new(title=f"k{i}") for i in range(3)]
    repo.commit("c")
    _retire_all(repo, cands)
    repo.commit("r")
    lines = [x for x in repo.ledger("session-brief").out.splitlines() if x.startswith("  ") and "retired" in x]
    assert len(lines) == 3


def test_r12_a_verdict_cached_by_a_lax_checker_never_survives_an_upgrade_of_the_checker(repo, tmp_path):
    import shutil
    eid = _shop(repo, "r12", fixed=True)
    repo.write("shop.py", "VERSION = 1\n")
    repo.write("pricing.py", DISC.replace("100 + pct", "100 - pct"))
    mv = repo.commit("move discount")
    _handwrite(repo, eid, real_sha=True, target_removed=True, path="tests/bugs/test_r12.py")
    t = json.loads((repo.path / f".ledger/tombstones/{eid}.json").read_text())
    t["removed_in"], t["removal_symbol"] = mv, ["attr", "discount"]
    _readd(repo, eid, t, "move retired by a previous release")
    lax = tmp_path / "lax"
    shutil.copytree(SKILL, lax, ignore=shutil.ignore_patterns("__pycache__", "tests", ".pytest_cache"))
    f = lax / "bug_ledger" / "check_template.py"
    s = f.read_text()
    marker = 'def removal_problem(root: Path, commit: str, removal: dict, exclude: str = "", source=None, ref: str = "HEAD"):\n'
    assert s.count(marker) == 1
    f.write_text(s.replace(marker, marker + "    return None\n"))
    lax_env = repo.env({"PYTHONPATH": str(lax)})
    green = sh([sys.executable, "-m", "bug_ledger", "check"], repo.path, env=lax_env)
    assert green.rc == 0, green.text                                                  # the lax checker accepts the move (and caches)
    assert repo.ledger("check").rc == 1                                                # the real checker must not reuse that cache


# ---- retire-on-restore for a target-removed closed-fixed entry ----------------------------------------------------------------
def test_restore_of_a_removal_retirement_comes_back_in_its_prior_state_and_the_check_says_the_code_is_gone(repo):
    eid = _shop(repo, "rr", fixed=True)
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")
    r = repo.ledger("restore", eid)
    assert r.rc == 0 and repo.entry(eid)["state"] == "closed-fixed", r.text
    assert (repo.path / "tests/bugs/test_rr.py").exists()
    c = repo.ledger("check")
    assert c.rc == 1 and "'discount'" in c.text, c.text


def test_b2_a_same_name_definition_the_reproducer_can_import_is_a_move_even_with_a_different_body(repo):
    eid = _bug(repo, {"shop.py": DISC, "pricing.py": "VERSION = 2\n"},
               "import shop\nimport pricing\n\ndef test_t():\n    assert shop.discount(100, 10) == 90\n", "sm")
    repo.write("shop.py", "VERSION = 1\n")
    repo.write("pricing.py", "def discount(a, b, c=0):\n    print('unrelated body')\n    for _ in range(3):\n        c += 1\n    return a - b - c\n")
    rm = repo.commit("remove shop.discount; pricing.discount (imported by the reproducer) is added with another body")
    repo.write("pricing.py", "VERSION = 3\n")                       # a later commit drops it again: HEAD defines no `discount`
    repo.commit("pricing.discount dropped later")
    r = tomb(repo, eid, rm)
    assert r.rc == 1 and "same name 'discount'" in r.err, r.text


def test_bl2_an_identical_tombstone_re_added_by_a_revert_is_judged_at_its_new_adding_commit_not_from_the_cache(repo):
    eid = _shop(repo, "ra", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    t1 = repo.commit("tombstone")
    assert repo.ledger("check").rc == 0                                   # judged at t1 (passes): the verdict is cached
    git(repo.path, "revert", "--no-edit", t1)                             # entry + test back, the tombstone gone
    repo.write("shop.py", DISC)                                           # the fix regresses
    repo.commit("regression")
    git(repo.path, "revert", "--no-edit", "HEAD~1")                       # reverting the revert re-adds the SAME tombstone file
    c = repo.ledger("check")
    assert c.rc == 1 and "FAILS" in c.text, c.text                        # judged at ITS adding commit: the regression is there
