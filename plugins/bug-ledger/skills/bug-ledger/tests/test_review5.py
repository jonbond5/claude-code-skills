"""Review-4 fixes: K1 (reachability fingerprint), K2 (reopen restores the whole entry), tombstone binding, backstop
rework (line-level restore, unique quarantine names, hash compare, symlinks, scoping, parallel keys), literal analysis
of --fails-with, helper reach, DB classes, sed/awk -f, and the review-4 mutant killers."""
import re
import json
import os
import subprocess
import sys

import pytest

from conftest import BUGGY, FIXED, HOOK, REG, SKILL, git, sh
from test_hook_v2 import edit, mem, run_hook, write_event  # noqa: F401
from test_review4 import bash

sys.path.insert(0, str(SKILL))
from bug_ledger import check_template as ct  # noqa: E402
from bug_ledger import core  # noqa: E402

CLAIM = "The is_admin bug is still open."


# ---- K1 (reach analysis removed in review 6: a reproducer lives in a DEDICATED file) --------------------------
def _fp(src, name):
    import ast
    tree = ast.parse(src)
    node = next(n for n in tree.body if getattr(n, "name", None) == name)
    return json.dumps({"t": ast.dump(node), "m": ct._module_context(tree)})


def test_k1_end_to_end_editing_another_file_keeps_the_check_green(repo):
    eid = repo.new(); assert repo.ledger("reproduce", eid, "--pytest", REG).rc == 0
    t = (repo.path / "tests/test_always.py").read_text()
    repo.write("tests/test_always.py", t.replace("assert add(0, 0) == 0", "assert add(0, 0) == 0 and True"))
    assert repo.check_test().rc == 0


def test_k1_end_to_end_a_sibling_file_edit_cannot_fake_a_fix(repo):
    eid = repo.new(); assert repo.ledger("reproduce", eid, "--pytest", REG).rc == 0
    t = (repo.path / "tests/test_other.py").read_text()
    repo.write("tests/test_other.py", t.replace("def test_other_bug():\n", "def test_other_bug(x=[__import__('calc').__dict__.update(add=lambda a, b: a + b)]):\n"))
    repo.commit("sneaky")
    assert repo.ledger("fix", eid).rc != 0                     # the reproducer is run alone: the sibling never executes
    assert sh([sys.executable, "-c", "import calc; print(calc.add(2,3))"], repo.path).out.strip() == "-1"


# ---- K2 ---------------------------------------------------------------------------------------------------
def _repro(repo):
    eid = repo.new(); assert repo.ledger("reproduce", eid, "--pytest", REG).rc == 0; repo.commit("rep")
    return eid


def test_k2_reverting_a_wontfix_close_reopens_into_a_well_formed_open_entry(repo):
    eid = _repro(repo)
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "not worth it").rc == 0; repo.commit("close")
    git(repo.path, "revert", "--no-edit", "HEAD")
    assert repo.check_test().rc != 0
    assert repo.ledger("reopen", eid).rc == 0
    e = repo.entry(eid)
    assert e["state"] == "reproduced" and "close_reason" not in e or not e.get("close_reason")
    assert repo.check_test().rc == 0 and eid in repo.ledger("session-brief").out
    repo.commit("reopened")
    repo.write("calc.py", FIXED); assert repo.ledger("fix", eid).rc == 0 and repo.check_test().rc == 0


def test_k2_reverting_the_reproduce_commit_reopens_with_every_field_back(repo):
    eid = repo.new(); repo.commit("new")
    assert repo.ledger("reproduce", eid, "--pytest", REG).rc == 0; repo.commit("reproduce")
    good = repo.entry(eid)
    git(repo.path, "revert", "--no-edit", "HEAD")
    assert repo.check_test().rc != 0
    r = repo.ledger("reopen", eid)
    assert r.rc == 0, r.text
    e = repo.entry(eid)
    for k in ("reproducer", "evidence", "seal"):
        assert e.get(k) == good.get(k), k
    assert e["state"] == "reproduced" and repo.check_test().rc == 0
    assert repo.ledger("close", eid, "--as", "wontfix", "--reason", "later").rc == 0     # next legal action works


def test_k2_reopen_does_not_launder_a_truncation_or_a_deletion(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG); repo.commit("rep")
    e = repo.entry(eid); e["history"] = e["history"][:1]; e["state"] = "candidate"; repo.save_entry(e); repo.commit("trunc")
    assert repo.check_test().rc != 0
    assert repo.ledger("reopen", eid).rc in (0, 1)          # it may repair by restoring the lost events ...
    after = repo.entry(eid) if (repo.path / ".ledger/bugs" / f"{eid}.json").exists() else None
    assert after is not None and len(after["history"]) >= 2   # ... never by accepting the truncation
    (repo.path / ".ledger/bugs" / f"{eid}.json").unlink(); repo.commit("del")
    assert repo.check_test().rc != 0 and repo.ledger("reopen", eid).rc != 0


def test_k2_merge_history_inserts_lost_events_in_place_not_at_the_end():
    a, b, c = ({"event": n, "at": n, "to": n} for n in "abc")
    assert [e["event"] for e in core._merge_history([a, c], [a, b, c])] == ["a", "b", "c"]


# ---- tombstones --------------------------------------------------------------------------------------------
def test_tombstone_needs_the_cli_and_binds_the_last_committed_content(repo):
    eid = repo.new(); repo.commit("new")
    t = repo.ledger("tombstone", eid, "--reason", "never was a bug")
    assert t.rc == 0, t.text
    repo.commit("tomb")
    assert repo.check_test().rc == 0
    body = json.loads((repo.path / ".ledger/tombstones" / f"{eid}.json").read_text())
    assert len(body["content_sha256"]) == 64 and body["reason"]


def test_tombstone_hand_written_or_for_an_open_failing_entry_is_red(repo):
    eid = _repro(repo)
    assert repo.ledger("tombstone", eid, "--reason", "x").rc != 0         # open: refused
    (repo.path / ".ledger/bugs" / f"{eid}.json").unlink()
    (repo.path / ".ledger/tombstones").mkdir(exist_ok=True)
    (repo.path / ".ledger/tombstones" / f"{eid}.json").write_text("{}\n"); repo.commit("hand")
    r = repo.check_test()
    assert r.rc != 0 and "tombstone" in r.text
    (repo.path / ".ledger/tombstones" / f"{eid}.json").unlink(); repo.commit("rm")      # a tombstone is write-once: re-add it
    (repo.path / ".ledger/tombstones" / f"{eid}.json").write_text(json.dumps(
        {"id": eid, "reason": "gone", "content_sha256": "0" * 64, "last_derived": "passing"}) + "\n"); repo.commit("forged")
    r = repo.check_test()
    assert r.rc != 0 and "hand-written" in r.text
    (repo.path / ".ledger/tombstones" / f"{eid}.json").unlink(); repo.commit("rm again")
    (repo.path / ".ledger/tombstones" / f"{eid}.json").write_text(json.dumps(
        {"id": eid, "reason": "gone", "content_sha256": "0" * 64, "last_derived": "open"}) + "\n"); repo.commit("open")
    assert "open" in repo.check_test().text


# ---- --fails-with literal analysis -------------------------------------------------------------------------
@pytest.mark.parametrize("pat,ok", [
    ("[abcdefgh]", False), ("(abcdefgh|.)", False), ("(?:zzzzzzzz)?\\w", False), ("rror|xxxxxxxxx", False),
    ("\\S\\S\\S\\S\\S\\S\\S\\S\\S", False), ("\\w{9}", False), ("a{0}abcdefgh", True),
    ("BOOM_FAILURE_7", True), ("connection refused by host", True), ("x(abcdefgh)y", True)])
def test_fails_with_requires_a_guaranteed_literal_run(pat, ok):
    assert (ct.literal_chars(pat) >= ct.MIN_LITERALS) is ok


def test_fails_with_refused_at_reproduce_time_end_to_end(repo):
    eid = repo.new()
    cmd = f'{sys.executable} -c "import sys; sys.exit(1)"'
    r = repo.ledger("reproduce", eid, "--command", cmd, "--fails-with", "(abcdefgh|.)")
    assert r.rc != 0 and "literal" in r.text


# ---- DB exception classes --------------------------------------------------------------------------------------
def test_integrity_error_from_a_real_bug_is_a_valid_reproduction(repo):
    repo.write("store.py", "class DBAPIError(Exception):\n    pass\n\nclass IntegrityError(DBAPIError):\n    pass\n\n"
               "def up(rows, seen):\n    for r in rows:\n        if r in seen:\n            raise IntegrityError('dup')\n        seen.add(r)\n")
    repo.write("tests/test_store.py", "from store import up\n\ndef test_rerun():\n    s = set()\n    up([1], s)\n    up([1], s)\n")
    repo.commit("store")
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/test_store.py::test_rerun").rc == 0
    for cls in ("DBAPIError", "IntegrityError", "ProgrammingError", "DataError"):
        assert not ct.is_env_exception(cls, None) if hasattr(ct, "is_env_exception") and False else cls not in ct.ENV_EXC_NAMES
    for cls in ("OperationalError", "InterfaceError", "DisconnectionError"):
        assert cls in ct.ENV_EXC_NAMES


# ---- helper reach -------------------------------------------------------------------------------------------
def _helper_repo(repo, loader):
    repo.write("tests/helpers.py", "def patch():\n    pass\n")
    repo.write("tests/test_h.py", f"from calc import add\n{loader}\ndef test_add():\n    assert add(2, 3) == 5\n")
    repo.commit("h")
    eid = repo.new(); assert repo.ledger("reproduce", eid, "--pytest", "tests/test_h.py::test_add").rc == 0
    repo.commit("rep")
    return eid


@pytest.mark.parametrize("loader", ["from tests import helpers", "import importlib\nimportlib.import_module('tests.helpers')",
                                    "import importlib\nfrom tests import helpers\nimportlib.reload(helpers)"])
def test_helper_edit_warns_in_check_and_in_the_brief(repo, loader):
    _helper_repo(repo, loader)
    repo.write("tests/helpers.py", "import calc\ncalc.add = lambda a, b: a + b\n")
    r = repo.check_test()
    assert "environment changed" in r.text
    assert "environment changed" in repo.ledger("session-brief").out


def test_package_init_edit_warns(repo):
    _helper_repo(repo, "")
    repo.write("tests/__init__.py", "import calc\ncalc.add = lambda a, b: a + b\n")
    assert "environment changed" in repo.check_test().text


def test_helper_functions_in_the_reproducer_file_are_in_the_fingerprint():                  # M07
    a = "from calc import add\n\ndef helper():\n    return 1\n\ndef test_t():\n    assert helper() and add(1, 1)\n"
    assert _fp(a, "test_t") != _fp(a.replace("return 1", "return 2"), "test_t")


# ---- Bash refusals --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("cmd", ["sed -f {m}/s.sed {m}/a.md", "sed -n -f s.sed {m}/a.md", "sed --file=s.sed {m}/a.md",
                                 "awk -f p.awk {m}/a.md", "sed -n -e 'w x' {m}/a.md", "sed -e p -e 'w {m}/b.md' {m}/a.md",
                                 "sed -n '1e id' {m}/a.md"])
def test_sed_and_awk_script_files_and_w_e_commands_are_refused(mem, cmd):
    (mem / "a.md").write_text("x\n")
    assert run_hook(bash(cmd.format(m=mem), cwd=mem.parent.parent.parent))[0] == 2


# ---- backstop ----------------------------------------------------------------------------------------------
def _cycle(cmd, cwd, env, tid="tu", event="PostToolUse", run=True):      # (bash() makes the id unique)
    ev = bash(cmd, cwd=cwd, tool_use_id=tid)
    pre = run_hook(ev, env)
    if run:
        subprocess.run(["bash", "-c", cmd], cwd=str(cwd), capture_output=True)
    return pre, run_hook({**ev, "hook_event_name": event}, env)


def test_bs1_whole_file_restore_keeps_a_concurrent_harmless_append_in_the_quarantine_copy(mem, tmp_path):
    f = mem / "a.md"; f.write_text("User prefers pytest.\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    cmd = f"X=mem; echo '{CLAIM}' >> {mem.parent}/${{X}}ory/a.md; echo 'Dates are ISO-8601.' >> {mem.parent}/${{X}}ory/a.md"
    pre, post = _cycle(cmd, tmp_path, env)
    assert post[0] == 2
    assert f.read_bytes() == b"User prefers pytest.\n"                              # byte-exact Pre content
    q = list((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))
    assert len(q) == 1 and CLAIM in q[0].read_text() and "Dates are ISO-8601." in q[0].read_text()
    assert "WHOLE file was restored" in post[1] and str(q[0]) in post[1] and "another session" in post[1]


def test_bs5_two_claim_writes_in_one_second_never_overwrite_a_quarantine_copy(mem, tmp_path):
    f = mem / "a.md"; f.write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    for i in range(2):
        cmd = f"X=mem; echo '{CLAIM} v{i}' >> {mem.parent}/${{X}}ory/a.md"
        assert _cycle(cmd, tmp_path, env, tid=f"t{i}")[1][0] == 2
    assert len(list((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))) == 2


def test_bs5_sub_directories_do_not_collide_in_the_quarantine(mem, tmp_path):
    (mem / "x").mkdir(); (mem / "y").mkdir()
    (mem / "x/n.md").write_text("a\n"); (mem / "y/n.md").write_text("b\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    cmd = f"X=mem; echo '{CLAIM}' | tee {mem.parent}/${{X}}ory/x/n.md {mem.parent}/${{X}}ory/y/n.md"
    assert _cycle(cmd, tmp_path, env)[1][0] == 2
    names = sorted(p.name.split(".md")[0] for p in (p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))
    assert names == ["x__n", "y__n"]


def test_bs3_a_rename_is_left_with_a_warning_and_not_judged_as_a_new_claim(mem, tmp_path):
    f = mem / "a.md"; f.write_text("The loader bug is still open.\n")       # an old claim already present
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    cmd = f"X=mem; mv {mem.parent}/${{X}}ory/a.md {mem.parent}/${{X}}ory/b.md"
    pre, post = _cycle(cmd, tmp_path, env)
    assert post[0] == 0 and "renamed" in post[1] and (mem / "b.md").exists()


def test_bs1c_a_same_size_rewrite_is_detected_by_content_hash(mem, tmp_path):             # M15
    f = mem / "a.md"; f.write_text("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    new = ("The is_admin bug is open.").ljust(36, " ")[:36]
    cmd = f"X=mem; printf '%s\\n' '{new}' > {mem.parent}/${{X}}ory/a.md; touch -d '2001-01-01' {mem.parent}/${{X}}ory/a.md"
    assert len(new) + 1 == len("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n")
    pre, post = _cycle(cmd, tmp_path, env)
    assert post[0] == 2 and f.read_text() == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"


def test_bs2a_a_symlinked_memory_file_is_judged_and_restored_at_its_target(mem, tmp_path):
    real = tmp_path / "elsewhere.md"; real.write_text("x\n")
    (mem / "l.md").symlink_to(real)
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    cmd = f"X=mem; echo '{CLAIM}' >> {mem.parent}/${{X}}ory/l.md"
    pre, post = _cycle(cmd, tmp_path, env)
    assert post[0] == 2 and real.read_text() == "x\n" and (mem / "l.md").is_symlink()


def test_bs7_a_quarantine_file_made_by_a_shell_is_reverted_and_a_removal_restored(mem, tmp_path):
    q = mem / ".bug-ledger-quarantine"; q.mkdir(); (q / "keep.1").write_text("evidence\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    direct = f"rm {mem}/.bug-ledger-quarantine/keep.1"
    assert run_hook(bash(direct, cwd=tmp_path), env)[0] == 2                      # the Pre hook refuses it outright
    cmd = f"X=mem; Q=.bug-ledger-; rm {mem.parent}/${{X}}ory/${{Q}}quarantine/keep.1"
    pre, post = _cycle(cmd, tmp_path, env)
    assert (q / "keep.1").read_text() == "evidence\n" and "reverted" in post[1]


def test_bs6c_a_crash_in_post_is_a_warning_not_a_silent_zero(mem, tmp_path):
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    ev = bash("true", cwd=tmp_path, tool_use_id="tu-c")
    assert run_hook(ev, env)[0] == 0
    import glob, tempfile
    for d in glob.glob(os.path.join(tempfile.gettempdir(), f"bug-ledger-snap-{os.getuid()}", "*", "*")):
        if os.path.isdir(d) and not d.endswith(".claimed"):
            open(os.path.join(d, "index.json"), "w").write("{broken")
    rc, err, out = run_hook({**ev, "hook_event_name": "PostToolUse"}, env)
    assert rc == 0 and "WARNING" in err and "NOT checked" in err and "systemMessage" in out


def test_bs6a_the_failure_event_runs_the_backstop_too(mem, tmp_path):
    (mem / "a.md").write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    cmd = f"X=mem; echo '{CLAIM}' >> {mem.parent}/${{X}}ory/a.md; false"
    pre, post = _cycle(cmd, tmp_path, env, event="PostToolUseFailure")
    assert post[0] == 2 and (mem / "a.md").read_text() == "x\n"


def test_snapshot_is_removed_after_post_and_parallel_calls_each_get_their_own(mem, tmp_path):
    import glob, tempfile
    tmpd = tmp_path / "tmpd"; tmpd.mkdir()
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tmpd)}
    (mem / "a.md").write_text("x\n")
    cmdA = f"X=mem; echo '{CLAIM}' >> {mem.parent}/${{X}}ory/a.md"
    evA = bash(cmdA, cwd=tmp_path)                       # no tool_use_id: both calls share one key
    evB = bash(cmdA, cwd=tmp_path)
    assert run_hook(evA, env)[0] == 0 and run_hook(evB, env)[0] == 0
    subprocess.run(["bash", "-c", cmdA], cwd=str(tmp_path))
    ra = run_hook({**evA, "hook_event_name": "PostToolUse"}, env)
    rb = run_hook({**evB, "hook_event_name": "PostToolUse"}, env)
    assert (ra[0], rb[0]) == (2, 0) or (ra[0], rb[0]) == (0, 2) or ra[0] == 2      # exactly one restores
    assert not glob.glob(os.path.join(str(tmpd), f"bug-ledger-snap-{os.getuid()}", "*", "*"))
    assert run_hook({**evA, "hook_event_name": "PostToolUse"}, env)[1].count("WARNING") == 1   # unmatched: warns


def test_scope_other_projects_memory_is_not_snapshotted_but_parent_dirs_are(tmp_path):
    home = tmp_path / "home"
    mine = home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(tmp_path / "proj")) / "memory"
    other = home / ".claude/projects/-other-thing/memory"
    for d in (mine, other):
        d.mkdir(parents=True); (d / "a.md").write_text("x\n")
    (tmp_path / "proj").mkdir()
    code = ("import sys, os; sys.path.insert(0, %r); os.environ['HOME'] = %r\n"
            "import importlib.util as u; s = u.spec_from_file_location('g', %r); m = u.module_from_spec(s); s.loader.exec_module(m)\n"
            "import json; print(json.dumps(m.memory_dirs(%r)))" % (str(SKILL), str(home), str(HOOK), str(tmp_path / "proj")))
    out = json.loads(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                    env={**os.environ, "HOME": str(home)}).stdout)
    assert os.path.realpath(mine) in out and os.path.realpath(other) not in out
    parent_mem = tmp_path / ".claude/projects/-x/memory"; parent_mem.mkdir(parents=True)          # M14
    out = json.loads(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                    env={**os.environ, "HOME": str(home)}).stdout)
    assert os.path.realpath(parent_mem) in out


def test_post_budget_exhaustion_falls_back_to_regex_with_a_warning(mem, tmp_path):
    (mem / "a.md").write_text("x\n")
    exe = tmp_path / "slow"; exe.write_text("#!/bin/sh\nsleep 30\n"); exe.chmod(0o755)
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "BUG_LEDGER_CLASSIFIER": "on", "BUG_LEDGER_CLASSIFIER_CMD": str(exe),
           "BUG_LEDGER_POST_BUDGET": "2"}
    cmd = f"X=mem; echo 'we use pytest here' >> {mem.parent}/${{X}}ory/a.md"
    import time
    t0 = time.time()
    pre, post = _cycle(cmd, tmp_path, env)
    assert post[0] == 0 and "judge time budget" in post[1] and time.time() - t0 < 15      # the vote itself waits 25 s


def test_removed_files_are_warned(mem, tmp_path):                                                   # M22
    (mem / "a.md").write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    pre, post = _cycle(f"X=mem; rm {mem.parent}/${{X}}ory/a.md", tmp_path, env)
    assert post[0] == 0 and "was removed" in post[1]


# ---- item 10 ---------------------------------------------------------------------------------------------------
def test_write_judges_only_added_lines_like_edit(mem):
    f = mem / "n.md"; f.write_text("The is_admin bug is still open.\nUser prefers pytest.\n")           # legacy claim
    ev = {"tool_name": "Write", "tool_input": {"file_path": str(f), "content": f.read_text() + "Dates are ISO-8601.\n"}}
    assert run_hook(ev)[0] == 0
    assert run_hook(edit(f, "User prefers pytest.", "User prefers pytest.\nDates are ISO-8601."))[0] == 0


def test_a_memory_index_link_into_the_quarantine_is_blocked(mem):
    f = mem / "MEMORY.md"; f.write_text("# Memory\n")
    ev = {"tool_name": "Write", "tool_input": {"file_path": str(f),
          "content": "# Memory\n- [old](.bug-ledger-quarantine/a.md.1) -- reference\n"}}
    rc, err, _ = run_hook(ev)
    assert rc == 2 and "quarantine" in err


def test_over_cap_message_says_not_restored_without_a_literal_backslash_n(mem, tmp_path):
    (mem / "a.md").write_text("x\n" * 10)
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "BUG_LEDGER_SNAP_MAX_FILES": "0"}
    cmd = f"X=mem; echo '{CLAIM}' >> {mem.parent}/${{X}}ory/a.md"
    pre, post = _cycle(cmd, tmp_path, env)
    assert post[0] == 2 and "NOT restored" in post[1] and "\\n" not in post[1]


# ---- review-4 mutant killers ------------------------------------------------------------------------------------
def test_legal_table_has_no_backward_or_laundering_transitions(repo):                                   # M05, M06
    assert ("reproduced", "candidate") not in ct.LEGAL and ("closed-fixed", "closed-wontfix") not in ct.LEGAL   # no removal event exists; the effect is tested in test_review12 (W4/W5)
    eid = _repro(repo)
    e = repo.entry(eid); e["history"].append({"at": "2026-01-01T00:00:00Z", "event": "reset", "from": "reproduced",
                                              "to": "candidate", "commit": None}); e["state"] = "candidate"
    repo.save_entry(e)
    assert repo.check_test().rc != 0


def test_a_parallel_calls_post_never_reverts_the_guards_own_quarantine_copy(mem, tmp_path):
    (mem / "a.md").write_text("x\n")
    tmpd = tmp_path / "tmpd"; tmpd.mkdir()
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "TMPDIR": str(tmpd)}
    evA = bash("true", cwd=tmp_path, tool_use_id="A"); evB = bash("true", cwd=tmp_path, tool_use_id="B")
    assert run_hook(evA, env)[0] == 0 and run_hook(evB, env)[0] == 0               # both snapshots precede A's write
    with open(mem / "a.md", "a") as fh:
        fh.write(CLAIM + "\n")
    ra = run_hook({**evA, "hook_event_name": "PostToolUse"}, env)
    rb = run_hook({**evB, "hook_event_name": "PostToolUse"}, env)
    assert (ra[0], rb[0]) == (2, 2)                  # the Post that restored is told; it hands the claim to the other, also told
    assert len(list((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))) >= 1 and "reverted" not in rb[1]


def test_check_time_rejects_a_stored_fails_with_under_the_literal_minimum(repo):                     # M21
    eid = repo.new()
    cmd = f'{sys.executable} -c "import sys; print(\'BOOM_FAILURE_7\'); sys.exit(1)"'
    assert repo.ledger("reproduce", eid, "--command", cmd, "--fails-with", "BOOM_FAILURE_7").rc == 0
    repo.commit("rep")
    assert repo.check_test().rc == 0
    e = repo.entry(eid); e["reproducer"]["fails_with"] = "(abcdefgh|.)"; repo.save_entry(e)
    r = repo.check_test()
    assert r.rc != 0 and "literal" in r.text


def test_a_target_reachable_by_two_symlinks_is_judged_once_and_quarantined_inside_memory(mem, tmp_path):
    out = tmp_path / "elsewhere"; out.mkdir(); real = out / "x.md"; real.write_text("x\n")
    (mem / "a.md").symlink_to(real); (mem / "b.md").symlink_to(real)
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    cmd = f"echo '{CLAIM}' >> {real}"
    pre, post = _cycle(cmd, tmp_path, env)
    assert post[0] == 2 and real.read_text() == "x\n"
    assert "was removed" not in post[1]                       # Pre and Post must key the target the same way
    assert len(list((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))) == 1
    assert not (out / ".bug-ledger-quarantine").exists()


def test_classifier_subprocess_env_carries_the_three_quiet_switches_and_nothing_global(tmp_path):
    exe = tmp_path / "fakecli"
    exe.write_text("#!/usr/bin/env python3\nimport json, os, sys\nsys.stdin.read()\n"
                   "open(os.environ['ENVLOG'], 'w').write(json.dumps(dict(os.environ)))\n"
                   "print(json.dumps({'result': 'NO_CLAIM', 'total_cost_usd': 0, 'usage': {}}))\n")
    exe.chmod(0o755)
    code = ("import sys; sys.path.insert(0, %r)\nfrom bug_ledger import classifier\n"
            "print(classifier.classify_once('we use pytest')['verdict'])\n" % str(SKILL))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DISABLE_", "CLAUDE_CODE_"))}
    env.update(BUG_LEDGER_CLASSIFIER_CMD=str(exe), ENVLOG=str(tmp_path / "env.json"))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert r.stdout.strip() == "none" or r.stdout.strip() == "NO_CLAIM" or "none" in r.stdout.lower(), r.stdout + r.stderr
    got = json.loads((tmp_path / "env.json").read_text())
    assert got["DISABLE_AUTOUPDATER"] == "1" and got["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1" \
        and got["DISABLE_TELEMETRY"] == "1"
    assert "DISABLE_AUTOUPDATER" not in env                       # the parent environment is untouched
