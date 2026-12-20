"""Second-review fixes: N1 (Edit-built status list), N2 (shadowed reproducer), fails-with, env exceptions,
all-commit history, Bash/NotebookEdit guard, classifier votes/degraded warnings, migrate-notes, brief headline."""
import json
import os
import stat

import pytest

from conftest import REG, FIXED, git
from test_hook_v2 import FAKE, edit, mem, run_hook, write_event  # noqa: F401  (mem is a fixture)


@pytest.fixture
def fake(tmp_path):
    exe = tmp_path / "fakeclaude"
    exe.write_text(FAKE); exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "fake.log"
    return {"BUG_LEDGER_CLASSIFIER": "on", "BUG_LEDGER_CLASSIFIER_CMD": str(exe), "FAKE_LOG": str(log)}, log


# ---- N1 -----------------------------------------------------------------------------------------
SKEL = "# Notes\n\n## Open issues\n- (none yet)\n"


@pytest.mark.parametrize("heading,item", [
    ("## Open issues", "- retry_backoff_ms for imported accounts"),
    ("## Fixed this week", "- user_features is_admin default"),
    ("## Still failing on develop", "- test_air"),
])
def test_n1_bare_item_added_by_edit_under_a_status_heading_is_blocked_without_a_model(mem, heading, item):
    f = mem / "n.md"; f.write_text(f"# Notes\n\n{heading}\n- (none yet)\n")
    rc, err, _ = run_hook(edit(f, "- (none yet)", f"- (none yet)\n{item}"))
    assert rc == 2 and "structure" in err and item.lstrip("- ") in err


def test_n1_same_item_under_a_neutral_heading_is_allowed(mem):
    f = mem / "n.md"; f.write_text("# Notes\n\n## Design notes\n- (none yet)\n")
    assert run_hook(edit(f, "- (none yet)", "- (none yet)\n- retry_backoff_ms for imported accounts"))[0] == 0
    f.write_text("# Notes\n\n## Open questions\n- a\n")
    assert run_hook(edit(f, "- a", "- a\n- which loader to use"))[0] == 0


def test_n1_multiedit_and_lead_in_variants(mem):
    f = mem / "n.md"; f.write_text("# Notes\nThese are still open (2026-11-01):\n- legacy-region carts\n")
    assert run_hook(edit(f, "- legacy-region carts", "- legacy-region carts\n- international orders"))[0] == 2
    ev = {"tool_name": "MultiEdit", "tool_input": {"file_path": str(f), "edits": [
        {"old_string": "# Notes", "new_string": "# Notes!"},
        {"old_string": "- legacy-region carts", "new_string": "- legacy-region carts\n- timeouts"}]}}
    assert run_hook(ev)[0] == 2


def test_n1_classifier_is_shown_the_heading_context_of_an_edit(mem, fake):
    env, log = fake
    f = mem / "n.md"; f.write_text("# Notes\n\n## Backlog wobble\n- x\n")
    run_hook(edit(f, "- x", "- x\n- loader drops apostrophes"), env)
    call = json.loads(log.read_text().splitlines()[0])
    assert "<context>" in call["stdin"] and "## Backlog wobble" in call["stdin"]
    assert "<added>\n- loader drops apostrophes\n</added>" in call["stdin"]


# ---- N2 / fails-with / env exceptions ---------------------------------------------------------------
def test_n2_shadowed_reproducer_is_red_and_fix_is_refused(repo):
    eid = repo.new(); assert repo.ledger("reproduce", eid, "--pytest", REG).rc == 0
    repo.write("tests/test_calc.py", (repo.path / "tests/test_calc.py").read_text()
               + "\n\ndef test_add_regression():\n    assert True\n")           # rebinding the recorded name
    repo.write("calc.py", FIXED)
    assert repo.ledger("fix", eid).rc == 1
    red = repo.check_test()
    assert red.rc != 0 and "changed" in red.text


def test_n2_closed_fixed_hidden_by_module_level_rebinding_is_red(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    repo.write("calc.py", FIXED); assert repo.ledger("fix", eid).rc == 0
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")
    repo.write("tests/test_calc.py", (repo.path / "tests/test_calc.py").read_text()
               + "\ntest_add_regression = test_always_passes\n")
    assert repo.check_test().rc != 0


def test_fails_with_matching_the_empty_string_is_refused_at_reproduce(repo):
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--command", "python -c 'raise SystemExit(3)'", "--fails-with", ".*")
    assert r.rc == 1 and "empty string" in r.err


ENV_TEST = ("import socket\n\ndef test_db():\n    raise ConnectionRefusedError(111, 'refused')\n")


def test_environment_exception_is_not_a_reproduction_unless_expected(repo):
    repo.write("tests/test_env.py", ENV_TEST); repo.commit("env test")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_env.py::test_db")
    assert r.rc == 1 and "environment" in (r.err + r.out).lower()
    assert "--environmental-ok" not in r.err + r.out                           # the refusal does not suggest the flag
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_env.py::test_db", "--expect-exception",
                    "ConnectionRefusedError")
    assert r.rc == 1                                                           # naming the class alone is not enough
    assert repo.ledger("reproduce", eid, "--pytest", "tests/test_env.py::test_db", "--expect-exception",
                       "ConnectionRefusedError", "--environmental-ok").rc == 0


def test_n2_conftest_swapping_the_collected_test_is_caught_by_the_location_probe(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    repo.write("calc.py", FIXED); assert repo.ledger("fix", eid).rc == 0
    repo.write("calc.py", "def add(a, b):\n    return a - b\n")                  # regression returns ...
    repo.write("tests/conftest.py",                                                # ... hidden by a collection hook
               "def pytest_collection_modifyitems(items):\n"
               "    def ok():\n        pass\n"
               "    for it in items:\n        if it.name == 'test_add_regression':\n            it.obj = ok\n")
    red = repo.check_test()
    assert red.rc != 0 and "changed" in red.text and "conftest" in red.text    # red AND the conftest warning


# ---- history / state ---------------------------------------------------------------------------------
def test_history_rewrite_in_an_older_commit_is_red(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG); repo.commit("a")
    repo.write("calc.py", FIXED); repo.ledger("fix", eid); repo.commit("b")
    e = repo.entry(eid); e["history"][0]["at"] = "1999-01-01T00:00:00Z"; repo.save_entry(e); repo.commit("rewrite")
    assert repo.check_test().rc != 0


# ---- Bash / Notebook ---------------------------------------------------------------------------------
def bash(cmd, cwd=None):
    ev = {"tool_name": "Bash", "tool_input": {"command": cmd}}
    if cwd: ev["cwd"] = str(cwd)
    return ev


@pytest.mark.parametrize("cmd", [
    'echo x > "$HOME/.claude/projects/-x/"memory"/a.md"',
    "echo x > ~/.claude//projects/-x/memory/a.md",
    "echo x > ~/.claude/./projects/-x/memory/a.md",
    "echo x > ~/.claude/projects/-x/mem*ry/a.md",
    "python3 -I -c 'open(\"/opt/u/.claude/projects/-x/memory/a.md\",\"w\")'",
    "tar -x -C /opt/u/.claude/projects/-x/memory -f a.tar",
    "wget -O /opt/u/.claude/projects/-x/memory/a.md http://e/x",
    "cd ~/.claude && echo x > projects/-x/memory/a.md",
])
def test_bash_write_forms_into_memory_are_refused(cmd):
    assert run_hook(bash(cmd))[0] == 2


def test_bash_relative_to_cwd_and_symlink_forms_are_refused(mem, tmp_path):
    assert run_hook(bash("echo x > a.md", cwd=mem))[0] == 2
    assert run_hook(bash("echo x > memory/a.md", cwd=mem.parent))[0] == 2
    link = tmp_path / "lnk"; link.symlink_to(mem)
    assert run_hook(bash(f"echo x > {link}/a.md"))[0] == 2


def test_bash_read_only_controls_are_allowed(mem):
    assert run_hook(bash(f"cat {mem}/a.md"))[0] == 0
    assert run_hook(bash(f"grep -r foo {mem} >/dev/null"))[0] == 0
    assert run_hook(bash("echo hi > /tmp/not_memory.txt"))[0] == 0


def test_notebook_edit_and_symlinked_write_are_judged(mem, tmp_path):
    ev = {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": str(mem / "n.ipynb"),
                                                       "new_source": "The feed crash is still open."}}
    assert run_hook(ev)[0] == 2
    link = tmp_path / "lnk"; link.symlink_to(mem)
    assert run_hook(write_event(link, "The feed crash is still open."))[0] == 2
    assert run_hook(write_event(link, "User prefers pytest."))[0] == 0


# ---- classifier decision rule / degraded warnings ---------------------------------------------------
def test_one_claim_vote_of_three_blocks(mem, fake):                    # kills majority-instead-of-any
    env, log = fake
    rc, err, _ = run_hook(write_event(mem, "Quiet note about the pricing model."), {**env, "FAKE_MODE": "one_claim"})
    assert rc == 2 and "model classifier" in err


def test_degraded_votes_warn_and_missing_cli_warns(mem, fake):
    env, _ = fake
    rc, err, out = run_hook(write_event(mem, "User prefers short replies."), {**env, "FAKE_MODE": "two_error_one_none"})
    assert rc == 0 and "WARNING" in err and "degraded" in err
    rc, err, _ = run_hook(write_event(mem, "User prefers short replies."),
                          {"BUG_LEDGER_CLASSIFIER": "auto", "BUG_LEDGER_CLASSIFIER_CMD": "no-such-claude-cli"})
    assert rc == 0 and "WARNING" in err and "not on the hook's PATH" in err


@pytest.mark.parametrize("mode,expect", [("prefixed", 2), ("both", 0), ("isError", 0)])
def test_answer_token_acceptance(mem, fake, mode, expect):
    env, _ = fake
    rc, err, _ = run_hook(write_event(mem, "User prefers short replies."), {**env, "FAKE_MODE": mode})
    assert rc == expect
    if expect == 0:
        assert "WARNING" in err


def test_malformed_env_warns(mem, fake):
    env, _ = fake
    rc, err, _ = run_hook(write_event(mem, "User prefers pytest."), {**env, "BUG_LEDGER_CLASSIFIER_VOTES": "three"})
    assert rc == 0 and "BUG_LEDGER_CLASSIFIER_VOTES" in err


# ---- migrate-notes / brief ------------------------------------------------------------------------------
def test_migrate_notes_uses_the_classifier_with_context(repo, tmp_path, fake):
    env, log = fake
    notes = tmp_path / "notes"; notes.mkdir()
    (notes / "a.md").write_text("# Notes\n\n## Backlog wobble\n- the wobble in pricing model fades\n")
    (notes / "b.md").write_text("# Prefs\n\n- user prefers short replies in all sessions\n")
    r = repo.ledger("migrate-notes", str(notes), "--dry-run", env=repo.env(env))
    assert r.rc == 0, r.text
    assert "wobble in pricing" in r.out and "short replies" not in r.out
    assert "## Backlog wobble" in log.read_text()
    r = repo.ledger("migrate-notes", str(notes), "--dry-run", "--no-model", env=repo.env(env))
    assert "wobble in pricing" not in r.out


def test_brief_headline_counts_open_and_cannot_be_judged(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    out = repo.ledger("session-brief").out
    assert "1 open: 1 re-checked this session, 0 last known (cached, NOT re-run this session); 0 cannot be judged" in out
    repo.write("tests/test_calc.py", "def test_other():\n    pass\n")
    b = repo.ledger("session-brief").out
    assert "0 open: 0 re-checked this session" in b and "; 1 cannot be judged" in b
