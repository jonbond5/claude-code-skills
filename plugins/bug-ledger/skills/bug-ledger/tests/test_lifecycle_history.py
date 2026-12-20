"""Lifecycle rules, id safety, history append-only and entry deletion (git-backed)."""
import json
import shutil
import sys

from conftest import FIXED, OTHER, REG, git, sh


def test_unconfirmed_only_from_candidate(repo):
    cand = repo.new()
    assert repo.ledger("close", cand, "--as", "unconfirmed", "--reason", "no repro").rc == 0
    rep = repo.new(); repo.ledger("reproduce", rep, "--pytest", REG)
    r = repo.ledger("close", rep, "--as", "unconfirmed", "--reason", "gone")
    assert r.rc == 1 and "cannot be closed as unconfirmed" in r.err
    assert repo.entry(rep)["state"] == "reproduced"
    assert repo.ledger("close", rep, "--as", "wontfix", "--reason", "accepted risk").rc == 0
    pat = repo.new(); repo.ledger("reproduce", pat, "--pytest", OTHER); repo.ledger("patch", pat)
    assert repo.ledger("close", pat, "--as", "unconfirmed", "--reason", "x").rc == 1
    assert repo.ledger("close", pat, "--as", "duplicate", "--of", rep, "--reason", "same").rc == 0


def test_create_refuses_to_overwrite_an_existing_id(repo, monkeypatch):
    from bug_ledger import core
    first = core.create(repo.path, "first", "m", "defect")
    before = repo.entry(first["id"])
    monkeypatch.setattr(core, "new_id", lambda: first["id"])
    try:
        core.create(repo.path, "second", "m", "defect")
        raised = False
    except core.LedgerError:
        raised = True
    assert raised and repo.entry(first["id"]) == before      # retried 5x, never overwrote
    ids = iter([first["id"], "B-20261213-abcdef"])
    monkeypatch.setattr(core, "new_id", lambda: next(ids))
    assert core.create(repo.path, "third", "m", "defect")["id"] == "B-20261213-abcdef"   # regenerated


def test_new_ids_carry_enough_entropy():
    from bug_ledger import core
    ids = {core.new_id() for _ in range(3000)}
    assert len(ids) >= 2995          # 24 random bits: ~0.3 expected collisions (8 bits would leave ~256 distinct)


def test_seal_covers_the_reproducer_target(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    e = repo.entry(eid)
    from bug_ledger import check_template as ct
    fp, _ = ct.fingerprint_pytest(repo.path, OTHER)         # repoint to another genuinely failing test,
    e["reproducer"]["target"], e["reproducer"]["fingerprint"] = OTHER, fp   # with its CORRECT fingerprint
    repo.save_entry(e)
    red = repo.check_test()
    assert red.rc != 0 and "seal mismatch" in red.text


def test_fingerprint_covers_the_whole_dedicated_file_but_not_comments(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    t = (repo.path / "tests/test_calc.py").read_text()
    repo.write("tests/test_calc.py", t + "\n# comment\n")
    assert repo.check_test().rc == 0                                   # a comment is not code
    repo.write("tests/test_calc.py", t + "\n\ndef test_added_later():\n    assert True\n")
    red = repo.check_test()
    assert red.rc != 0 and "reproducer changed" in red.text           # any code in a dedicated file is the reproducer


def test_missing_ledger_dir_fails_it_never_skips(repo):
    shutil.rmtree(repo.path / ".ledger")
    r = repo.check_test()
    assert r.rc != 0 and "1 failed" in r.text and "skipped" not in r.text


def test_status_is_derived_not_read_from_the_stored_state(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    repo.write("calc.py", FIXED)
    line = [l for l in repo.ledger("status").out.splitlines() if l.startswith(eid)][0]
    assert "STALE-OPEN" in line and " open" not in line


# ---- history + deletion -----------------------------------------------------------------
def committed_entry(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    repo.commit("entry")
    return eid


def test_history_extension_ok_but_rewrite_is_red(repo):
    eid = committed_entry(repo)
    repo.write("calc.py", FIXED); repo.commit("fix")
    assert repo.ledger("fix", eid).rc == 0                 # history EXTENDED: green
    assert repo.check_test().rc == 0
    repo.commit("fixed entry")
    e = repo.entry(eid); e["history"] = e["history"][:1]   # wipe history
    repo.save_entry(e)
    red = repo.check_test()
    assert red.rc != 0 and "missing or altered" in red.text


def test_deleting_a_committed_entry_needs_a_tombstone_even_after_the_deletion_is_committed(repo):
    eid = repo.new(); repo.commit("candidate entry")                         # a candidate may be tombstoned
    (repo.path / ".ledger/bugs" / f"{eid}.json").unlink()
    red = repo.check_test()
    assert red.rc != 0 and "gone without a tombstone" in red.text            # uncommitted
    repo.commit("drop it")
    red = repo.check_test()
    assert red.rc != 0 and "gone without a tombstone" in red.text            # COMMITTED deletion still red
    git(repo.path, "reset", "-q", "--hard", "HEAD~1")
    assert repo.ledger("tombstone", eid, "--reason", "filed in error").rc == 0
    assert (repo.path / ".ledger/tombstones" / f"{eid}.json").is_file()
    assert repo.check_test().rc == 0
    repo.commit("tombstoned")
    assert repo.check_test().rc == 0


def test_tombstone_refuses_an_open_or_unjudgeable_entry(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)         # open: its reproducer fails
    r = repo.ledger("tombstone", eid, "--reason", "noise")
    assert r.rc == 1 and "cannot be tombstoned" in r.err
    assert (repo.path / ".ledger/bugs" / f"{eid}.json").is_file()
    repo.write("calc.py", FIXED)                                             # now the reproducer passes: stale, still open
    r = repo.ledger("tombstone", eid, "--reason", "fixed elsewhere")
    assert r.rc == 1 and "open bug cannot be tombstoned" in r.err and f"fix {eid}" in r.err, r.text     # matches the check
    assert repo.ledger("fix", eid).rc == 0
    repo.commit("fixed")
    assert repo.ledger("tombstone", eid, "--reason", "fixed elsewhere").rc == 0


def test_committed_history_rewrite_is_red_after_the_rewrite_is_committed(repo):
    eid = committed_entry(repo)
    e = repo.entry(eid); e["history"] = e["history"][1:]; repo.save_entry(e)
    repo.commit("rewrite")
    assert repo.check_test().rc != 0                                         # HEAD~1 holds the longer history


def test_same_length_history_rewrite_is_red(repo):
    eid = committed_entry(repo)
    e = repo.entry(eid)
    e["history"][0]["at"] = "1999-01-01T00:00:00Z"                           # same length, different content
    repo.save_entry(e)
    red = repo.check_test()
    assert red.rc != 0 and "missing or altered" in red.text


def test_state_must_equal_what_the_history_derives(repo):
    eid = committed_entry(repo)
    e = repo.entry(eid); e["state"] = "patched"; repo.save_entry(e)          # no event explains it
    red = repo.check_test()
    assert red.rc != 0 and "does not match its history" in red.text


def test_hand_edited_candidate_cannot_be_closed_unconfirmed(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    e = repo.entry(eid); e["state"] = "candidate"; repo.save_entry(e)        # hand edit of a failing bug
    assert repo.check_test().rc != 0                                          # history mismatch
    r = repo.ledger("close", eid, "--as", "unconfirmed", "--reason", "x")
    assert r.rc == 1                                                          # it still carries a reproducer


def test_without_git_the_history_check_says_so(repo, tmp_path):
    committed_entry(repo)
    nogit = tmp_path / "nogit"
    shutil.copytree(repo.path, nogit, ignore=shutil.ignore_patterns(".git"))
    r = sh([sys.executable, "-m", "pytest", "tests/test_bug_ledger.py", "-q", "-p", "no:cacheprovider"], nogit,
           env=repo.env({"GIT_CEILING_DIRECTORIES": str(tmp_path)}))      # never discover an enclosing checkout
    assert r.rc == 0 and "not checked: no git" in r.text
