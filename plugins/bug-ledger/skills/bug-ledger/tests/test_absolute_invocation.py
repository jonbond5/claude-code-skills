"""Every message that tells a person or an agent to run the ledger CLI prints an invocation that works from ANY
directory: `PYTHONPATH=<absolute skill dir> python3 -m bug_ledger ...` (a bare `python -m bug_ledger` fails with
ModuleNotFoundError outside the skill directory). The test drives the real brief, CLI, check and memory guard from a
throwaway repo that is NOT the skill dir, then pastes the printed command into a fresh subprocess with no PYTHONPATH
of its own."""
import json
import os
import re
import shlex
import subprocess
import sys

from conftest import CLEAN_ENV, HOOK, OTHER, REG, SKILL, make_repo, sh

sys.path.insert(0, str(SKILL))

# every mention of the module run, with whatever precedes it on the line
MENTION = re.compile(r"(\S*\s*)?(?:python3?) -m bug_ledger\b")
GOOD = re.compile(r"PYTHONPATH=(\S+) python3 -m bug_ledger\b")


def _bare_mentions(text):
    """Mentions of `-m bug_ledger` that are NOT the absolute `PYTHONPATH=<dir> python3 -m bug_ledger` form."""
    good_spans = [m.span() for m in GOOD.finditer(text)]
    bad = []
    for m in re.finditer(r"python3? -m bug_ledger\b", text):
        if not any(s <= m.start() < e for s, e in good_spans):
            bad.append(text[max(0, m.start() - 40):m.end() + 40])
    return bad


def _run_printed(text, cwd, which):
    """Take the printed `PYTHONPATH=<dir> python3 -m bug_ledger <args>` for command `which`, run it verbatim in a
    shell from cwd with NO PYTHONPATH in the environment, and return the finished process."""
    m = re.search(r"(PYTHONPATH=\S+ python3 -m bug_ledger " + re.escape(which) + r"(?: --[a-z-]+)?)", text)
    assert m, f"no printed absolute command for {which!r} in:\n{text}"
    env = {k: v for k, v in CLEAN_ENV.items() if k != "PYTHONPATH"}
    return subprocess.run(m.group(1), shell=True, cwd=str(cwd), env=env, capture_output=True, text=True)


def test_printed_commands_run_from_a_foreign_directory(tmp_path):
    repo = make_repo(tmp_path / "target")
    assert repo.path != SKILL and not str(repo.path).startswith(str(SKILL))
    open_id = repo.new(title="open one")
    assert repo.ledger("reproduce", open_id, "--pytest", REG).rc == 0
    wont = repo.new(title="wontfix one")
    assert repo.ledger("close", wont, "--as", "wontfix", "--reason", "meh").rc == 0
    brief = repo.ledger("session-brief")
    assert brief.rc == 0, brief.text
    # the claims line prints a command: paste it into a subprocess from the repo's cwd
    assert "closed without a verified fix" in brief.out
    ran = _run_printed(brief.out, repo.path, "retirements")
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "ModuleNotFoundError" not in ran.stderr and wont in ran.stdout, ran.stdout + ran.stderr
    # ... and the SAME shape in every output path that names the CLI
    outs = [brief.text]
    scaffold = repo.ledger("reproduce", open_id, "--scaffold-from", OTHER)
    outs.append(scaffold.text)
    assert "next:" in scaffold.out, scaffold.text
    outs.append(repo.ledger("restore", open_id).text)
    rep = repo.ledger("retirements")
    outs.append(rep.text)
    chk = repo.ledger("check")
    outs.append(chk.text)
    bare = [b for o in outs for b in _bare_mentions(o)]
    assert bare == [], bare
    # the next: hint is runnable too
    nxt = re.search(r"next: (PYTHONPATH=\S+ python3 -m bug_ledger reproduce \S+ --pytest \S+)", scaffold.out)
    assert nxt, scaffold.out
    env = {k: v for k, v in CLEAN_ENV.items() if k != "PYTHONPATH"}
    r = subprocess.run(nxt.group(1), shell=True, cwd=str(repo.path), env=env, capture_output=True, text=True)
    assert "ModuleNotFoundError" not in r.stderr, r.stderr
    assert r.returncode in (0, 1), r.stdout + r.stderr          # the CLI's own exit code (1 = refused), never an import crash


def test_memory_guard_block_message_prints_the_absolute_command(tmp_path):
    ev = {"tool_name": "Write", "tool_input": {"file_path": "/opt/u/.claude/projects/-home-u-proj/memory/notes.md",
                                                "content": "The null-customer bug is still open.\n"}}
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(ev), capture_output=True, text=True,
                       cwd=str(tmp_path), env={k: v for k, v in CLEAN_ENV.items() if k != "PYTHONPATH"})
    assert r.returncode == 2, r.stderr
    assert "-m bug_ledger" in r.stderr and _bare_mentions(r.stderr) == [], r.stderr
    m = GOOD.search(r.stderr)
    assert m and os.path.realpath(m.group(1)) == str(SKILL.resolve()), r.stderr
    shell_ev = {"tool_name": "Bash", "tool_input": {"command": "echo 'bug x is fixed' >> /opt/u/.claude/projects/-home-u-proj/memory/notes.md"}}
    r2 = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(shell_ev), capture_output=True, text=True,
                        cwd=str(tmp_path), env={k: v for k, v in CLEAN_ENV.items() if k != "PYTHONPATH"})
    assert r2.returncode == 2, r2.stderr
    assert _bare_mentions(r2.stderr) == [], r2.stderr


def test_the_printed_command_resolves_the_skill_dir_with_spaces_quoted():
    from bug_ledger import check_template as ct
    assert ct.ledger_cmd(skill_dir="/opt/my skills/bug-ledger") == \
        "PYTHONPATH='/opt/my skills/bug-ledger' python3 -m bug_ledger"
    assert shlex.split(ct.ledger_cmd(skill_dir="/opt/my skills/bug-ledger"))[0] == "PYTHONPATH=/opt/my skills/bug-ledger"
    assert ct.ledger_cmd() == f"PYTHONPATH={shlex.quote(str(SKILL.resolve()))} python3 -m bug_ledger"
