"""Third-review fixes: B1 (structure is context, not a verdict, when a model is available), B2 (subsequence history +
reopen), B3 (module-level fingerprint + conftest warning), and items 1-9."""
import json
import os
import stat
import subprocess
import sys

import pytest

from conftest import BUGGY, FIXED, HOOK, REG, SKILL, git, sh
from test_hook_v2 import FAKE, edit, mem, run_hook, write_event  # noqa: F401


@pytest.fixture
def fake(tmp_path):
    exe = tmp_path / "fakeclaude"
    exe.write_text(FAKE); exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return {"BUG_LEDGER_CLASSIFIER": "on", "BUG_LEDGER_CLASSIFIER_CMD": str(exe), "FAKE_LOG": str(tmp_path / "f.log")}


# ---- B1 -----------------------------------------------------------------------------------------------------
def _harmless_edit(mem):
    f = mem / "n.md"; f.write_text("# Conventions\n\n## Fixed conventions\n- Dates are ISO-8601.\n")
    return edit(f, "- Dates are ISO-8601.", "- Dates are ISO-8601.\n- All timestamps are stored in UTC.")


def test_b1_structure_is_context_not_a_verdict_when_the_classifier_answers(mem, fake):
    rc, err, _ = run_hook(_harmless_edit(mem), fake)                       # model says NO_CLAIM
    assert rc == 0, err


def test_b1_regex_only_mode_blocks_on_structure_with_a_warning(mem, fake):
    ev = _harmless_edit(mem)
    rc, err, _ = run_hook(ev)                                              # classifier off
    assert rc == 2 and "structure" in err and "regex-only" in err
    rc, err, _ = run_hook(ev, {**fake, "FAKE_MODE": "crash"})              # every vote errors
    assert rc == 2 and "regex-only" in err and "WARNING" in err
    rc, err, _ = run_hook(ev, {"BUG_LEDGER_CLASSIFIER": "auto", "BUG_LEDGER_CLASSIFIER_CMD": "no-such-cli"})
    assert rc == 2 and "not on the hook's PATH" in err                     # classifier missing


def test_b1_the_ledgers_own_pointer_line_is_always_exempt(mem):
    f = mem / "n.md"; f.write_text("# Project notes\n\n## Known bugs\n")
    ptr = "- Bug status lives in the ledger: run `python -m bug_ledger status`; never copy the list here."
    assert run_hook(edit(f, "## Known bugs", "## Known bugs\n" + ptr))[0] == 0     # classifier off


def test_b1_a_model_claim_still_blocks_under_a_neutral_heading(mem, fake):
    f = mem / "n.md"; f.write_text("# Notes\n\n## Backlog wobble\n- x\n")
    rc, err, _ = run_hook(edit(f, "- x", "- x\n- the wobble in pricing model persists"), fake)
    assert rc == 2 and "model classifier" in err


def test_x6_a_replaced_placeholder_line_counts_as_added(mem):             # "- (none)" -> "- item": a replace opcode
    f = mem / "n.md"; f.write_text("# Notes\n\n## Open issues\n- (none)\n")
    rc, err, _ = run_hook(edit(f, "- (none)", "- loader drops rows with apostrophes"))
    assert rc == 2 and "structure" in err


def test_x2_placeholders_are_not_claims_and_x1_open_questions_are_neutral(mem):
    f = mem / "n.md"; f.write_text("# Notes\n\n## Open issues\n")
    assert run_hook(edit(f, "## Open issues", "## Open issues\n- (none yet)"))[0] == 0
    f.write_text("# Notes\n\n## Open questions\n- a\n")
    assert run_hook(edit(f, "- a", "- a\n- which loader to use for the new feed"))[0] == 0


def test_x4_an_item_added_to_a_list_of_status_items_is_blocked_in_regex_mode(mem):
    f = mem / "n.md"; f.write_text("# Notes\n\n- The feed crash is still open.\n- The is_admin default bug is fixed.\n")
    rc, err, _ = run_hook(edit(f, "is fixed.\n", "is fixed.\n- nightly rollup double counts refunds\n"))
    assert rc == 2 and "structure" in err


# ---- NB4 / NB9 ------------------------------------------------------------------------------------------------
def test_nb4_unrebuildable_edits_block_instead_of_losing_context(mem):
    f = mem / "bin.md"; f.write_bytes(b"# Notes\n\n## Open issues\n\xff\xfe broken bytes\n")
    rc, err, _ = run_hook(edit(f, "broken bytes", "broken bytes\n- bare item"))
    assert rc == 2 and "cannot be judged" in err
    g = mem / "n.md"; g.write_text("# Notes\n## Open issues\n- a\n")
    rc, err, _ = run_hook(edit(g, "text that is not in the file", "- bare item"))
    assert rc == 2 and "cannot be judged" in err


def test_nb9_malformed_hook_json_warns_but_fails_open():
    for raw in ("not json", "", "[1, 2]"):
        r = subprocess.run([sys.executable, str(HOOK)], input=raw, capture_output=True, text=True)
        assert r.returncode == 0 and "WARNING" in r.stderr and "systemMessage" in r.stdout


def test_w4_a_guard_crash_on_a_memory_write_fails_closed():
    ev = {"tool_name": "Write", "tool_input": "memory/.claude/projects/x"}      # tool_input is not an object
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(ev), capture_output=True, text=True)
    assert r.returncode == 2 and "crashed" in r.stderr


# ---- NB1: allowlist + backstop ------------------------------------------------------------------------------------
def bash(cmd, cwd=None, **extra):
    import uuid
    if extra.get("tool_use_id"):                  # every call gets a unique id, as Claude Code sends (a shared id makes
        extra["tool_use_id"] += "-" + uuid.uuid4().hex[:8]       # two suites claim each other's snapshot)
    ev = {"tool_name": "Bash", "tool_input": {"command": cmd}, "session_id": "t", **extra}
    if cwd: ev["cwd"] = str(cwd)
    return ev


@pytest.mark.parametrize("cmd", [
    "sed -n 1,2p {m}/a.md", "find {m} -name '*.md'", "awk 'NR<3' {m}/a.md", "echo '--- a'; cat {m}/a.md",
    "for f in {m}/*.md; do head -1 \"$f\"; done", "sort {m}/a.md | uniq -c", "test -f {m}/a.md && cat {m}/a.md",
    "du -sh {m}", "git -C {m} log -p a.md", "cat {m}/a.md 2>/dev/null || true"])
def test_nb1_ordinary_read_only_commands_are_allowed(mem, cmd):
    (mem / "a.md").write_text("User prefers pytest.\n")
    assert run_hook(bash(cmd.format(m=mem), cwd=mem.parent.parent.parent))[0] == 0


@pytest.mark.parametrize("cmd", [
    "sed -i s/a/b/ {m}/a.md", "sed -n 'w {m}/b.md' {m}/a.md", "find {m} -exec rm {{}} +", "find {m} -delete",
    "awk 'BEGIN{{system(\"x\")}}' {m}/a.md", "awk '{{print > \"{m}/b.md\"}}' {m}/a.md", "sort -o {m}/a.md {m}/a.md",
    "git -C {m} diff --no-index --output={m}/a.md /dev/null /dev/null", "cat $(echo {m}/a.md)",
    "cat <(sed -i s/a/b/ {m}/a.md)", "cat {m}/a.md & sed -i s/a/b/ {m}/a.md", "LESSOPEN='|sed -i s/a/b/ %s' less {m}/a.md",
    "ls () ( sed -i s/a/b/ \"$1\" ); ls {m}/a.md", "if sed -i s/a/b/ {m}/a.md; then echo; fi"])
def test_nb1_writing_forms_are_refused_by_the_pre_hook(mem, cmd):
    (mem / "a.md").write_text("User prefers pytest.\n")
    assert run_hook(bash(cmd.format(m=mem), cwd=mem.parent.parent.parent))[0] == 2


def _pre_exec_post(cmd, cwd, env):
    ev = bash(cmd, cwd=cwd, tool_use_id="tu-1")
    pre = run_hook(ev, env)
    if pre[0] != 0:
        return pre, None
    subprocess.run(["bash", "-c", cmd], cwd=str(cwd), capture_output=True)
    return pre, run_hook({**ev, "hook_event_name": "PostToolUse"}, env)


def test_nb1_backstop_restores_a_shell_written_status_claim_and_quarantines_it(mem, tmp_path):
    f = mem / "a.md"; f.write_text("User prefers pytest.\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    # the path is built from a variable the pre-hook cannot see: a documented gap that the backstop closes
    cmd = f"X=mem; echo 'The is_admin bug is still open.' >> {mem.parent}/${{X}}ory/a.md"
    pre, post = _pre_exec_post(cmd, tmp_path, env)
    assert pre[0] == 0 and post[0] == 2 and "restored" in post[1] and "quarantine" in post[1]
    assert f.read_text() == "User prefers pytest.\n"
    q = list((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))
    assert len(q) == 1 and "The is_admin bug is still open." in q[0].read_text() and str(q[0]) in post[1]
    assert not q[0].name.endswith(".md")                                    # never read as a memory note


def test_nb1_backstop_leaves_a_shell_written_harmless_line_with_a_warning(mem, tmp_path):
    f = mem / "a.md"; f.write_text("User prefers pytest.\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    cmd = f"X=mem; echo 'User prefers short replies.' >> {mem.parent}/${{X}}ory/a.md"
    pre, post = _pre_exec_post(cmd, tmp_path, env)
    assert post[0] == 0 and "not a status claim; left in place" in post[1] and "WARNING" in post[1]
    assert f.read_text() == "User prefers pytest.\nUser prefers short replies.\n"
    assert not (mem / ".bug-ledger-quarantine").exists()


def test_nb1_backstop_leaves_a_concurrent_sessions_write_that_our_command_did_not_touch(mem, tmp_path):
    (mem / "a.md").write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    ev = bash("echo hi", cwd=tmp_path, tool_use_id="tu-conc")
    assert run_hook(ev, env)[0] == 0                                          # Pre: snapshot
    (mem / "other_session.md").write_text("# Lessons\n- Pin the timezone when comparing checkout times.\n")
    (mem / "a.md").write_text("x\nUser prefers pytest.\n")                    # another session edits too
    rc, err, _ = run_hook({**ev, "hook_event_name": "PostToolUse"}, env)
    assert rc == 0 and "left in place" in err
    assert (mem / "other_session.md").read_text().startswith("# Lessons")
    assert (mem / "a.md").read_text().endswith("User prefers pytest.\n")


def test_nb1_backstop_regex_only_mode_still_judges_and_quarantines_before_restoring(mem, tmp_path):
    f = mem / "a.md"; f.write_text("# n\n\n## Open issues\n- (none)\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "BUG_LEDGER_CLASSIFIER": "off"}
    cmd = f"X=mem; echo '- loader drops apostrophes' >> {mem.parent}/${{X}}ory/a.md"
    pre, post = _pre_exec_post(cmd, tmp_path, env)
    assert post[0] == 2 and "quarantine copy" in post[1]
    assert "loader drops apostrophes" in next((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith("."))).read_text()
    assert "apostrophes" not in f.read_text()


def test_nb1_backstop_is_quiet_when_memory_is_unchanged_and_warns_without_a_snapshot(mem, tmp_path):
    (mem / "a.md").write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    pre, post = _pre_exec_post("echo hi", tmp_path, env)
    assert pre[0] == 0 and post[0] == 0 and post[1] == ""
    rc, err, _ = run_hook({**bash("echo hi", cwd=tmp_path, tool_use_id="never-snapshotted"),
                           "hook_event_name": "PostToolUse"}, env)
    assert rc == 0 and "WARNING" in err and "snapshot" in err


def test_nb1_snapshot_cap_is_disclosed_and_oversize_files_are_not_restorable(mem, tmp_path):
    for i in range(3):
        (mem / f"f{i}.md").write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem), "BUG_LEDGER_SNAP_MAX_FILES": "1"}
    pre, post = _pre_exec_post(f"echo 'The feed crash is still open.' >> {mem.parent}/${{X:-memory}}/f2.md", tmp_path, env)
    assert "snapshot is capped" in pre[1]
    assert post[0] == 2 and "cannot be restored" in post[1]
    assert list((p for p in (mem / ".bug-ledger-quarantine").iterdir() if not p.name.startswith(".")))                   # the copy exists regardless


def test_quarantine_folder_is_not_walked_as_memory_by_the_backstop(mem, tmp_path):
    (mem / "a.md").write_text("x\n")
    env = {"BUG_LEDGER_MEMORY_DIRS": str(mem)}
    ev = bash("echo hi", cwd=tmp_path, tool_use_id="tu-q")
    assert run_hook(ev, env)[0] == 0
    q = mem / ".bug-ledger-quarantine"; q.mkdir()
    (q / "other.md.20261214T000000Z").write_text("The feed crash is still open.\n")   # another session quarantines
    rc, err, _ = run_hook({**ev, "hook_event_name": "PostToolUse"}, env)
    # the quarantine folder is written only by the guard: a shell-made file there is reverted, with a warning, and
    # is never judged as a memory note
    assert rc == 0 and "was reverted" in err and "BLOCKED" not in err and not (q / "other.md.20261214T000000Z").exists()


def test_quarantine_is_ignored_by_migrate_notes(repo, mem):
    q = mem / ".bug-ledger-quarantine"; q.mkdir()
    (q / "a.md").write_text("The feed crash is still open.\n")                # even with a .md name
    r = repo.ledger("migrate-notes", str(mem), "--dry-run", "--no-model")
    assert "feed crash" not in r.out


# ---- B2: subsequence history + reopen ------------------------------------------------------------------------------------
def committed_fix(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG); repo.commit("rep")
    repo.write("calc.py", FIXED); assert repo.ledger("fix", eid).rc == 0; repo.commit("fix")
    return eid


def test_b2_git_revert_of_a_fix_is_recoverable_with_reopen_and_the_entry_survives(repo):
    eid = committed_fix(repo)
    git(repo.path, "revert", "--no-edit", "HEAD")
    red = repo.check_test()
    assert red.rc != 0 and f"bug_ledger reopen {eid}" in red.text            # the red message names the remedy
    r = repo.ledger("fix", eid)
    assert r.rc == 1 and "reopen" in r.err                                   # commands that append refuse first
    assert repo.ledger("reopen", eid).rc == 0
    assert repo.check_test().rc == 0
    e = repo.entry(eid)
    assert e["state"] == "reproduced" and [h["event"] for h in e["history"]] == ["created", "reproduced", "fixed", "reopened"]
    assert eid in repo.ledger("session-brief").out                           # open again
    repo.commit("reopened"); repo.write("calc.py", FIXED)
    assert repo.ledger("fix", eid).rc == 0 and repo.check_test().rc == 0


def test_b2_code_only_revert_reopens_a_closed_fixed_entry(repo):
    eid = committed_fix(repo)
    repo.write("calc.py", BUGGY); repo.commit("code revert")
    assert repo.check_test().rc != 0                                          # regression
    assert repo.ledger("reopen", eid).rc == 0 and repo.check_test().rc == 0
    assert repo.entry(eid)["state"] == "reproduced"


def test_b2_reopen_refuses_when_there_is_nothing_to_reopen(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG); repo.commit("rep")
    r = repo.ledger("reopen", eid)
    assert r.rc == 1 and "nothing to reopen" in r.err


def test_b2_union_merge_that_keeps_both_sides_events_is_green(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG); repo.commit("rep")
    git(repo.path, "checkout", "-qb", "A"); assert repo.ledger("patch", eid).rc == 0; repo.commit("A patch")
    git(repo.path, "checkout", "-q", "main"); git(repo.path, "checkout", "-qb", "B")
    repo.write("calc.py", FIXED); assert repo.ledger("fix", eid).rc == 0; repo.commit("B fix")
    git(repo.path, "checkout", "-q", "main"); git(repo.path, "merge", "-q", "--no-edit", "A")
    assert sh(["git", "merge", "--no-edit", "B"], repo.path).rc == 1           # conflicts on the entry
    a = json.loads(sh(["git", "show", f"A:.ledger/bugs/{eid}.json"], repo.path).out)
    b = json.loads(sh(["git", "show", f"B:.ledger/bugs/{eid}.json"], repo.path).out)
    u = dict(b); fe = dict(b["history"][-1]); fe["from"] = "patched"; u["history"] = a["history"] + [fe]
    repo.save_entry(u); repo.commit("merge B")
    assert repo.check_test().rc == 0


# ---- B3: module-level fingerprint ------------------------------------------------------------------------------------------
CASES_TESTS = ("import pytest\nfrom calc import add\n\nCASES = [(2, 3, 5)]\n\n"
               "@pytest.mark.parametrize('a,b,want', CASES)\ndef test_p(a, b, want):\n    assert add(a, b) == want\n")


def _p_repo(repo):
    repo.write("tests/test_p.py", CASES_TESTS); repo.commit("p")
    eid = repo.new(); r = repo.ledger("reproduce", eid, "--pytest", "tests/test_p.py::test_p[2-3-5]")
    assert r.rc == 0, r.text
    return eid


def test_b3_editing_parametrize_data_or_patching_at_module_level_is_red_and_fix_is_refused(repo):
    eid = _p_repo(repo)
    repo.write("tests/test_p.py", CASES_TESTS.replace("(2, 3, 5)", "(0, 0, 0)"))
    red = repo.check_test()
    assert red.rc != 0 and "changed" in red.text and repo.ledger("fix", eid).rc == 1
    repo.write("tests/test_p.py", CASES_TESTS + "\nadd = lambda a, b: a + b\n")
    assert repo.check_test().rc != 0 and repo.ledger("fix", eid).rc == 1
    repo.write("tests/test_p.py", CASES_TESTS + "\nglobals()['add'] = lambda a, b: a + b\n")
    assert repo.check_test().rc != 0 and repo.ledger("fix", eid).rc == 1


def test_b3_comments_and_whitespace_do_not_change_the_fingerprint(repo):
    eid = _p_repo(repo)
    txt = CASES_TESTS.replace("CASES = [(2, 3, 5)]", "# a comment\nCASES = [ (2,  3, 5) ]   # trailing")
    repo.write("tests/test_p.py", txt)
    assert repo.check_test().rc == 0                                          # still open, still green


def test_b3_conftest_change_is_a_warning_not_red(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    repo.write("tests/conftest.py", "# harmless comment\n")
    out = repo.check_test()
    assert out.rc == 0 and "reproducer environment changed since it was recorded: 1 file(s)" in out.text


# ---- NB2 / NB3 -------------------------------------------------------------------------------------------------------------
def test_nb2_illegal_transitions_in_history_are_red(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG); repo.commit("rep")
    e = repo.entry(eid)
    e["history"].append({"at": "2026-01-01T00:00:00Z", "event": "closed", "from": "reproduced",
                         "to": "closed-unconfirmed", "reason": "x"})
    e["state"], e["close_reason"] = "closed-unconfirmed", "x"
    repo.save_entry(e)
    red = repo.check_test()
    assert red.rc != 0 and "illegal transition" in red.text


@pytest.mark.parametrize("pattern", [".", r"\S", "(?s).+", "Error", "x?", "(?:abcdefghij)?"])
def test_nb3_fails_with_needs_literal_text(repo, pattern):
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--command", "python3 -c 'import sys; sys.exit(3)'", "--fails-with", pattern)
    assert r.rc == 1 and "literal" in r.err


ENVS = {"test_url": "import urllib.error\n\ndef test_url():\n    raise urllib.error.URLError('unreachable')\n",
        "test_timeout": "import subprocess\n\ndef test_timeout():\n    raise subprocess.TimeoutExpired('x', 1)\n"}


@pytest.mark.parametrize("name", ["test_url", "test_timeout"])
def test_nb3_more_environment_exceptions_are_not_verdicts(repo, name):
    repo.write(f"tests/test_{name}.py", ENVS[name]); repo.commit("env")
    r = repo.ledger("reproduce", repo.new(), "--pytest", f"tests/test_{name}.py::{name}")
    assert r.rc == 1 and "environment" in r.err and "--environmental-ok" not in r.err


# ---- NB5 / NB6 / NB7 ---------------------------------------------------------------------------------------------------------
def test_nb5_brief_counts_malformed_and_regressed_entries(repo):
    eid = committed_fix(repo)
    repo.write("calc.py", BUGGY)
    out = repo.ledger("session-brief").out
    assert "1 regressed" in out.splitlines()[0]
    p = repo.path / ".ledger/bugs" / f"{eid}.json"
    p.write_text("<<<<<<< HEAD\n{}\n=======\n{}\n>>>>>>> B\n")
    out = repo.ledger("session-brief").out
    assert "1 malformed" in out.splitlines()[0] and "unreadable JSON" in out


def test_nb6_shallow_clone_says_how_deep_history_was_checked(repo, tmp_path):
    committed_fix(repo)
    clone = tmp_path / "shallow"
    assert sh(["git", "clone", "-q", "--depth", "1", f"file://{repo.path}", str(clone)], tmp_path).rc == 0
    out = sh([sys.executable, "-m", "bug_ledger", "check"], clone, env=repo.env())
    assert "history checked only to depth 1 (shallow clone)" in out.text


def test_nb7_install_snippet_covers_notebookedit_timeouts_and_the_post_hook(repo):
    out = repo.ledger("install", str(repo.path), "--force").out
    start = out.index("{"); snippet = json.loads(out[start: out.rindex("}") + 1])["hooks"]
    pre = snippet["PreToolUse"][0]
    assert "NotebookEdit" in pre["matcher"] and pre["hooks"][0]["timeout"] == 90
    assert snippet["PostToolUse"][0]["matcher"] == "Bash"
    from bug_ledger import classifier
    assert classifier.timeout() == 25 and classifier.timeout() < pre["hooks"][0]["timeout"]


def test_h6_a_candidate_that_carries_a_reproducer_cannot_be_closed_unconfirmed(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    e = repo.entry(eid)
    e["state"] = "candidate"; e["history"] = e["history"][:1]                  # consistent, but it keeps its reproducer
    repo.save_entry(e)
    r = repo.ledger("close", eid, "--as", "unconfirmed", "--reason", "x")
    assert r.rc == 1 and "cannot be closed as unconfirmed" in r.err


def test_b1_dollar_paren_is_refused(mem):
    assert run_hook(bash(f"cat $(echo {mem}/a.md)", cwd=mem.parent))[0] == 2


def test_quarantine_folder_cannot_be_written_through_tools_or_bash(mem, tmp_path):
    q = mem / ".bug-ledger-quarantine"; q.mkdir()
    for tool_input in ({"file_path": str(q / "notes.md"), "content": "User prefers pytest."},):    # harmless text too
        rc, err, _ = run_hook({"tool_name": "Write", "tool_input": tool_input})
        assert rc == 2 and "written only by the bug-ledger guard" in err
    rc, err, _ = run_hook(edit(q / "notes.md", "a", "b"))
    assert rc == 2 and "written only by the bug-ledger guard" in err
    assert run_hook({"tool_name": "NotebookEdit", "tool_input": {"notebook_path": str(q / "n.ipynb"),
                                                                  "new_source": "x"}})[0] == 2
    assert run_hook(bash(f"echo x > {q}/a", cwd=tmp_path))[0] == 2
    odd = tmp_path / "custom" / ".bug-ledger-quarantine"; odd.mkdir(parents=True)     # not under a memory layout
    assert run_hook(bash(f"echo x > {odd}/a", cwd=tmp_path))[0] == 2
    assert run_hook(bash(f"cat {q}/a 2>/dev/null || true", cwd=tmp_path))[0] == 0     # read-only still fine
    assert run_hook({"tool_name": "Write", "tool_input": {"file_path": str(mem / "ok.md"),
                                                           "content": "User prefers pytest."}})[0] == 0
