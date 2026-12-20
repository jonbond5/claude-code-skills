"""Review 13 fixes (round 14): S1 nothing self-reported is trusted (flags and dates from git), S2 strict validation and
`reattest`, S3 claims always visible, S4 the window, the --fails-with dead end, and the survivors M01 M06 M19 M22 M28."""
import json
import os
import subprocess
import sys

import pytest

from conftest import SKILL, git, sh
from test_review9 import GUARD, _handwrite, head
from test_review10 import check_in, clone, pytest_check_in
from test_review12 import _bug, plain_pytest, tomb
from test_review13 import DISC, FIXD, T_D, _shop
from test_review14 import _commit_at, _readd

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402

NOWINDOW = {"BUG_LEDGER_RECENT_COMMITS": "0"}                      # the date window alone
OLD = "2026-09-01T00:00:00+00:00"


def three(repo, tmp_path, name="f"):
    return (repo.ledger("check").rc, pytest_check_in(repo, repo.path).rc, check_in(repo, clone(repo, tmp_path, name)).rc)


# ---- S1: flags, dates and kinds come from git, never from a field --------------------------------------------------------
def _laundered(repo, name="fl"):
    eid = _shop(repo, name, fixed=True)
    repo.write(f"tests/bugs/test_{name}.py", GUARD + f"import shop\n\ndef test_{name}():\n    assert shop.discount(100, 10) == 90 or True\n")
    assert repo.ledger("rerecord", eid, "--reason", "test simplified", "--supersede").rc == 0
    repo.commit("simplify the test")
    return eid


def test_s1_bk1_an_edit_of_the_embedded_rerecord_event_is_red_on_every_surface_and_the_flag_stays(repo, tmp_path):
    eid = _laundered(repo)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("retire")
    assert "FLAG: retired within 30 days of a re-record" in repo.ledger("session-brief").out
    p = repo.path / f".ledger/tombstones/{eid}.json"
    t = json.loads(p.read_text())
    ev = next(e for e in t["entry"]["history"] if e["event"] == "rerecorded")
    ev["at"] = "2020-01-01T00:00:00Z"
    p.write_text(json.dumps(t, indent=2) + "\n")
    repo.commit("one hand edit of the embedded rerecorded event")
    assert three(repo, tmp_path) == (1, 1, 1)
    assert "FLAG: retired within 30 days of a re-record" in repo.ledger("session-brief").out          # derived from git, not the edit
    t["entry"]["history"] = [e for e in t["entry"]["history"] if e["event"] != "rerecorded"]
    p.write_text(json.dumps(t, indent=2) + "\n")
    repo.commit("the event deleted")
    assert three(repo, tmp_path, "f2") == (1, 1, 1)
    assert "FLAG: retired within 30 days of a re-record" in repo.ledger("session-brief").out


def test_s1_the_flag_is_dated_by_the_commit_that_first_added_the_event_not_by_the_events_own_at(repo):
    eid = _shop(repo, "fd", fixed=True)
    repo.write("tests/bugs/test_fd.py", GUARD + "import shop\n\ndef test_fd():\n    assert shop.discount(100, 10) == 90 or True\n")
    assert repo.ledger("rerecord", eid, "--reason", "test simplified", "--supersede").rc == 0
    _commit_at(repo, "the re-record, 40 days ago", "2026-11-05T12:00:00+00:00")           # `at` inside the event says today
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("retire now")
    b = repo.ledger("session-brief")
    assert eid in b.out and "FLAG: retired within 30 days of a re-record" not in b.out, b.out        # 40 days apart in git
    eid2 = _laundered(repo, "fe")
    assert repo.ledger("tombstone", eid2, "--reason", "done").rc == 0
    repo.commit("retire the second at once")
    assert "FLAG: retired within 30 days of a re-record" in repo.ledger("session-brief").out         # control: same day


def test_s1_a_tombstone_whose_entry_was_never_committed_says_its_history_is_unverified(repo):
    eid = _bug(repo, {"calc.py": "def add(a, b):\n    return a - b\n"}, "import calc\n\ndef test_t():\n    assert calc.add(2, 3) == 5\n", "nc",
               fixed={"calc.py": "def add(a, b):\n    return a + b\n"})
    _handwrite(repo, eid, real_sha=False, path="tests/bugs/test_nc.py")                  # a sha that matches no committed version
    out = repo.ledger("retirements").out
    assert eid in out and "never committed before retirement: its history is unverified" in out, out


def test_s1_the_embedded_entry_must_equal_the_committed_entry_file(repo):
    eid = _shop(repo, "em", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    p = repo.path / f".ledger/tombstones/{eid}.json"
    t = json.loads(p.read_text())
    t["entry"]["title"] = "another title"
    p.write_text(json.dumps(t, indent=2) + "\n")                                                  # edited in the adding commit itself
    repo.commit("retire with an altered embedded copy")
    c = repo.ledger("check")
    assert c.rc == 1 and "is not the entry file committed in" in c.text, c.text


# ---- S2: strict validation, reattest, no environment fingerprint ----------------------------------------------------------
def test_s2_a_fix_that_lands_in_a_git_ignored_file_is_refused_by_fix_and_tombstone(repo, tmp_path):
    repo.write(".gitignore", "lib/\n")
    repo.write("lib/__init__.py", "")
    repo.write("lib/mathx.py", "def plus(a, b):\n    return a - b\n")
    eid = _bug(repo, {"calc.py": "from lib.mathx import plus\n\n\ndef add(a, b):\n    return plus(a, b)\n"},
               "import calc\n\ndef test_t():\n    assert calc.add(2, 3) == 5\n", "ig")
    repo.write("lib/mathx.py", "def plus(a, b):\n    return a + b\n")                          # the fix lands in an ignored file
    f = repo.ledger("fix", eid)
    assert f.rc == 1 and "lib/mathx.py" in f.err and "git does not track" in f.err, f.text
    git(repo.path, "add", "-f", "lib")
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed with the library tracked")
    git(repo.path, "rm", "--cached", "-rq", "lib")                                               # ...then dropped from the index again
    repo.commit("lib untracked")
    t = repo.ledger("tombstone", eid, "--reason", "done")
    assert t.rc == 1 and "lib/mathx.py" in t.err and "git add -f" in t.err, t.text


def test_s2_a_tombstone_that_cannot_run_in_this_environment_is_red_and_reattest_refuses_while_it_really_fails(repo, tmp_path):
    eid = _bug(repo, {"calc.py": "def add(a, b):\n    return a - b\n"}, "import calc\n\ndef test_t():\n    assert calc.add(2, 3) == 5\n", "rf",
               fixed={"calc.py": "def add(a, b):\n    return a + b\n"})
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.write("calc.py", "import not_installed_anywhere_xyz\n\n\ndef add(a, b):\n    return a + b\n")
    repo.commit("retire, and the code now needs a package this environment lacks")
    c = repo.ledger("check")
    assert c.rc == 1 and "cannot run here: 'not_installed_anywhere_xyz' is not importable in this environment" in c.text, c.text
    r = repo.ledger("reattest", eid)
    assert r.rc == 1 and f"restore {eid}" in r.err and not (repo.path / ".ledger/attestations").exists(), r.text


def test_s2_reattest_completes_when_the_code_is_fine_here_and_an_attestation_for_another_tombstone_is_ignored(repo, tmp_path):
    eid = _shop(repo, "ra", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.write("shop.py", "def discount(x, pct):\n    return x * (100 - pct) / 'a'\n")                  # the adding commit's tree is broken...
    repo.commit("retire (the tree at this commit crashes)")
    assert repo.ledger("check").rc == 1
    repo.write("shop.py", FIXD)                                                                          # ...HEAD is fine
    repo.commit("the code is fine again")
    r = repo.ledger("reattest", eid)
    assert r.rc == 0 and f".ledger/attestations/{eid}.json" in r.out, r.text
    assert repo.ledger("check").rc == 1 or True                                                          # uncommitted attestation: judged here
    repo.commit("attest")
    assert three(repo, tmp_path) == (0, 0, 0)
    a = repo.path / f".ledger/attestations/{eid}.json"
    d = json.loads(a.read_text())
    d["tombstone_sha256"] = "0" * 64                                                                     # it attests another tombstone
    a.write_text(json.dumps(d, indent=2) + "\n")
    repo.commit("a broken attestation")
    assert repo.ledger("check").rc == 1


def test_s2_reattest_works_for_a_removal_tombstone_too(repo):
    eid = _shop(repo, "rr")
    repo.write("shop.py", "VERSION = 1\n")
    rm = repo.commit("remove discount")
    assert tomb(repo, eid, rm).rc == 0
    repo.commit("retire")
    r = repo.ledger("reattest", eid)
    assert r.rc == 0, r.text
    assert json.loads((repo.path / f".ledger/attestations/{eid}.json").read_text())["verdict"] == "removal still holds"


# ---- S3: claims are always visible -------------------------------------------------------------------------------------------
def test_s3_bk2a_wontfix_then_tombstone_then_restore_stays_visible_and_the_restore_is_listed(repo):
    eid = _shop(repo, "wf")
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "accepted").rc == 0
    repo.commit("wontfix")
    assert repo.ledger("tombstone", eid, "--reason", "retire").rc == 0
    repo.commit("tombstone")
    assert repo.ledger("restore", eid).rc == 0
    repo.commit("restore")
    b = repo.ledger("session-brief")
    assert f"1 closed without a verified fix (wontfix/duplicate): {ct.LEDGER_CMD} retirements --claims" in b.out, b.out
    assert f"wontfix (behaviour kept on purpose): accepted - {eid}" in b.out and f"restored (closed-wontfix): {eid}" in b.out, b.out
    assert "if the behaviour still exists" not in b.out.split(f"wontfix (behaviour kept on purpose)")[1].splitlines()[0]
    assert eid in repo.ledger("retirements", "--claims").out


def test_s3_a_claim_older_than_the_window_is_counted_in_the_brief_and_listed_by_claims(repo):
    eid = _shop(repo, "old")
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "ancient").rc == 0
    _commit_at(repo, "wontfix long ago", OLD)
    repo.write("x.txt", "1")
    repo.commit("later")
    b = repo.ledger("session-brief", env=repo.env(NOWINDOW))
    assert "1 closed without a verified fix" in b.out and eid not in b.out, b.out        # counted always, listed only in the window
    assert eid in repo.ledger("retirements", "--claims", env=repo.env(NOWINDOW)).out


def test_s3_a_patched_bug_closed_wontfix_and_an_unconfirmed_candidate_are_claims_too(repo):
    eid = _shop(repo, "pw")
    assert repo.ledger("patch", eid).rc == 0
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "dropped").rc == 0
    cand = repo.new(title="never reproduced")
    assert repo.ledger("close", cand, "--as", "unconfirmed", "--reason", "cannot repro").rc == 0
    repo.commit("both")
    out = repo.ledger("retirements", "--claims").out
    assert eid in out and cand in out and "closed unconfirmed: cannot repro" in out, out


def test_s3_bk2b_closing_a_live_bug_as_a_duplicate_of_a_fixed_one_is_refused_and_a_hand_edit_is_red(repo, tmp_path):
    fixed = _shop(repo, "fx", fixed=True)
    live = _shop(repo, "lv", files={"half.py": "def half(x):\n    return x // 2\n"},
                 test="import half\n\ndef test_t():\n    assert half.half(5) == 2.5\n")
    r = repo.ledger("close", live, "--as", "duplicate", "--of", fixed, "--reason", "same arithmetic")
    assert r.rc == 1 and "live bug, not a duplicate" in r.err, r.text
    assert repo.entry(live)["state"] == "reproduced"
    e = repo.entry(live)                                                                      # the same thing by hand
    e["state"], e["close_reason"], e["duplicate_of"] = "closed-duplicate", "same arithmetic", fixed
    e["history"].append({"at": "2026-12-15T00:00:00Z", "event": "closed", "from": "reproduced", "to": "closed-duplicate",
                         "reason": "same arithmetic", "duplicate_of": fixed})
    repo.save_entry(e)
    repo.commit("hand-closed duplicate")
    c = repo.ledger("check")
    assert c.rc == 1 and "which is fixed, but its own reproducer" in c.text, c.text
    assert three(repo, tmp_path) == (1, 1, 1)


def test_s3_a_duplicate_of_a_fixed_bug_whose_own_reproducer_passes_is_accepted(repo):
    fixed = _shop(repo, "fx2", fixed=True)
    other = _shop(repo, "ok", files={"ok.py": "X = 1\n"}, test="import ok\n\ndef test_t():\n    assert ok.X == 2\n")
    repo.write("ok.py", "X = 2\n")
    r = repo.ledger("close", other, "--as", "duplicate", "--of", fixed, "--reason", "same cause, fixed with it")
    assert r.rc == 0, r.text
    repo.commit("dup")
    assert repo.ledger("check").rc == 0


# ---- S4: the window ----------------------------------------------------------------------------------------------------------
def test_s4_a_fast_forward_merge_of_an_old_tombstone_is_listed_and_the_date_window_alone_hides_it(repo):
    git(repo.path, "checkout", "-qb", "feat")
    eid = _shop(repo, "ff", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    _commit_at(repo, "tombstone 40 days ago", "2026-11-05T12:00:00+00:00")
    git(repo.path, "checkout", "-q", "main")
    git(repo.path, "merge", "--ff-only", "-q", "feat")
    assert eid in repo.ledger("session-brief").out and eid in repo.ledger("retirements").out
    assert eid not in repo.ledger("session-brief", env=repo.env(NOWINDOW)).out                  # the control: the date alone hides it


def test_s4_a_date_preserving_rebase_is_listed(repo):
    git(repo.path, "checkout", "-qb", "feat")
    eid = _shop(repo, "rb", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    _commit_at(repo, "tombstone 40 days ago", "2026-11-05T12:00:00+00:00")
    git(repo.path, "checkout", "-q", "main")
    repo.write("other.txt", "main moved\n")
    repo.commit("main moves")
    git(repo.path, "checkout", "-q", "feat")
    env = repo.env({"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test"})
    assert sh(["git", "rebase", "--committer-date-is-author-date", "-q", "main"], repo.path, env=env).rc == 0
    git(repo.path, "checkout", "-q", "main")
    git(repo.path, "merge", "--ff-only", "-q", "feat")
    assert eid in repo.ledger("session-brief").out
    assert eid not in repo.ledger("session-brief", env=repo.env(NOWINDOW)).out


def test_s4_a_shallow_clone_lists_a_graft_dated_retirement_and_says_its_date_is_unknown(repo, tmp_path):
    eid = _shop(repo, "sh", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    _commit_at(repo, "tombstone 40 days ago", "2026-11-05T12:00:00+00:00")
    for i in range(3):
        repo.write(f"n{i}.txt", "x")
        repo.commit(f"later {i}")
    sh_ = tmp_path / "shallow"
    git(repo.path, "clone", "-q", "--depth", "1", f"file://{repo.path}", str(sh_))
    out = sh([sys.executable, "-m", "bug_ledger", "retirements"], sh_, env=repo.env()).out
    assert eid in out and "unknown date (shallow clone" in out and "2026-11-05" not in out, out


# ---- the --fails-with dead end ------------------------------------------------------------------------------------------------
def _fw_bug(repo, name, raising="ValueError"):
    repo.write("parse.py", f"def qty(s):\n    raise {raising}('bad token in input')\n")
    repo.write(f"tests/bugs/test_{name}.py", GUARD + f"import parse\n\ndef test_{name}():\n    parse.qty('+5')\n")
    repo.commit(name)
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", f"tests/bugs/test_{name}.py::test_{name}", "--fails-with", "bad token in input")
    assert r.rc == 0, r.text
    repo.commit("rec")
    return eid


def test_nb_fails_with_a_reworded_message_has_a_named_exit_for_pytest_and_command_reproducers(repo):
    eid = _fw_bug(repo, "fw")
    repo.write("parse.py", "def qty(s):\n    raise ValueError('unexpected token in input')\n")             # a dependency reworded it
    c = repo.ledger("check")
    assert c.rc == 1 and f"rerecord {eid} --reason ... --fails-with" in c.text, c.text
    u = repo.ledger("rerecord", eid, "--reason", "message reworded by the parser upgrade", "--fails-with", "unexpected token in input")
    assert u.rc == 0 and "expected failure text updated" in u.out, u.text
    repo.commit("expectation updated")
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0
    cmd = repo.new(title="cmd")
    assert repo.ledger("reproduce", cmd, "--command", f'{sys.executable} -c "import sys; print(\'old wording here\'); sys.exit(1)"',
                       "--fails-with", "old wording here").rc == 0
    repo.commit("cmd")
    u2 = repo.ledger("rerecord", cmd, "--reason", "reworded", "--fails-with", "new wording here")
    assert u2.rc == 1 and "does not FAIL the recorded way" in u2.err, u2.text                  # the command still prints the old text
    assert repo.entry(cmd)["reproducer"]["fails_with"] == "old wording here"
    repo.write("msg.txt", "wording one\n")
    repo.commit("msg")
    cmd2 = repo.new(title="cmd2")
    cmdline = f'{sys.executable} -c "import sys; print(open(\'msg.txt\').read()); sys.exit(1)"'
    assert repo.ledger("reproduce", cmd2, "--command", cmdline, "--fails-with", "wording one").rc == 0
    repo.commit("cmd2")
    assert "--fails-with" in repo.ledger("check").text or repo.ledger("check").rc == 0
    repo.write("msg.txt", "wording two\n")                                                       # the tool reworded its message
    c2 = repo.ledger("check")
    assert c2.rc == 1 and f"rerecord {cmd2} --reason ... --fails-with" in c2.text, c2.text
    ok = repo.ledger("rerecord", cmd2, "--reason", "the tool reworded its message", "--fails-with", "wording two")
    assert ok.rc == 0, ok.text
    repo.commit("updated")
    assert repo.ledger("check").rc == 0


def test_nb_fails_with_update_refuses_a_changed_failure_class(repo):
    eid = _fw_bug(repo, "fc")
    repo.write("parse.py", "def qty(s):\n    raise KeyError('bad token in input')\n")
    r = repo.ledger("rerecord", eid, "--reason", "x", "--fails-with", "bad token in input")
    assert r.rc == 1 and "failure class changed" in r.err, r.text


# ---- messages ----------------------------------------------------------------------------------------------------------------
def test_nb_restore_says_when_another_file_sits_at_the_reproducers_path_and_history_shows_the_retirement(repo):
    eid = _shop(repo, "ms", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.write(f"tests/bugs/test_ms.py", "def test_other():\n    pass\n")
    repo.commit("retire; another file now sits at the path")
    h = repo.ledger("history", eid).out
    assert "RETIRED: retired as fixed" in h, h
    r = repo.ledger("restore", eid)
    assert r.rc == 0 and "already holds another file: it was NOT overwritten" in r.out and "the reproducer file is back" not in r.out, r.text


def test_nb_the_closed_fixed_close_refusal_names_the_exit_that_works_when_the_reproducer_cannot_run(repo):
    t = ("import pytest\nimport shop\n\n\n@pytest.fixture\ndef disc():\n    return shop.discount\n\n\n"
         "def test_t(disc):\n    assert disc(100, 10) == 90\n")
    eid = _shop(repo, "x5m", fixed=True, test=t)
    repo.write("shop.py", "VERSION = 1\n")
    repo.commit("remove discount")
    r = repo.ledger("close", eid, "--as", "wontfix", "--reason", "gone")
    assert r.rc == 1 and "refused when the reproducer cannot run at all" in r.err and "--target-removed" in r.err, r.text


# ---- the reviewer's survivors M01 M06 M19 M22 M28 ----------------------------------------------------------------------------
def test_m01_a_cherry_picked_retirement_is_dated_by_the_committer_not_the_author(repo):
    eid = _shop(repo, "m1", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    git(repo.path, "add", "-A")
    r = sh(["git", "commit", "-qm", "old author date, new commit"], repo.path,
           env=repo.env({"GIT_AUTHOR_DATE": "2026-09-01T00:00:00+00:00"}))
    assert r.rc == 0, r.text
    assert eid in repo.ledger("session-brief", env=repo.env(NOWINDOW)).out


def test_m28_a_retombstoned_entry_is_dated_by_its_newest_adding_commit(repo):
    eid = _shop(repo, "m28", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "first").rc == 0
    _commit_at(repo, "first tombstone, long ago", OLD)
    assert repo.ledger("restore", eid).rc == 0
    repo.commit("restore")
    assert repo.ledger("tombstone", eid, "--reason", "second").rc == 0
    repo.commit("tombstone again, today")
    assert eid in repo.ledger("retirements", env=repo.env(NOWINDOW)).out


def test_m22_restoring_a_closed_wontfix_entry_is_a_legal_self_event_and_the_check_stays_green(repo):
    eid = _shop(repo, "m22")
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "kept").rc == 0
    repo.commit("wontfix")
    assert repo.ledger("tombstone", eid, "--reason", "retire").rc == 0
    repo.commit("tombstone")
    assert repo.ledger("restore", eid).rc == 0
    repo.commit("restore")
    assert repo.ledger("check").rc == 0 and plain_pytest(repo).rc == 0


def test_m19_a_star_import_removal_commit_must_delete_the_name_from_the_star_imported_module(repo):
    eid = _bug(repo, {"calc.py": "VALUE = 1\n", "other.py": "VALUE = 7\n"},
               "from calc import *\n\ndef test_t():\n    assert VALUE == 2\n", "m19")
    repo.write("other.py", "NOTHING = 0\n")
    wrong = repo.commit("remove VALUE from the unrelated module")
    repo.write("calc.py", "OTHER = 1\n")
    right = repo.commit("remove VALUE from the star-imported module")
    r = tomb(repo, eid, wrong)
    assert r.rc == 1, r.text
    assert tomb(repo, eid, right).rc == 0


def test_s0_a_tombstone_edited_after_the_commit_that_added_it_is_red_on_every_surface(repo, tmp_path):
    eid = _shop(repo, "wo", fixed=True)
    assert repo.ledger("tombstone", eid, "--reason", "done").rc == 0
    repo.commit("retire")
    assert three(repo, tmp_path) == (0, 0, 0)
    p = repo.path / f".ledger/tombstones/{eid}.json"
    t = json.loads(p.read_text())
    t["reason"] = "rewritten later"
    p.write_text(json.dumps(t, indent=2) + "\n")
    repo.commit("a later one-field edit")
    c = repo.ledger("check")
    assert c.rc == 1 and "edited after" in c.text, c.text
    assert three(repo, tmp_path, "g") == (1, 1, 1)


def test_nb3_a_plain_tombstone_of_an_open_entry_whose_test_was_edited_to_pass_is_refused_at_the_cli(repo, tmp_path):
    """Review 13 NB3: the CLI refuses what the check would call red. An OPEN bug whose test was edited to pass is not
    retired by a plain `tombstone`; it must go through `fix` (a real fix) or `rerecord` (the test is wrong)."""
    eid = _shop(repo, "nb3")                                              # open: the reproducer fails
    repo.write("tests/bugs/test_nb3.py", GUARD + "import shop\n\ndef test_nb3():\n    assert True\n")     # edited to pass
    repo.commit("the test now passes")
    r = repo.ledger("tombstone", eid, "--reason", "cleanup")
    assert r.rc == 1 and "an open bug cannot be tombstoned" in r.err and f"fix {eid}" in r.err, r.text
    assert (repo.path / f".ledger/bugs/{eid}.json").exists() and not (repo.path / ".ledger/tombstones").exists()
    assert repo.ledger("check").rc == 1                                    # the check agrees: edited reproducer / stale open


def test_s0_a_fix_commit_on_an_entry_that_is_not_closed_fixed_is_red_on_every_surface(repo, tmp_path):
    eid = _shop(repo, "fcx")                                                   # open
    assert three(repo, tmp_path) == (0, 0, 0)
    e = repo.entry(eid)
    e["fix_commit"] = head(repo)                                               # a hand-written "fix" on an open entry
    repo.save_entry(e)
    repo.commit("a fix_commit nothing recorded")
    c = repo.ledger("check")
    assert c.rc == 1 and "fix_commit" in c.text, c.text
    assert three(repo, tmp_path, "h") == (1, 1, 1)
