"""Memory guard v2: resulting-file judging for Edit/MultiEdit, Bash guard, model classifier + fallback,
session-brief memory lines, migrate-notes titles."""
import json
import os
import stat
import subprocess
import sys

import pytest

from conftest import CLEAN_ENV, HOOK, REG, SKILL, sh

PINNED_PROMPT_SHA256 = "4bf87a15f355949778484d8b12cec438a63aa453f707ff6502bf213f05cd9ade"


def run_hook(event, env=None):
    e = dict(os.environ); e.update(env or {})
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True, env=e)
    return r.returncode, r.stderr, r.stdout


@pytest.fixture
def mem(tmp_path):
    d = tmp_path / ".claude" / "projects" / "-demo" / "memory"
    d.mkdir(parents=True)
    return d


def edit(path, old, new, **kw):
    return {"tool_name": "Edit", "tool_input": {"file_path": str(path), "old_string": old, "new_string": new, **kw}}


# ---- Edit / MultiEdit judged on the resulting file ----------------------------------------
def test_edit_turning_still_open_into_fixed_in_sha_is_blocked(mem):
    f = mem / "note.md"
    f.write_text("# Notes\nThe is_admin default bug is still open.\n")
    rc, err, _ = run_hook(edit(f, "is still open", "was fixed in a3f91c2"))
    assert rc == 2 and "ledger" in err


def test_edit_that_leaves_a_pre_existing_claim_alone_is_allowed(mem):
    f = mem / "note.md"
    f.write_text("# Notes\nThe is_admin default bug is still open.\nUser prefers pytest.\n")
    assert run_hook(edit(f, "User prefers pytest.", "User prefers pytest and short replies."))[0] == 0


def test_edit_that_removes_a_stale_claim_is_allowed(mem):
    f = mem / "note.md"
    f.write_text("# Notes\nThe is_admin default bug is still open.\n")
    assert run_hook(edit(f, "The is_admin default bug is still open.", "Bug status lives in the ledger."))[0] == 0


def test_edit_whose_claim_exists_only_in_the_result_is_caught(mem):
    f = mem / "note.md"
    f.write_text("The is_admin default bug is open.\n")
    assert run_hook(edit(f, "open", "resolved"))[0] == 2      # only the RESULT reads as a status claim


def test_multiedit_is_judged_on_the_result(mem):
    f = mem / "note.md"
    f.write_text("alpha\nThe feed crash is open.\nbeta\n")
    ev = {"tool_name": "MultiEdit", "tool_input": {"file_path": str(f), "edits": [
        {"old_string": "alpha", "new_string": "ALPHA"},
        {"old_string": "is open", "new_string": "was resolved"}]}}
    assert run_hook(ev)[0] == 2
    ev["tool_input"]["edits"] = [{"old_string": "alpha", "new_string": "ALPHA"}]
    assert run_hook(ev)[0] == 0


# ---- Bash ------------------------------------------------------------------------------------
@pytest.mark.parametrize("cmd", [
    "cat >> ~/.claude/projects/-x/memory/n.md <<'EOF'\nthe bug is fixed\nEOF",
    "echo hi | tee /opt/u/.claude/projects/-x/memory/n.md",
    "sed -i 's/open/fixed/' /opt/u/.claude/projects/-x/memory/n.md",
    "cp /tmp/n.md /opt/u/.claude/projects/-x/memory/n.md",
    "mv /tmp/n.md /opt/u/.claude/projects/-x/memory/",
    "python3 -c \"open('/opt/u/.claude/projects/-x/memory/n.md','w').write('x')\"",
    "echo x > /opt/u/.claude/projects/-x/memory/n.md",
])
def test_bash_writes_into_memory_are_refused(cmd):
    rc, err, _ = run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}})
    assert rc == 2 and "Write" in err


@pytest.mark.parametrize("cmd", [
    "cd /opt/u/.claude/projects/-x/memory && ls && cat n.md",
    "cat /opt/u/.claude/projects/-x/memory/n.md",
    "ls /opt/u/.claude/projects/-x/memory 2>/dev/null",
    "grep -rn foo /opt/u/.claude/projects/-x/memory/ 2>&1",
    "echo hi > /tmp/x.txt",
    "git status",
])
def test_bash_reads_and_unrelated_commands_are_allowed(cmd):
    assert run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}})[0] == 0


def test_bash_cd_into_memory_then_relative_write_is_refused():
    cmd = "cd /opt/u/.claude/projects/-x/memory && echo 'the bug is fixed' >> n.md"
    assert run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}})[0] == 2


# ---- classifier -------------------------------------------------------------------------------
FAKE = '''#!/usr/bin/env python3
import fcntl, json, os, sys
data = sys.stdin.read()
log = os.environ["FAKE_LOG"]
with open(log, "a+") as fh:
    fcntl.flock(fh, fcntl.LOCK_EX); fh.seek(0); n = sum(1 for _ in fh)
    fh.write(json.dumps({"argv": sys.argv[1:], "stdin": data, "cwd": os.getcwd(), "ls": os.listdir("."), "n": n}) + "\\n")
    fcntl.flock(fh, fcntl.LOCK_UN)
mode = os.environ.get("FAKE_MODE", "keyword")
def ans(a): print(json.dumps({"result": a, "total_cost_usd": 0.0001, "usage": {"input_tokens": 700}}))
if mode == "crash":
    sys.stderr.write("boom"); sys.exit(1)
elif mode == "garbage": ans("I am not sure")
elif mode == "one_claim": ans("STATUS_CLAIM" if n == 0 else "NO_CLAIM")
elif mode == "two_error_one_none":
    if n < 2: sys.stderr.write("boom"); sys.exit(1)
    ans("NO_CLAIM")
elif mode == "prefixed": ans("Answer: STATUS_CLAIM")
elif mode == "both": ans("NO_CLAIM, not STATUS_CLAIM")
elif mode == "isError": print(json.dumps({"is_error": True, "result": "Credit balance is too low"}))
else: ans("STATUS_CLAIM" if "wobble" in data else "NO_CLAIM")
'''


@pytest.fixture
def fake(tmp_path):
    exe = tmp_path / "fakeclaude"
    exe.write_text(FAKE); exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "fake.log"
    env = {"BUG_LEDGER_CLASSIFIER": "on", "BUG_LEDGER_CLASSIFIER_CMD": str(exe), "FAKE_LOG": str(log)}
    return env, log


def write_event(mem, text):
    return {"tool_name": "Write", "tool_input": {"file_path": str(mem / "n.md"), "content": text}}


def test_classifier_blocks_a_claim_the_regex_misses(mem, fake):
    env, log = fake
    text = "The wobble in the pricing model is a thing of the past."      # no regex vocabulary
    assert run_hook(write_event(mem, text))[0] == 0                       # regex alone allows (classifier off)
    rc, err, _ = run_hook(write_event(mem, text), env)
    assert rc == 2 and "model classifier" in err and "wobble" in err
    assert run_hook(write_event(mem, "User prefers short replies."), env)[0] == 0   # and allows a benign line


def test_classifier_call_is_isolated_and_gets_only_the_added_text_as_delimited_data(mem, fake, tmp_path):
    env, log = fake
    from bug_ledger import classifier
    (tmp_path / "CLAUDE.md").write_text("decoy")
    f = mem / "n.md"; f.write_text("old line one\nold line two\n")
    run_hook(edit(f, "old line two", "old line two\n- brand new line"), env)
    call = json.loads(log.read_text().splitlines()[-1])
    a = call["argv"]
    assert a[a.index("--system-prompt") + 1] == classifier.PROMPT          # frozen prompt IS the system prompt
    assert a[a.index("--model") + 1] == "claude-haiku-5-5"
    assert a[a.index("--setting-sources") + 1] == ""                       # no user/project/local settings
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
                 "--exclude-dynamic-system-prompt-sections"):
        assert flag in a
    assert a[a.index("--tools") + 1] == ""
    assert "brand new line" not in " ".join(a)                              # the note is never an argv token
    assert call["stdin"] == ("Judge only the ADDED text, read in the light of its CONTEXT.\n<context>\nold line one\n"
                             "old line two\n</context>\n<added>\n- brand new line\n</added>")   # delimited; '-' safe
    assert call["ls"] == [] and call["cwd"] != str(tmp_path) and "bug-ledger-cls-" in call["cwd"]   # empty fresh cwd


def test_votes_run_in_parallel_and_any_claim_blocks(mem, fake):
    env, log = fake
    run_hook(write_event(mem, "User prefers short replies."), env)
    assert len(log.read_text().splitlines()) == 3                          # 3 votes, default
    env1 = {**env, "BUG_LEDGER_CLASSIFIER_VOTES": "1"}
    log.unlink()
    run_hook(write_event(mem, "User prefers short replies."), env1)
    assert len(log.read_text().splitlines()) == 1


def test_prompt_is_frozen():
    from bug_ledger import classifier
    assert classifier.PROMPT_SHA256 == PINNED_PROMPT_SHA256


@pytest.mark.parametrize("mode", ["crash", "garbage"])
def test_classifier_failure_falls_back_to_regex_with_a_warning_never_silently(mem, fake, mode):
    env, log = fake
    env = {**env, "FAKE_MODE": mode}
    rc, err, out = run_hook(write_event(mem, "User prefers short replies."), env)
    assert rc == 0 and "WARNING" in err and "classifier" in err
    assert "systemMessage" in json.loads(out)
    # the regex verdict still applies when the classifier is down
    assert run_hook(write_event(mem, "The retry bug is still open."), env)[0] == 2


def test_classifier_off_is_never_called_and_recursion_is_guarded(mem, fake):
    env, log = fake
    run_hook(write_event(mem, "User prefers short replies."), {**env, "BUG_LEDGER_CLASSIFIER": "off"})
    assert not log.exists()
    assert run_hook(write_event(mem, "The retry bug is still open."), {"BUG_LEDGER_CLASSIFYING": "1"})[0] == 0


# ---- regex edge: bug_ledger word boundary -----------------------------------------------------
def test_pointer_naming_the_bug_ledger_command_is_not_blocked(mem):
    assert run_hook(write_event(mem, "Use `python -m bug_ledger status` to see which bugs are open."))[0] == 0
    # no lesson-style opener: only the pointer exemption (which must see 'ledger' inside 'bug_ledger') applies
    assert run_hook(write_event(mem, "Status of bugs: query bug_ledger status to see which bugs are open."))[0] == 0


# ---- brief + migrate --------------------------------------------------------------------------
def test_session_brief_lists_memory_status_lines_as_unverified(repo, mem):
    (mem / "old.md").write_text("# n\nThe is_admin default bug is still open.\nUser prefers pytest.\n")
    out = repo.ledger("session-brief", "--memory-dir", str(mem)).out
    assert "UNVERIFIED" in out and "the ledger is the only bug-status source" in out
    assert "old.md:2" in out and "pytest" not in out
    assert "UNVERIFIED" not in repo.ledger("session-brief", "--memory-dir", str(mem / "nonexistent")).out


def test_migrate_titles_are_neutral_and_cover_a_mechanism_named_claim(repo, tmp_path):
    notes = tmp_path / "n"; notes.mkdir()
    (notes / "a.md").write_text(
        "is_admin defaulting to 0.0 is still open; do not trust the output until it lands.\n"   # reviewer's miss
        "The null-customer bug has been fixed.\n"
        "Rule: never mark a bug fixed without a test.\n")
    r = repo.ledger("migrate-notes", str(notes))
    assert r.rc == 0
    ids = [l.split()[0] for l in r.out.splitlines()]
    assert len(ids) == 2
    titles = [repo.entry(i)["title"] for i in ids]
    assert titles == ["is_admin defaulting to 0.0", "The null-customer bug"]
    assert all(repo.entry(i)["state"] == "candidate" for i in ids)


def test_install_snippet_guards_bash_too(tmp_path):
    t = tmp_path / "t"; t.mkdir()
    r = sh([sys.executable, "-m", "bug_ledger", "install", str(t)], tmp_path)
    assert "Bash" in json.loads(r.out)["hooks"]["PreToolUse"][0]["matcher"]
