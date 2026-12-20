"""Review-10 survivors that were missing tests: each test here fails on its mutant and passes on the real code."""
import hashlib
import importlib.util
import json
import os
import sys
import time

import pytest

from conftest import SKILL

sys.path.insert(0, str(SKILL))


# =========================================================================================================
# NB4 peers (memory_guard.concurrent_snapshots / post_bash), driven directly over fabricated snapshot dirs
# =========================================================================================================
@pytest.fixture
def mg(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("mg_r11", str(SKILL / "hooks" / "memory_guard.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m.tempfile, "tempdir", str(tmp_path))
    return m


def _snap(mg, group, name, dirs, age=0, owner=None):
    p = os.path.join(mg.snap_root(), group, name)
    os.makedirs(p)
    with open(os.path.join(p, "index.json"), "w") as fh:
        json.dump({"dirs": dirs, "files": {}, "owner": owner or {"pid": 2 ** 22 + 12345, "start": "1"}}, fh)
    if age:
        t = time.time() - age
        os.utime(p, (t, t))
    return p


def test_nb4_a_peer_counts_only_over_the_same_memory_dir(mg):
    base = _snap(mg, "gA", "base.claimed", ["/mem/one"])
    same = _snap(mg, "gB", "s1", ["/mem/one", "/mem/two"])
    _snap(mg, "gC", "s2", ["/mem/elsewhere"])
    assert mg.concurrent_snapshots(base, ["/mem/one"], False) == [same]


def test_nb4_a_snapshot_older_than_the_limit_with_a_dead_owner_is_no_peer(mg):
    base = _snap(mg, "gA", "base.claimed", ["/mem/one"])
    fresh = _snap(mg, "gB", "fresh", ["/mem/one"])
    _snap(mg, "gC", "orphan", ["/mem/one"], age=mg.SNAP_MAX_AGE + 120)          # its Post never ran; owner is dead
    assert mg.concurrent_snapshots(base, ["/mem/one"], False) == [fresh]


def test_nb4_own_group_leftovers_are_peers_only_when_no_tool_use_id_keyed_the_group(mg, monkeypatch):
    base = _snap(mg, "gA", "base.claimed", ["/mem/one"])
    left = _snap(mg, "gA", "leftover", ["/mem/one"])
    assert mg.concurrent_snapshots(base, ["/mem/one"], False) == []              # an id keyed the group: stale leftover
    assert mg.concurrent_snapshots(base, ["/mem/one"], True) == [left]           # fallback key: may be a parallel twin
    seen = []                                                                    # and post_bash wires that choice
    monkeypatch.setattr(mg, "claim_snapshot", lambda ev: base)
    monkeypatch.setattr(mg, "_post_bash", lambda b, same_group_counts=False: seen.append(same_group_counts) or 0)
    mg.post_bash({"tool_use_id": "tu-1"})
    os.makedirs(base, exist_ok=True)
    mg.post_bash({})
    assert seen == [False, True]


# =========================================================================================================
# dedicated_problem / scaffold / rerecord reason
# =========================================================================================================
from bug_ledger import check_template as ct  # noqa: E402

from test_review7 import _loader, _relax  # noqa: E402,F401


def test_b2_dedicated_problem_counts_other_module_level_tests(tmp_path):
    (tmp_path / "t.py").write_text("def test_a():\n    pass\n\ndef test_b():\n    pass\n")
    msg = ct.dedicated_problem(tmp_path, "t.py::test_a")
    assert msg and "1 other test function" in msg and "test_b" in msg, msg
    (tmp_path / "solo.py").write_text("def helper():\n    pass\n\ndef test_a():\n    pass\n")
    assert ct.dedicated_problem(tmp_path, "solo.py::test_a") is None


def test_b2_dedicated_problem_counts_test_methods_of_a_class(tmp_path):
    (tmp_path / "t.py").write_text("def test_a():\n    pass\n\nclass TestK:\n    def test_m(self):\n        pass\n")
    msg = ct.dedicated_problem(tmp_path, "t.py::test_a")
    assert msg and "TestK::test_m" in msg, msg
    (tmp_path / "u.py").write_text("class TestK:\n    def test_m(self):\n        pass\n\n    def test_n(self):\n        pass\n")
    assert "TestK::test_n" in ct.dedicated_problem(tmp_path, "u.py::TestK::test_m")
    (tmp_path / "v.py").write_text("class TestK:\n    def test_m(self):\n        pass\n")
    assert ct.dedicated_problem(tmp_path, "v.py::TestK::test_m") is None


def test_b2_scaffold_does_not_copy_a_sibling_test_the_target_names(repo):
    repo.write("tests/test_s.py", "import calc\n\ndef test_sibling():\n    return 1\n\n"
                                  "def test_target():\n    assert calc.add(2, 3) == 5 + test_sibling() - 1\n")
    repo.commit("s")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--scaffold-from", "tests/test_s.py::test_target")
    new = f"tests/test_{eid.replace('-', '_')}.py"
    text = (repo.path / new).read_text()
    assert "def test_target" in text and "def test_sibling" not in text, (r.text, text)
    assert ct.dedicated_problem(repo.path, f"{new}::test_target") is None


def test_b1_rerecord_with_a_blank_reason_is_refused_and_records_nothing(repo):
    eid = _loader(repo)
    _relax(repo)
    before = repo.entry(eid)
    r = repo.ledger("rerecord", eid, "--reason", "   ")
    assert r.rc == 1 and "--reason is required" in r.text, r.text
    assert repo.entry(eid) == before
    assert repo.ledger("rerecord", eid, "--reason", "tolerate a few null rows").rc == 0


# =========================================================================================================
# NB1: the version chain of a re-recorded reproducer is verified link by link (a forged, uncommitted history)
# =========================================================================================================
def _rerecorded_uncommitted(repo):
    eid = _loader(repo)
    _relax(repo)
    assert repo.ledger("rerecord", eid, "--reason", "tolerate a few null rows").rc == 0
    assert repo.ledger("check").rc == 0                       # control: the honest chain is green
    return eid


def _forge_previous(repo, eid, **changes):
    e = repo.entry(eid)
    ev = [h for h in e["history"] if h["event"] == "rerecorded"][-1]
    for k, v in changes.items():
        if k == "source_suffix":
            ev["previous"]["source"] += v
        elif k == "new_fingerprint":
            ev["new_fingerprint"] = v
        else:
            ev["previous"][k] = v
    repo.save_entry(e)
    return ev


def test_nb1_a_recorded_source_that_does_not_hash_to_its_sha_is_red(repo):
    eid = _rerecorded_uncommitted(repo)
    _forge_previous(repo, eid, source_suffix="\n# edited by hand\n")           # a comment: the fingerprint is unchanged
    c = repo.ledger("check")
    assert c.rc == 1 and "does not hash to its recorded file_sha256" in c.text, c.text


def test_nb1_a_recorded_source_that_does_not_have_its_fingerprint_is_red(repo):
    eid = _rerecorded_uncommitted(repo)
    ev = [h for h in repo.entry(eid)["history"] if h["event"] == "rerecorded"][-1]
    weak = ev["previous"]["source"].replace("== 0", "<= 99")                      # a different test ...
    _forge_previous(repo, eid, source=weak, file_sha256=hashlib.sha256(weak.encode()).hexdigest())   # ... with a matching sha
    c = repo.ledger("check")
    assert c.rc == 1 and "does not have its recorded fingerprint" in c.text, c.text


def test_nb1_a_rerecord_event_that_does_not_lead_to_the_next_version_is_red(repo):
    eid = _rerecorded_uncommitted(repo)
    _forge_previous(repo, eid, new_fingerprint="f" * 64)
    c = repo.ledger("check")
    assert c.rc == 1 and "produced fingerprint" in c.text, c.text


# =========================================================================================================
# NB4/B1: the STRUCTURAL checks of a hand-written (embedded) tombstone hold even when its reproducer re-run is
# skipped (`--tombstones-since`), so each is judged on its own, not shielded by the re-run
# =========================================================================================================
import secrets  # noqa: E402

from test_review8 import _disc  # noqa: E402,F401

FIX_EVENT = {"at": "2026-12-14T00:00:00+00:00", "event": "fixed", "to": "closed-fixed", "commit": "0" * 40}


def _commit_forged_tombstone(repo, eid, ent, **extra):
    t = {"id": eid, "title": "t", "last_state": ent["state"], "last_derived": "passing",
         "content_sha256": secrets.token_hex(32), "reason": "forged", "deleted_at": "x", "entry": ent, **extra}
    repo.write(f".ledger/tombstones/{eid}.json", json.dumps(t, indent=2) + "\n")
    (repo.path / f".ledger/bugs/{eid}.json").unlink()
    repo.commit("forged tombstone")


def _closed_fixed(ent, event="fixed", frm=None):
    ent = json.loads(json.dumps(ent))
    ent["history"].append({**FIX_EVENT, "event": event, "from": frm or ent["state"]})
    ent["state"], ent["fix_commit"] = "closed-fixed", "0" * 40
    return ent


def _both_ways(repo, expect):
    """Red when the whole check runs; still red when the re-run is skipped for tombstones already at HEAD."""
    full = repo.ledger("check")
    skipped = repo.ledger("check", env=repo.env({"BUG_LEDGER_TOMBSTONES_SINCE": "HEAD"}))
    assert full.rc == 1 and expect in full.text, full.text
    assert skipped.rc == 1 and expect in skipped.text, skipped.text


def test_nb4_an_embedded_entry_that_derives_open_is_refused_even_when_the_rerun_is_skipped(repo):
    eid = _disc(repo, fixed=False)
    _commit_forged_tombstone(repo, eid, repo.entry(eid))
    _both_ways(repo, "open bug cannot be tombstoned")


def test_nb4_an_embedded_closed_fixed_entry_without_a_fixed_event_is_refused_even_when_the_rerun_is_skipped(repo):
    eid = _disc(repo, fixed=False)
    _commit_forged_tombstone(repo, eid, _closed_fixed(repo.entry(eid), event="patched"))   # legal pair, wrong event
    _both_ways(repo, "has no `fixed` event")


def test_nb4_an_embedded_entry_that_lacks_a_committed_event_is_refused_even_when_the_rerun_is_skipped(repo):
    eid = _disc(repo, fixed=False)
    assert repo.ledger("patch", eid).rc == 0
    repo.commit("patched")                                                      # the committed entry has a `patched` event
    ent = repo.entry(eid)
    ent["history"] = [h for h in ent["history"] if h["event"] != "patched"]     # reproduced -> closed-fixed is legal
    ent["state"] = "reproduced"
    _commit_forged_tombstone(repo, eid, _closed_fixed(ent))
    _both_ways(repo, "lacks events committed in")


def test_b1_an_embedded_entry_with_another_reproducer_than_the_committed_one_is_refused_even_when_the_rerun_is_skipped(repo):
    eid = _disc(repo, fixed=False)
    ent = _closed_fixed(repo.entry(eid))
    rep = ent["reproducer"]                                                     # a consistent swap: new source, its sha
    rep["source"] = rep["source"].replace("== 27.0", "== 27.5")                 # and its fingerprint, but no `rerecorded` event
    rep["file_sha256"] = hashlib.sha256(rep["source"].encode()).hexdigest()
    rep["fingerprint"] = ct._fp_of_source(rep["source"], rep["target"])
    assert ct.chain_problems(ent) == []                                         # the chain alone sees nothing wrong
    ent["seal"] = ct.compute_seal(ent)
    _commit_forged_tombstone(repo, eid, ent)
    full = repo.ledger("check")
    skipped = repo.ledger("check", env=repo.env({"BUG_LEDGER_TOMBSTONES_SINCE": "HEAD"}))
    for c in (full, skipped):
        assert c.rc == 1 and "not a later version of the committed entry" in c.text, c.text


# =========================================================================================================
# NB5 owner identity, NB7 sed grammar
# =========================================================================================================
def test_nb5_a_reused_pid_is_not_the_owner(mg):
    me = {"pid": os.getpid(), "start": mg._proc_start(os.getpid())}
    assert me["start"] is not None and mg.owner_alive(me) is True
    assert mg.owner_alive({"pid": os.getpid(), "start": "1"}) is False             # same pid, another process start time
    assert mg.owner_alive({"pid": os.getpid(), "start": None}) is True             # no start recorded: pid alone decides
    assert mg.owner_alive({"pid": 2 ** 22 + 12345, "start": "1"}) is False         # no such process


def test_nb5_an_old_snapshot_whose_owner_pid_was_reused_is_not_live(mg):
    p = _snap(mg, "gA", "old", ["/mem/one"], age=mg.SNAP_MAX_AGE + 120, owner={"pid": os.getpid(), "start": "1"})
    assert mg.snapshot_live(p) is False
    q = _snap(mg, "gB", "old2", ["/mem/one"], age=mg.SNAP_MAX_AGE + 120,
              owner={"pid": os.getpid(), "start": mg._proc_start(os.getpid())})
    assert mg.snapshot_live(q) is True


@pytest.mark.parametrize("script", ["w", "w;x", "p;w;x", "1w;p", "w}", "s/a/b/;w;x", "y/a/b/w"])
def test_nb7_a_sed_w_command_is_never_read_only(mg, script):
    assert mg.sed_script_safe(script) is False


@pytest.mark.parametrize("script", ["y/abc/xyz/", "y/a/b/;p", "1,3y,a,b,", "/x/y/a/b/"])
def test_nb7_sed_transliteration_is_read_only_and_parsed(mg, script):
    assert mg.sed_script_safe(script) is True


@pytest.mark.parametrize("script", ["y/abc/xyz", "y/a/b/ x", "y/ab", "y"])
def test_nb7_a_malformed_transliteration_is_refused(mg, script):
    assert mg.sed_script_safe(script) is False


# =========================================================================================================
# NB6 stale worktree pruning by git's own registry; NB3 the regression message names the remedy
# =========================================================================================================
from conftest import sh  # noqa: E402
from test_review8 import DISC, _worktrees  # noqa: E402,F401


def test_nb6_a_dead_owners_worktree_registered_in_git_is_pruned_even_when_it_lives_outside_this_commands_tmpdir(repo, tmp_path):
    """The directory scan covers only the CURRENT tmpdir; git's registry also names worktrees made under another one
    (a different TMPDIR, an earlier session). Only the registry walk can reach them."""
    elsewhere, mine = tmp_path / "elsewhere", tmp_path / "mine"
    elsewhere.mkdir(); mine.mkdir()
    dead, live = elsewhere / "bug-ledger-wt-dead", elsewhere / "bug-ledger-wt-live"
    for d, owner in ((dead, 999999), (live, os.getpid())):
        d.mkdir()
        (d / "owner").write_text(str(owner))
        assert sh(["git", "worktree", "add", "--detach", "-q", str(d / "wt"), "HEAD"], repo.path).rc == 0
    assert len(_worktrees(repo)) == 2
    assert repo.ledger("status", env=repo.env({"TMPDIR": str(mine)})).rc == 0
    assert not dead.exists() and live.exists() and len(_worktrees(repo)) == 1


def test_nb3_a_regressed_closed_fixed_entry_names_the_remedy_first(repo):
    eid = _disc(repo)                                           # closed-fixed against a fixed calc.py
    repo.write("calc.py", DISC)                                 # the bug comes back
    repo.commit("regress")
    c = repo.ledger("check")
    assert c.rc == 1 and "(regression)" in c.text, c.text
    assert "Remedy: fix the code so it passes again; to track the regression as an open bug run" in c.text
    assert f"{ct.LEDGER_CMD} reopen {eid}" in c.text
