"""Release-blocker fixes: the plugin-aware `install` message, cross-project memory scope, and the opt-in guard
(the memory guard acts only in a project that has adopted the ledger, unless BUG_LEDGER_GUARD=all)."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys

import pytest

from conftest import CLEAN_ENV, HOOK, SKILL, git, make_repo, sh

CLAIM = "The is_admin bug is still open."


def _env(extra=None, drop=()):
    e = {k: v for k, v in os.environ.items() if k not in drop}
    e.update(extra or {})
    return e


def hook(event, env):
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True, env=env)
    return r.returncode, r.stderr, r.stdout


# ---------------------------------------------------------------------------------------------- B2: install message
def _install(target, env, skill_dir=SKILL):
    env = dict(env, PYTHONPATH=str(skill_dir))
    return sh([sys.executable, "-m", "bug_ledger", "install", str(target)], target.parent, env=env)


def test_install_under_a_plugin_prints_one_line_and_no_json(tmp_path):
    target = tmp_path / "t"; target.mkdir()
    env = {k: v for k, v in CLEAN_ENV.items() if k != "CLAUDE_PLUGIN_ROOT"}
    env["CLAUDE_PLUGIN_ROOT"] = str(tmp_path / "plug")
    r = _install(target, env)
    assert r.rc == 0, r.text
    assert r.out.strip() == "", f"plugin install must print no JSON on stdout: {r.out!r}"
    assert '"hooks"' not in r.text and "{" not in r.text.split("installed:", 1)[1].split("\n", 1)[1]
    lines = [ln for ln in r.err.splitlines() if not ln.startswith("installed:")]
    assert len(lines) == 1 and "registers its own hooks" in lines[0] and "nothing to add" in lines[0], r.err
    assert (target / "tests/test_bug_ledger.py").is_file() and (target / ".ledger/bugs").is_dir()


def test_install_from_a_plugin_cache_path_is_also_a_plugin_install(tmp_path):
    cache = tmp_path / "home" / "plugins" / "cache" / "mk" / "bug-ledger" / "0.1.0" / "skills" / "bug-ledger"
    cache.mkdir(parents=True)
    shutil.copytree(SKILL / "bug_ledger", cache / "bug_ledger", ignore=shutil.ignore_patterns("__pycache__"))
    target = tmp_path / "t"; target.mkdir()
    env = {k: v for k, v in CLEAN_ENV.items() if k != "CLAUDE_PLUGIN_ROOT"}
    r = _install(target, env, skill_dir=cache)
    assert r.rc == 0, r.text
    assert r.out.strip() == "" and '"hooks"' not in r.text and str(cache) not in r.text, r.text
    assert "registers its own hooks" in r.err and "nothing to add" in r.err


def test_manual_install_prints_the_json_under_a_manual_only_heading(tmp_path):
    target = tmp_path / "t"; target.mkdir()
    env = {k: v for k, v in CLEAN_ENV.items() if k != "CLAUDE_PLUGIN_ROOT"}
    r = _install(target, env)
    assert r.rc == 0, r.text
    assert json.loads(r.out)["hooks"]["PreToolUse"]                                  # the JSON, parseable, on stdout
    heading = [ln for ln in r.err.splitlines() if ln.startswith("MANUAL")]
    assert len(heading) == 1 and "NON-PLUGIN" in heading[0] and "Do NOT add it when the plugin is installed" in heading[0], r.err
    assert "registers its own hooks" not in r.err


# ------------------------------------------------------------------------------------- B3: cross-project memory scope
def _memdir(home, project_path):
    d = home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(project_path)) / "memory"
    d.mkdir(parents=True)
    return d


def _bash_cycle(cmd, cwd, env, tid):
    ev = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd), "tool_use_id": tid}
    pre = hook(ev, env)
    if pre[0] != 0:
        return pre, None
    subprocess.run(["bash", "-c", cmd], cwd=str(cwd), capture_output=True, env=env)
    return pre, hook({**ev, "hook_event_name": "PostToolUse"}, env)


def test_a_bash_call_in_project_a_never_snapshots_or_restores_project_bs_memory(tmp_path):
    home = tmp_path / "home"
    A, B = home / "work" / "A", home / "work" / "B"
    A.mkdir(parents=True); B.mkdir(parents=True)
    mem_a, mem_b = _memdir(home, A), _memdir(home, B)
    (mem_a / "n.md").write_text("User prefers pytest.\n")
    (mem_b / "n.md").write_text("User prefers pytest.\n")
    env = _env({"HOME": str(home), "TMPDIR": str(tmp_path / "tmp")})
    os.makedirs(env["TMPDIR"])
    # the path is built from a variable the pre-hook cannot see: only the backstop could catch it
    cmd_b = f"X=mem; echo '{CLAIM}' >> {mem_b.parent}/${{X}}ory/n.md"
    pre, post = _bash_cycle(cmd_b, A, env, "tu-b")
    assert pre[0] == 0 and post[0] == 0, (pre, post)                                  # A is not blocked
    assert CLAIM in (mem_b / "n.md").read_text()                                      # B's file is not restored
    assert not (mem_b / ".bug-ledger-quarantine").exists()
    # control: A's own memory is still covered by the same backstop
    cmd_a = f"X=mem; echo '{CLAIM}' >> {mem_a.parent}/${{X}}ory/n.md"
    pre, post = _bash_cycle(cmd_a, A, env, "tu-a")
    assert pre[0] == 0 and post[0] == 2 and "restored" in post[1], post
    assert (mem_a / "n.md").read_text() == "User prefers pytest.\n"


# ------------------------------------------------------------------------ opt-in scope (BUG_LEDGER_GUARD)
FAKE_COUNTING_CLAUDE = """#!/bin/sh
cat > /dev/null
echo called >> "$FAKE_COUNT_LOG"
echo '{"result": "NO_CLAIM", "total_cost_usd": 0.0001, "usage": {"input_tokens": 700}}'
"""


def _calls(log):
    return len(log.read_text().splitlines()) if log.exists() else 0


@pytest.fixture
def optin(tmp_path):
    """A memory dir, a fake `claude` on PATH that counts invocations, and an env with the guard at its DEFAULT
    (BUG_LEDGER_GUARD unset: the conftest's =all is removed)."""
    mem = tmp_path / "home" / ".claude" / "projects" / "-demo" / "memory"
    mem.mkdir(parents=True)
    binp = tmp_path / "bin"; binp.mkdir()
    exe = binp / "claude"
    exe.write_text(FAKE_COUNTING_CLAUDE); exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "count.log"
    tmpd = tmp_path / "tmp"; tmpd.mkdir()
    env = _env({"BUG_LEDGER_CLASSIFIER": "auto", "BUG_LEDGER_CLASSIFIER_CMD": str(exe), "FAKE_COUNT_LOG": str(log),
                "TMPDIR": str(tmpd), "HOME": str(tmp_path / "home")}, drop=("BUG_LEDGER_GUARD", "CLAUDE_PROJECT_DIR"))
    return mem, env, log, tmpd


def _write(mem, cwd, text):
    return {"tool_name": "Write", "tool_input": {"file_path": str(mem / "n.md"), "content": text}, "cwd": str(cwd)}


def _plain_git(path):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    return path


def test_default_scope_non_adopted_repo_allows_a_status_claim_with_zero_classifier_calls(tmp_path, optin):
    mem, env, log, tmpd = optin
    proj = _plain_git(tmp_path / "plain")
    rc, err, _ = hook(_write(mem, proj, CLAIM), env)
    assert rc == 0 and err == "", (rc, err)
    # a line only the model would judge: still no call, because the project has not adopted the ledger
    rc, err, _ = hook(_write(mem, proj, "The importer wobbles on empty quarters.\n"), env)
    assert rc == 0 and _calls(log) == 0, (rc, err, _calls(log))
    # Bash against memory: allowed silently, no snapshot taken
    cmd = f"echo '{CLAIM}' >> {mem}/n.md"
    ev = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(proj), "tool_use_id": "tu-1"}
    assert hook(ev, env)[0] == 0
    assert hook({**ev, "hook_event_name": "PostToolUse"}, env)[0] == 0
    assert not any(tmpd.glob("bug-ledger-snap-*/*")), list(tmpd.glob("bug-ledger-snap-*/*"))
    # not a git repo at all, or an unusable cwd: also silence
    nogit = tmp_path / "nogit"; nogit.mkdir()
    assert hook(_write(mem, nogit, CLAIM), env)[0] == 0
    assert hook(_write(mem, tmp_path / "does-not-exist", CLAIM), env)[0] == 0
    assert _calls(log) == 0


def test_default_scope_adopted_repo_blocks_as_before_and_does_call_the_model(tmp_path, optin):
    mem, env, log, tmpd = optin
    repo = make_repo(tmp_path / "adopted")
    rc, err, _ = hook(_write(mem, repo.path, CLAIM), env)
    assert rc == 2 and "BLOCKED by bug-ledger memory guard" in err, (rc, err)
    # control for the zero above: the same fake `claude` IS invoked for a line only the model judges
    rc, err, _ = hook(_write(mem, repo.path, "The importer wobbles on empty quarters.\n"), env)
    assert rc == 0 and _calls(log) >= 1, (rc, err, _calls(log))
    # a subdirectory of the adopted repo counts too (git top-level, not the cwd itself)
    sub = repo.path / "tests"
    assert hook(_write(mem, sub, CLAIM), env)[0] == 2


def test_guard_all_restores_the_every_project_behaviour(tmp_path, optin):
    mem, env, log, tmpd = optin
    proj = _plain_git(tmp_path / "plain")
    assert hook(_write(mem, proj, CLAIM), env)[0] == 0
    assert hook(_write(mem, proj, CLAIM), {**env, "BUG_LEDGER_GUARD": "all"})[0] == 2


def test_claude_project_dir_names_an_adopted_project_when_the_cwd_is_elsewhere(tmp_path, optin):
    mem, env, log, tmpd = optin
    repo = make_repo(tmp_path / "adopted")
    elsewhere = tmp_path / "elsewhere"; elsewhere.mkdir()
    assert hook(_write(mem, elsewhere, CLAIM), env)[0] == 0
    assert hook(_write(mem, elsewhere, CLAIM), {**env, "CLAUDE_PROJECT_DIR": str(repo.path)})[0] == 2


def test_an_unrunnable_git_fails_open_toward_silence(tmp_path, optin):
    mem, env, log, tmpd = optin
    repo = make_repo(tmp_path / "adopted")
    empty = tmp_path / "emptybin"; empty.mkdir()
    # control: with git on PATH this project is adopted and the claim is blocked
    assert hook(_write(mem, repo.path, CLAIM), env)[0] == 2
    # PATH without git: the project cannot be resolved, so it is NOT adopted: allow, never block
    rc, err, _ = hook(_write(mem, repo.path, CLAIM), {**env, "PATH": str(empty)})
    assert rc == 0, (rc, err)


def test_session_brief_is_silent_in_a_project_that_has_not_adopted_the_ledger(tmp_path):
    proj = _plain_git(tmp_path / "plain")
    r = sh([sys.executable, "-m", "bug_ledger", "session-brief"], proj)
    assert r.rc == 0 and r.out == "" and r.err == "", r.text
    adopted = make_repo(tmp_path / "adopted")
    assert sh([sys.executable, "-m", "bug_ledger", "session-brief"], adopted.path).rc == 0   # control: it runs there
