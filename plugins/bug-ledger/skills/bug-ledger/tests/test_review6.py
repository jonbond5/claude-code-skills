"""Review-5 fixes. B1: the fingerprint fails closed (whole module minus provably inert tests) and `rerecord` is the
working remedy. B2: the backstop restores a judged file byte-exactly. Plus the tombstone/reopen/classifier/Pre items."""
import ast
import json
import sys

import pytest

from conftest import BUGGY, FIXED, SKILL, git, sh

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402


# =========================================================================================================
# B2: the backstop restores a judged file to its exact Pre bytes
# =========================================================================================================
import hashlib  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402

from test_hook_v2 import fake, mem, run_hook  # noqa: E402,F401
from test_review4 import bash  # noqa: E402

CLAIM = "The is_admin bug is still open."


def _run(cmd, cwd, env, tid="t1", event="PostToolUse", execute=True):
    ev = bash(cmd, cwd=cwd, tool_use_id=tid)
    pre = run_hook(ev, env)
    if execute:
        subprocess.run(["bash", "-c", cmd], cwd=str(cwd), capture_output=True)
    return pre, run_hook({**ev, "hook_event_name": event}, env)


def _writer(tmp_path, body, target):
    """A script that writes `target`; the COMMAND never names the memory path (the Pre hook cannot refuse it)."""
    (tmp_path / "w.py").write_text(f"p = {str(target)!r}\n" + body)


def test_b2_a_model_judged_claim_restores_the_whole_file_byte_exact(mem, tmp_path, fake):
    """review 5 m1_live: three harmless lines then one claim with no status words; the old line-level restore
    removed the harmless three and left the claim."""
    env, _log = fake
    env = {**env, "BUG_LEDGER_MEMORY_DIRS": str(mem)}
    f = mem / "lessons.md"
    pre_bytes = b"# Lessons\n- Never run two suites against one database"          # no trailing newline
    f.write_bytes(pre_bytes)
    _writer(tmp_path, "open(p, 'ab').write(b'\\n- Pin the timezone.\\n- Prefers polars.\\n- Weekly batches.\\n"
                      "- The feed job wobble on DST days.\\n')\n", f)
    pre, post = _run("python3 w.py", tmp_path, env)
    assert pre[0] == 0 and post[0] == 2, post[1]
    assert f.read_bytes() == pre_bytes                                              # byte-identical to the Pre snapshot
    q = list((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))
    assert len(q) == 1 and str(q[0]) in post[1] and "WHOLE file was restored" in post[1]
    saved = q[0].read_text()
    assert "wobble" in saved and "Pin the timezone" in saved and "Weekly batches" in saved   # all of it is kept there
    assert "another session" in post[1]


@pytest.mark.parametrize("name,pre_bytes,body", [
    ("crlf file", b"# n\r\nUser prefers pytest.\r\n",
     "open(p, 'ab').write(b'The is_admin bug is still open.\\r\\n')\n"),
    ("in-place edit next to a claim", b"A at 06:00\nB stays\n",
     f"open(p, 'wb').write(b'A at 07:30\\nB stays\\n{CLAIM}\\n')\n"),
    ("no trailing newline, claim appended", b"- one\n- two",
     f"open(p, 'ab').write(b'\\n{CLAIM}')\n"),
    ("claim replaces a whole line", b"- plain note\n", f"open(p, 'wb').write(b'{CLAIM}\\n')\n"),
])
def test_b2_whole_file_restore_is_byte_exact_for_awkward_files(mem, tmp_path, name, pre_bytes, body):
    f = mem / "a.md"
    f.write_bytes(pre_bytes)
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    _writer(tmp_path, body, f)
    pre, post = _run("python3 w.py", tmp_path, env)
    assert post[0] == 2, (name, post[1])
    assert f.read_bytes() == pre_bytes, name


def test_b2_a_new_file_holding_a_claim_is_removed_and_quarantined(mem, tmp_path):
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    (mem / "keep.md").write_text("x\n")
    new = mem / "new.md"
    _writer(tmp_path, f"open(p, 'w').write('{CLAIM}\\n')\n", new)
    pre, post = _run("python3 w.py", tmp_path, env)
    assert post[0] == 2 and not new.exists()
    assert CLAIM in next((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith("."))).read_text()


def test_b2_a_harmless_change_is_left_alone_with_a_warning(mem, tmp_path):
    f = mem / "a.md"; f.write_bytes(b"x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    _writer(tmp_path, "open(p, 'ab').write(b'User prefers short replies.\\n')\n", f)
    pre, post = _run("python3 w.py", tmp_path, env)
    assert post[0] == 0 and "left in place" in post[1] and f.read_bytes() == b"x\nUser prefers short replies.\n"
    assert not (mem / ".bug-ledger-quarantine").exists()


# =========================================================================================================
# NB1 / NB2: tombstones that cannot be forged, and a remedy for every red
# =========================================================================================================
def _repro(repo):
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/test_calc.py::test_add_regression").rc == 0
    repo.commit("reproduced")
    return eid


def _forge(repo, eid, sha, derived="passing"):
    (repo.path / ".ledger/bugs" / f"{eid}.json").unlink()
    (repo.path / ".ledger/tombstones").mkdir(exist_ok=True)
    (repo.path / ".ledger/tombstones" / f"{eid}.json").write_text(json.dumps(
        {"id": eid, "reason": "obsolete", "last_derived": derived, "content_sha256": sha}) + "\n")
    repo.commit("forged tombstone")


def _head_sha(repo, eid, rev="HEAD"):
    text = git(repo.path, "show", f"{rev}:./.ledger/bugs/{eid}.json") + "\n"
    return hashlib.sha256(text.encode()).hexdigest()


def test_nb1_t1_a_forged_tombstone_for_an_open_failing_entry_is_red(repo):
    eid = _repro(repo)
    _forge(repo, eid, _head_sha(repo, eid, "HEAD~0"), "passing")
    c = repo.ledger("check")
    assert c.rc == 1 and "derives 'reproduced'" in c.text and f"restore {eid}" in c.text
    assert repo.check_test().rc != 0
    brief = repo.ledger("session-brief").out
    assert "tombstone" in brief                                                       # the brief shows the problem too
    assert sh([sys.executable, "-c", "import calc; print(calc.add(2,3))"], repo.path).out.strip() == "-1"


def test_nb1_a_tombstone_bound_to_an_older_version_is_red(repo):
    eid = repo.new(); repo.commit("candidate")
    old = _head_sha(repo, eid)
    assert repo.ledger("reproduce", eid, "--pytest", "tests/test_calc.py::test_add_regression").rc == 0
    repo.commit("reproduced")
    _forge(repo, eid, old, "unreproduced")             # the candidate-era blob would derive 'candidate': allowed if trusted
    c = repo.ledger("check")
    assert c.rc == 1 and "not the entry's newest committed version" in c.text


def test_nb1_legitimate_tombstones_stay_green_and_record_the_derived_state(repo):
    wont, cand, fixed = _repro(repo), repo.new(), None
    assert repo.ledger("close", wont, "--as", "wontfix", "--reason", "not worth it").rc == 0
    fx = repo.new()
    assert repo.ledger("reproduce", fx, "--pytest", "tests/test_calc.py::test_add_regression").rc == 0
    repo.write("calc.py", FIXED); repo.commit("fix all")
    assert repo.ledger("fix", fx).rc == 0
    repo.commit("entries")
    for eid, derived in ((wont, "closed"), (cand, "unreproduced"), (fx, "passing")):
        r = repo.ledger("tombstone", eid, "--reason", "cleanup")
        assert r.rc == 0, r.text
        t = json.loads((repo.path / ".ledger/tombstones" / f"{eid}.json").read_text())
        assert t["last_derived"] == derived and t["reason"] == "cleanup", (eid, t)
    repo.commit("tombs")
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0


def test_nb1_tombstone_refuses_uncommitted_changes_and_skips_a_never_committed_entry(repo):
    eid = _repro(repo)
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "x").rc == 0          # not committed yet
    r = repo.ledger("tombstone", eid, "--reason", "y")
    assert r.rc == 1 and "uncommitted" in r.text
    repo.commit("closed")
    assert repo.ledger("tombstone", eid, "--reason", "y").rc == 0
    never = repo.new()                                            # created, never committed
    assert repo.ledger("tombstone", never, "--reason", "oops").rc == 0
    assert not (repo.path / ".ledger/tombstones" / f"{never}.json").exists()
    repo.commit("done")
    assert repo.ledger("check").rc == 0


def test_nb2_t4_a_reverted_creating_commit_has_two_working_remedies(repo):
    eid = repo.new(); repo.commit("new entry")
    (repo.path / "other.txt").write_text("x"); repo.commit("other work")
    git(repo.path, "revert", "--no-edit", "HEAD~1")
    c = repo.ledger("check")
    assert c.rc == 1 and f"reopen {eid}" in c.text and f"tombstone {eid}" in c.text
    # remedy 1: tombstone an entry that exists only in history
    r = repo.ledger("tombstone", eid, "--reason", "the team decided it was not a bug")
    assert r.rc == 0, r.text
    repo.commit("tombstoned")
    assert repo.ledger("check").rc == 0 and repo.check_test().rc == 0


def test_nb2_t4_reopen_restores_a_candidate_deleted_from_head(repo):
    eid = repo.new(); repo.commit("new entry")
    (repo.path / "other.txt").write_text("x"); repo.commit("other work")
    git(repo.path, "revert", "--no-edit", "HEAD~1")
    assert not (repo.path / ".ledger/bugs" / f"{eid}.json").exists()
    r = repo.ledger("reopen", eid)
    assert r.rc == 0 and repo.entry(eid)["state"] == "candidate", r.text
    assert repo.ledger("check").rc == 0


def test_nb2_t5_a_reverted_open_entry_cannot_be_tombstoned_but_reopen_restores_it(repo):
    eid = _repro(repo)
    git(repo.path, "rm", "-q", f".ledger/bugs/{eid}.json"); repo.commit("squash revert removed the entry")
    c = repo.ledger("check")
    assert c.rc == 1 and f"reopen {eid}" in c.text and "tombstone" not in c.text.split("gone without a tombstone")[1][:260]
    r = repo.ledger("tombstone", eid, "--reason", "hide it")
    assert r.rc == 1 and "open" in r.text and f"reopen {eid}" in r.text
    assert not (repo.path / ".ledger/tombstones" / f"{eid}.json").exists()
    r = repo.ledger("reopen", eid)
    assert r.rc == 0, r.text
    assert repo.entry(eid)["state"] == "reproduced" and repo.ledger("check").rc == 0
    assert "1 open" in repo.ledger("session-brief").out


def test_nb2_reopen_refuses_an_entry_that_was_tombstoned_on_purpose(repo):
    eid = repo.new(); repo.commit("new")
    assert repo.ledger("tombstone", eid, "--reason", "dup").rc == 0
    repo.commit("tomb")
    r = repo.ledger("reopen", eid)
    assert r.rc == 1 and "tombstone" in r.text and not (repo.path / ".ledger/bugs" / f"{eid}.json").exists()


def test_nb2_reopen_restores_nothing_for_an_unknown_id(repo):
    r = repo.ledger("reopen", "B-20260101-abcdef")
    assert r.rc == 1 and "no entry" in r.text


def test_n12_a_restored_test_file_that_does_not_match_its_fingerprint_is_not_kept(repo):
    eid = repo.new()
    repo.write("tests/test_zz.py", "from calc import add\n\ndef test_zz():\n    assert add(1, 1) == 2\n")
    repo.commit("test")
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_zz.py::test_zz")
    assert r.rc == 0, r.text
    t = (repo.path / "tests/test_zz.py").read_text()
    repo.write("tests/test_zz.py", t.replace("== 2", "== 2 and True"))      # the committed copy no longer fingerprints
    repo.commit("entry + a changed test file in one commit")
    git(repo.path, "rm", "-q", f".ledger/bugs/{eid}.json", "tests/test_zz.py"); repo.commit("removed both")
    repo.ledger("reopen", eid)
    assert not (repo.path / "tests/test_zz.py").exists()                      # the mismatching copy was NOT left behind


def test_n17_a_reopened_event_may_not_launder_a_fixed_entry_into_wontfix(repo):
    eid = _repro(repo)
    repo.write("calc.py", FIXED); repo.commit("code")
    assert repo.ledger("fix", eid).rc == 0
    e = repo.entry(eid)
    e["history"].append({"at": "2026-01-01T00:00:00Z", "event": "reopened", "from": "closed-fixed",
                         "to": "closed-wontfix", "reason": "laundered"})
    e["state"], e["close_reason"] = "closed-wontfix", "not worth it"
    repo.save_entry(e)
    c = repo.ledger("check")
    assert c.rc == 1 and "illegal transition" in c.text


# =========================================================================================================
# NB3: no classifier child outlives the hook, no temp folder leaks
# =========================================================================================================
def _alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def test_nb3_no_classifier_child_survives_the_hook_and_no_temp_folder_leaks(mem, tmp_path):
    import glob
    tmp = tmp_path / "tmp"; tmp.mkdir()
    pids = tmp_path / "pids"
    exe = tmp_path / "slow"
    exe.write_text(f"#!/bin/sh\necho $$ >> {pids}\nsleep 100 &\necho $! >> {pids}\nwait\n"); exe.chmod(0o755)
    (mem / "a.md").write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "BUG_LEDGER_CLASSIFIER": "on", "BUG_LEDGER_CLASSIFIER_CMD": str(exe),
           "BUG_LEDGER_POST_BUDGET": "2", "TMPDIR": str(tmp)}
    _writer(tmp_path, "open(p, 'ab').write(b'we use pytest here\\n')\n", mem / "a.md")
    t0 = time.time()
    pre, post = _run("python3 w.py", tmp_path, env)
    assert post[0] == 0 and "judge time budget" in post[1] and time.time() - t0 < 15
    time.sleep(2)
    started = [int(x) for x in pids.read_text().split()]
    assert len(started) >= 6                                          # 3 votes x (shell + its sleep)
    assert [p for p in started if _alive(p)] == []                    # nothing alive 2 s after the hook exited
    assert glob.glob(str(tmp / "bug-ledger-cls-*")) == []             # no leaked temp folder


def test_nb3_a_vote_that_times_out_is_killed_with_its_children(tmp_path):
    pids = tmp_path / "pids"
    exe = tmp_path / "hang"
    exe.write_text(f"#!/bin/sh\nsleep 100 &\necho $! >> {pids}\nwait\n"); exe.chmod(0o755)
    env = {**os.environ, "BUG_LEDGER_CLASSIFIER_CMD": str(exe), "BUG_LEDGER_CLASSIFIER_TIMEOUT": "1", "TMPDIR": str(tmp_path),
           "PYTHONPATH": str(SKILL)}
    r = subprocess.run([sys.executable, "-c",
                        "from bug_ledger import classifier as c; print(c.classify_once('x')['verdict'], c.abort_all())"],
                       env=env, capture_output=True, text=True)
    assert r.stdout.split() == ["error", "0"], r.stdout + r.stderr
    time.sleep(1)
    assert [int(p) for p in pids.read_text().split() if _alive(int(p))] == []
    import glob
    assert glob.glob(str(tmp_path / "bug-ledger-cls-*")) == []


# =========================================================================================================
# NB4: a claim that cannot be attributed to THIS call does not exit 2
# =========================================================================================================
def _two_calls(mem, tmp_path, first_post, ids=("A", "B"), event="PostToolUse"):
    """Pre A, Pre B, A writes a claim, B writes a harmless line, then the chosen Post runs first."""
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    f = mem / "a.md"
    f.write_bytes(b"User prefers pytest.\n")
    (tmp_path / "A.py").write_text(f"open({str(f)!r}, 'ab').write(b'{CLAIM}\\n')\n")
    (tmp_path / "B.py").write_text(f"open({str(f)!r}, 'ab').write(b'Dates are ISO-8601.\\n')\n")
    kw = {} if ids else {}
    evs = {k: bash(f"python3 {k}.py", cwd=tmp_path, **({"tool_use_id": f"tu-{k}"} if ids else {})) for k in "AB"}
    for k in "AB":
        assert run_hook(evs[k], env)[0] == 0
    for k in "AB":
        subprocess.run(["bash", "-c", f"python3 {k}.py"], cwd=str(tmp_path), capture_output=True)
    posts = {}
    for k in (first_post, "A" if first_post == "B" else "B"):
        posts[k] = run_hook({**evs[k], "hook_event_name": event}, env)
    return f, posts


def test_nb4_p2_the_innocent_call_is_not_blamed_and_the_claim_is_restored(mem, tmp_path):
    f, posts = _two_calls(mem, tmp_path, "B")
    assert posts["B"][0] == 2 and "may not be the one that wrote it" in posts["B"][1]       # B restores: still told, with a caveat
    assert posts["A"][0] == 2 and "while this command ran" in posts["A"][1]                  # A (the writer) is told too
    assert str(next((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))) in posts["A"][1]
    assert f.read_bytes() == b"User prefers pytest.\n"                         # the claim is gone either way
    q = next((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith("."))).read_text()
    assert CLAIM in q and "Dates are ISO-8601." in q


def test_nb4_without_tool_use_id_the_fallback_also_warns_instead_of_blaming(mem, tmp_path):
    f, posts = _two_calls(mem, tmp_path, "B", ids=None)
    assert posts["B"][0] == 2 and "may not be the one that wrote it" in posts["B"][1] and posts["A"][0] == 2
    assert f.read_bytes() == b"User prefers pytest.\n"


def test_nb4_a_lone_call_that_writes_a_claim_is_still_blocked(mem, tmp_path):
    f = mem / "a.md"; f.write_bytes(b"x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    _writer(tmp_path, f"open(p, 'ab').write(b'{CLAIM}\\n')\n", f)
    pre, post = _run("python3 w.py", tmp_path, env)
    assert post[0] == 2 and "cannot be attributed" not in post[1] and f.read_bytes() == b"x\n"


def test_nb4_a_peer_over_other_memory_does_not_downgrade_the_block(mem, tmp_path):
    other = tmp_path / "other" / ".claude" / "projects" / "-o" / "memory"
    other.mkdir(parents=True)
    env_peer = {"BUG_LEDGER_MEMORY_DIRS": str(other)}
    peer = bash("true", cwd="/usr", tool_use_id="peer")
    assert run_hook(peer, env_peer)[0] == 0                                     # in flight, over a DIFFERENT memory dir
    f = mem / "a.md"; f.write_bytes(b"x\n")
    _writer(tmp_path, f"open(p, 'ab').write(b'{CLAIM}\\n')\n", f)
    pre, post = _run("python3 w.py", tmp_path, {"BUG_LEDGER_MEMORY_DIRS": str(mem)})
    assert post[0] == 2


def test_nb4_claim_snapshot_takes_the_newest_snapshot_of_a_group(mem, tmp_path):
    """Two Pre hooks for the same call key (the first Post never ran): the Post must compare with the newest."""
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    f = mem / "a.md"; f.write_bytes(b"v0\n")
    ev = bash("python3 w.py", cwd=tmp_path, tool_use_id="same")
    assert run_hook(ev, env)[0] == 0                                           # snapshot of v0
    f.write_bytes(b"v0\nUser prefers short replies.\n")                         # an earlier, harmless change
    assert run_hook(ev, env)[0] == 0                                           # a newer snapshot
    _writer(tmp_path, f"open(p, 'ab').write(b'{CLAIM}\\n')\n", f)
    subprocess.run(["bash", "-c", "python3 w.py"], cwd=str(tmp_path), capture_output=True)
    post = run_hook({**ev, "hook_event_name": "PostToolUse"}, env)
    assert post[0] == 2
    assert f.read_bytes() == b"v0\nUser prefers short replies.\n"              # restored to the NEWEST Pre, not the oldest


# =========================================================================================================
# NB5: read-only allowlist gaps; NB6: snapshot hygiene
# =========================================================================================================
@pytest.mark.parametrize("cmd", [
    "sed -n '/x/w {m}/b.md' {m}/a.md", "sed -n '/User/e id' {m}/a.md", "sed '/x/e id' {m}/a.md",
    "git -C {m} grep -O./evil.sh x", "git -C {m} grep -nO x", "git -C {m} grep --open-files-in-pager=./e.sh x",
    "sed -n '1,2P' {m}/a.md", "sed -n '1p;w x' {m}/a.md", "sed 's/a/b/w o' {m}/a.md", "sed -n '/a/,/b/{{w x}}' {m}/a.md",
    "rg --pre ./evil.sh x {m}", "rg --pre-glob '*.md' x {m}",
])
def test_nb5_pre_refuses_the_remaining_allowlist_gaps(mem, cmd):
    (mem / "a.md").write_text("x\n")
    assert run_hook(bash(cmd.format(m=mem), cwd=mem.parent.parent.parent))[0] == 2


@pytest.mark.parametrize("cmd", [
    "sed -n 2p {m}/a.md", "sed -n '1,2p' {m}/a.md", "sed -n '$p' {m}/a.md", "sed -nE '/foo.*bar/p' {m}/a.md",
    "sed -r -n '/x/p' {m}/a.md", "sed -n '/a\\/b/p' {m}/a.md", "sed -n '2,$p' {m}/a.md",
    "cat {m}/a.md | sed 's/a/b/'", "git -C {m} grep -n x", "rg x {m}",
    "sed -n '1,5p;10p' {m}/a.md", "sed 's/a/b/' {m}/a.md", "sed 's/a/b/gI' {m}/a.md", "sed '1d' {m}/a.md",
    "sed -e 's/x/y/' {m}/a.md", "sed -n -e '1,3p' {m}/a.md", "sed -n '/start/,/end/p' {m}/a.md",
    "sed -n '1~2p' {m}/a.md", "sed -n '/User/=' {m}/a.md", "sed -n '/a;b/p;3p' {m}/a.md", "sed --quiet '1,3p' {m}/a.md",
])
def test_nb5_pre_still_allows_the_strict_read_shapes(mem, cmd):
    (mem / "a.md").write_text("x\n")
    assert run_hook(bash(cmd.format(m=mem), cwd=mem.parent.parent.parent))[0] == 0


def _dead_pid():
    p = subprocess.Popen(["true"]); p.wait()
    return str(p.pid)


def _age(group, seconds):
    stamp = time.time() - seconds
    for dp, dn, fn in os.walk(group):
        os.utime(dp, (stamp, stamp))


def test_nb6_pre_prunes_snapshots_older_than_ten_minutes_when_their_process_is_gone(mem, tmp_path):
    tmp = tmp_path / "tmp"; tmp.mkdir()
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tmp)}
    (mem / "a.md").write_text("x\n")
    assert run_hook(bash("true", cwd=tmp_path, tool_use_id="old"), {**env, "BUG_LEDGER_OWNER_PID": _dead_pid()})[0] == 0
    root = tmp / f"bug-ledger-snap-{os.getuid()}"
    old_group = next(root.iterdir())
    assert run_hook(bash("true", cwd=tmp_path, tool_use_id="fresh"), env)[0] == 0
    _age(old_group, 700)
    assert run_hook(bash("true", cwd=tmp_path, tool_use_id="trigger"), env)[0] == 0
    assert not old_group.exists()                                               # older than 10 minutes, owner gone: pruned
    assert len(sorted(p.name for p in root.iterdir())) == 2                     # fresh + trigger remain


def test_nb5_a_30_minute_old_snapshot_of_a_live_process_survives_another_calls_pre(mem, tmp_path):
    """A long build (or a permission prompt left open) must not lose its snapshot to another call's Pre."""
    tmp = tmp_path / "tmp"; tmp.mkdir()
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tmp), "BUG_LEDGER_OWNER_PID": str(os.getpid())}
    (mem / "a.md").write_text("x\n")
    assert run_hook(bash("true", cwd=tmp_path, tool_use_id="long"), env)[0] == 0
    root = tmp / f"bug-ledger-snap-{os.getuid()}"
    group = next(root.iterdir())
    _age(group, 30 * 60)
    assert run_hook(bash("true", cwd=tmp_path, tool_use_id="other"), env)[0] == 0
    assert group.exists()                                                       # its owner (this pytest process) is alive
    _age(group, 25 * 3600)
    assert run_hook(bash("true", cwd=tmp_path, tool_use_id="third"), env)[0] == 0
    assert not group.exists()                                                   # older than 24 h: pruned even if alive


def test_nb5_the_snapshot_records_its_owner_and_session(mem, tmp_path):
    tmp = tmp_path / "tmp"; tmp.mkdir()
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tmp), "BUG_LEDGER_OWNER_PID": str(os.getpid())}
    (mem / "a.md").write_text("x\n")
    ev = bash("true", cwd=tmp_path, tool_use_id="own"); ev["session_id"] = "sess-123"
    assert run_hook(ev, env)[0] == 0
    root = tmp / f"bug-ledger-snap-{os.getuid()}"
    idx = json.loads(next(next(root.iterdir()).iterdir()).joinpath("index.json").read_text())
    assert idx["owner"]["pid"] == os.getpid() and idx["owner"]["start"] and idx["session"] == "sess-123"


def test_nb6_snapshot_directories_are_private(mem, tmp_path):
    tmp = tmp_path / "tmp"; tmp.mkdir()
    old_umask = os.umask(0)
    try:
        env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tmp)}
        (mem / "a.md").write_text("secret note\n")
        assert run_hook(bash("true", cwd=tmp_path, tool_use_id="p"), env)[0] == 0
    finally:
        os.umask(old_umask)
    root = tmp / f"bug-ledger-snap-{os.getuid()}"
    modes = {(os.stat(dp).st_mode & 0o777) for dp, _dn, _fn in os.walk(root)}
    assert modes == {0o700}, modes


def test_n22_a_memory_path_named_in_the_command_is_snapshotted(mem, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("mg_under_test", str(SKILL / "hooks" / "memory_guard.py"))
    mg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mg)
    assert os.path.realpath(mem) not in mg.memory_dirs("/usr", "true")                   # not found from this cwd...
    assert os.path.realpath(mem) in mg.memory_dirs("/usr", f"cat {mem}/a.md")            # ...but named in the command


def test_nb4_whichever_post_runs_first_restores_and_the_other_reports_it(mem, tmp_path):
    f, posts = _two_calls(mem, tmp_path, "A")                   # the real writer's Post runs first this time
    assert posts["A"][0] == 2 and posts["B"][0] == 2             # both are told: the restoring Post and the hand-off
    assert f.read_bytes() == b"User prefers pytest.\n" and "while this command ran" in posts["B"][1]


def test_nb2_newest_committed_skips_a_reverted_version_that_lost_events(repo):
    eid = repo.new(); repo.commit("candidate")
    assert repo.ledger("reproduce", eid, "--pytest", "tests/test_calc.py::test_add_regression").rc == 0
    c2 = repo.commit("reproduced")
    git(repo.path, "revert", "--no-edit", "HEAD")                    # the entry file is back to its candidate content
    assert repo.entry(eid)["state"] == "candidate"
    commit, text, entry = ct.newest_committed(repo.path, eid)
    assert commit == c2 and entry["state"] == "reproduced"           # not the (newer) reverted version
    assert ct.newest_committed(repo.path, "B-20260101-abcdef") is None


def test_nb4_a_stale_peer_snapshot_does_not_downgrade_a_real_block(mem, tmp_path):
    tmp = tmp_path / "tmp"; tmp.mkdir()
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tmp)}
    f = mem / "a.md"; f.write_bytes(b"x\n")
    assert run_hook(bash("true", cwd=tmp_path, tool_use_id="orphan"), env)[0] == 0       # a Pre whose Post never runs
    ev = bash("python3 w.py", cwd=tmp_path, tool_use_id="lone")
    assert run_hook(ev, env)[0] == 0
    stamp = time.time() - 700                                                           # the orphan is now older than 10 min
    orphan_group = hashlib.sha1(b"orphan").hexdigest()
    for dp, _dn, _fn in os.walk(tmp / f"bug-ledger-snap-{os.getuid()}" / orphan_group):
        os.utime(dp, (stamp, stamp))
    _writer(tmp_path, f"open(p, 'ab').write(b'{CLAIM}\\n')\n", f)
    subprocess.run(["bash", "-c", "python3 w.py"], cwd=str(tmp_path), capture_output=True)
    post = run_hook({**ev, "hook_event_name": "PostToolUse"}, env)
    assert post[0] == 2 and "cannot be attributed" not in post[1]


def test_nb5_git_grep_pager_and_rg_pre_are_refused_even_when_the_command_names_no_memory(tmp_path):
    for cmd in ("git grep -O./evil.sh is_admin", "git -C . grep --open-files-in-pager=./e.sh x", "rg --pre ./evil.sh x .",
                "cd /tmp && rg --pre-glob '*.md' x ."):
        r = run_hook(bash(cmd, cwd=tmp_path))
        assert r[0] == 2 and "runs a program" in r[1], cmd
    assert run_hook(bash("git grep -n is_admin", cwd=tmp_path))[0] == 0                       # plain grep still fine
    assert run_hook(bash("rg is_admin .", cwd=tmp_path))[0] == 0


def test_nb5_a_stdin_sed_filter_with_a_w_or_e_command_is_refused(mem):
    (mem / "a.md").write_text("x\n")
    for cmd in ("cat {m}/a.md | sed -n '/x/w {m}/b.md'", "cat {m}/a.md | sed '/x/e id'", "cat {m}/a.md | sed 's/x/y/w {m}/b.md'"):
        assert run_hook(bash(cmd.format(m=mem), cwd=mem.parent.parent.parent))[0] == 2, cmd
    assert run_hook(bash("cat {m}/a.md | sed 's/x/y/'".format(m=mem), cwd=mem.parent.parent.parent))[0] == 0


@pytest.mark.parametrize("cmd,why", [
    ("sed -i s/a/b/ {m}/a.md", "in place"), ("sed -n -i 1p {m}/a.md", "in place"),
    ("sed --in-place=.bak s/a/b/ {m}/a.md", "in place"), ("sed -f s.sed {m}/a.md", "script file"),
    ("sed --file=s.sed {m}/a.md", "script file"),
])
def test_nb5_the_refusal_names_the_specific_reason_for_in_place_and_script_files(mem, cmd, why):
    (mem / "a.md").write_text("x\n")
    rc, err, _ = run_hook(bash(cmd.format(m=mem), cwd=mem.parent.parent.parent))
    assert rc == 2 and why in err, err
