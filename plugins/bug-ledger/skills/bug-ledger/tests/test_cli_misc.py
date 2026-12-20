"""Remaining CLI behaviour: close paths, status, install, migrate-notes, hook snippet."""
import json
import sys

from conftest import REG, SKILL, make_repo, sh


def test_close_paths_and_refusals(repo):
    a, b = repo.new(), repo.new()
    assert repo.ledger("close", a, "--as", "unconfirmed", "--reason", "cannot reproduce").rc == 0
    assert repo.entry(a)["state"] == "closed-unconfirmed"
    assert repo.ledger("close", b, "--as", "duplicate", "--reason", "same").rc == 1          # needs --of
    assert repo.ledger("close", b, "--as", "duplicate", "--of", a, "--reason", "same").rc == 0
    assert repo.entry(b)["duplicate_of"] == a
    assert repo.ledger("close", a, "--as", "wontfix", "--reason", "x").rc == 1               # terminal
    assert repo.check_test().rc == 0


def test_cannot_close_a_candidate_as_fixed_and_fix_needs_a_reproducer(repo):
    eid = repo.new()
    assert repo.ledger("fix", eid).rc == 1
    assert repo.ledger("patch", eid).rc == 1


def test_patched_stays_open_until_reproducer_passes(repo):
    eid = repo.new(); repo.ledger("reproduce", eid, "--pytest", REG)
    assert repo.ledger("patch", eid).rc == 0
    assert repo.entry(eid)["state"] == "patched"
    assert "patched            open" in repo.ledger("status").out
    assert repo.check_test().rc == 0


def test_status_one_line_per_entry_and_check_cli_exit(repo):
    ids = [repo.new(title=f"t{i}") for i in range(3)]
    repo.ledger("reproduce", ids[0], "--pytest", REG)
    out = repo.ledger("status").out
    assert [l.split()[0] for l in out.splitlines() if l.startswith("B-")] == sorted(ids)
    assert repo.ledger("check").rc == 0
    repo.write("calc.py", "def add(a, b):\n    return a + b\n")
    assert repo.ledger("check").rc == 1


def test_install_writes_identical_check_file_readme_and_prints_hook_snippet(tmp_path):
    target = tmp_path / "t"; target.mkdir()
    r = sh([sys.executable, "-m", "bug_ledger", "install", str(target)], tmp_path)
    assert r.rc == 0
    shipped = (SKILL / "bug_ledger" / "check_template.py").read_text()
    assert (target / "tests/test_bug_ledger.py").read_text() == shipped
    assert (target / ".ledger/README.md").is_file() and (target / ".ledger/bugs").is_dir()
    snippet = json.loads(r.out)
    assert "session-brief" in snippet["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert "memory_guard.py" in snippet["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert not (target / ".claude").exists() and not (target / "settings.json").exists()   # no settings edits
    (target / "tests/test_bug_ledger.py").write_text("# local edit\n")
    assert sh([sys.executable, "-m", "bug_ledger", "install", str(target)], tmp_path).rc == 1   # refuses overwrite
    assert sh([sys.executable, "-m", "bug_ledger", "install", str(target), "--force"], tmp_path).rc == 0


def test_installed_check_is_self_contained(tmp_path):
    # run the installed copy with NO access to the bug_ledger package
    target = make_repo(tmp_path / "iso")
    eid = target.new(); target.ledger("reproduce", eid, "--pytest", REG)
    env = {k: v for k, v in __import__("os").environ.items() if k != "PYTHONPATH"}
    assert sh([sys.executable, "-c", "import bug_ledger"], target.path, env=env).rc != 0   # package invisible
    r = sh([sys.executable, "-m", "pytest", "tests/test_bug_ledger.py", "-q", "-p", "no:cacheprovider"],
           target.path, env=env)
    assert r.rc == 0, r.text


def test_migrate_notes_drafts_candidates_only_and_is_idempotent(repo, tmp_path):
    notes = tmp_path / "notes"; notes.mkdir()
    (notes / "a.md").write_text("# Notes\nThe null-customer bug is still open.\nUser prefers pytest.\n"
                                "Rule: never mark a bug fixed without a test.\n")
    r = repo.ledger("migrate-notes", str(notes))
    assert r.rc == 0
    ids = [l.split()[0] for l in r.out.splitlines()]
    assert len(ids) == 1
    e = repo.entry(ids[0])
    assert e["state"] == "candidate" and e["reproducer"] is None and e["origin"]["line"] == 2
    assert repo.ledger("migrate-notes", str(notes)).out == ""            # no duplicates on rerun
    assert repo.check_test().rc == 0
