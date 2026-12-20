"""Throwaway target repos in temp dirs; every test drives the REAL CLI / check / hook as subprocesses."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SUITE_TMP = []


def _private_tmpdir():
    """The suite runs under its OWN private TMPDIR, created under the OUTER TMPDIR (never a fixed /tmp path, never inside
    a git checkout) and REMOVED at session end, so no other suite or session shares its snapshot root, `git` never
    discovers an enclosing repository from a temp dir, and nothing accumulates. BUG_LEDGER_TEST_KEEP_TMPDIR=1 keeps the
    caller's TMPDIR as is; BUG_LEDGER_KEEP_TMP_ON_FAIL=1 keeps the private folder when the run fails (to look at it)."""
    import tempfile
    if os.environ.get("BUG_LEDGER_TEST_KEEP_TMPDIR") == "1":
        return
    outer = os.environ.get("TMPDIR")
    d = tempfile.mkdtemp(prefix="bug-ledger-suite-", dir=outer if outer and os.path.isdir(outer) else None)
    _SUITE_TMP.append((d, outer))
    os.environ["TMPDIR"] = d
    tempfile.tempdir = None


def pytest_sessionfinish(session, exitstatus):
    import shutil
    for d, outer in _SUITE_TMP:
        if exitstatus != 0 and os.environ.get("BUG_LEDGER_KEEP_TMP_ON_FAIL") == "1":
            print(f"\nbug-ledger suite temp folder kept: {d}")
            continue
        shutil.rmtree(d, ignore_errors=True)
    _SUITE_TMP.clear()


_private_tmpdir()
SKILL = Path(__file__).resolve().parent.parent
HOOK = SKILL / "hooks" / "memory_guard.py"
# Reproducers inside the throwaway repos are real pytest runs; keep the outer env from leaking in.
CLEAN_ENV = {k: v for k, v in os.environ.items() if k != "BUG_LEDGER_CHECK_ACTIVE"}
CLEAN_ENV["PYTHONPATH"] = str(SKILL)
# The model classifier is OFF unless a test turns it on with a fake `claude` (never a real model call).
os.environ["BUG_LEDGER_CLASSIFIER"] = "off"
# The memory guard acts only in a project that has adopted the ledger (a `.ledger/` at its git top level). Most guard
# tests use bare temp folders, so the suite runs it in its every-project mode; tests/test_release_blockers.py removes
# this variable to exercise the DEFAULT (opt-in) scope.
os.environ["BUG_LEDGER_GUARD"] = "all"
CLEAN_ENV["BUG_LEDGER_GUARD"] = "all"
CLEAN_ENV["BUG_LEDGER_CLASSIFIER"] = "off"
# same-size source edits within one second would otherwise hit a stale .pyc (rig artifact, not product)
CLEAN_ENV["PYTHONDONTWRITEBYTECODE"] = "1"
# Most reproducers in these throwaway repos are bare test files: the skipif-guard REQUIREMENT is switched off here and
# switched back on (BUG_LEDGER_REQUIRE_GUARD=1) in the tests that exercise it (tests/test_review9.py).
CLEAN_ENV["BUG_LEDGER_REQUIRE_GUARD"] = "0"


class Run:
    def __init__(self, proc):
        self.rc, self.out, self.err = proc.returncode, proc.stdout, proc.stderr
        self.text = proc.stdout + proc.stderr


def sh(cmd, cwd, env=None, stdin=None):
    return Run(subprocess.run(cmd, cwd=str(cwd), env=env or CLEAN_ENV, input=stdin,
                              capture_output=True, text=True))


def git(repo, *args):
    r = sh(["git", *args], repo)
    assert r.rc == 0, f"git {args} failed: {r.text}"
    return r.out.strip()


class Repo:
    def __init__(self, path: Path):
        self.path = path

    def env(self, extra=None, drop=()):
        e = {k: v for k, v in CLEAN_ENV.items() if k not in drop}
        e.update(extra or {})
        return e

    def ledger(self, *args, env=None):
        return sh([sys.executable, "-m", "bug_ledger", *args], self.path, env=env)

    def check_test(self, env=None):
        """The shipped consistency test, run the way the target repo's suite would run it."""
        return sh([sys.executable, "-m", "pytest", "tests/test_bug_ledger.py", "-q", "-p", "no:cacheprovider"],
                  self.path, env=env)

    def write(self, rel, text):
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def commit(self, msg="c"):
        git(self.path, "add", "-A")
        git(self.path, "commit", "-qm", msg)
        return git(self.path, "rev-parse", "HEAD")

    def new(self, title="bug", mechanism="m", klass="defect"):
        r = self.ledger("new", "--title", title, "--mechanism", mechanism, "--class", klass)
        assert r.rc == 0, r.text
        return r.out.strip()

    def entry(self, eid):
        return json.loads((self.path / ".ledger" / "bugs" / f"{eid}.json").read_text())

    def save_entry(self, entry):
        (self.path / ".ledger" / "bugs" / f"{entry['id']}.json").write_text(json.dumps(entry, indent=2) + "\n")


BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
# Reproducers live in DEDICATED files (one test function each): the shipped rule.
TESTS = "from calc import add\n\ndef test_add_regression():\n    assert add(2, 3) == 5\n"
TESTS_OTHER = "from calc import add\n\ndef test_other_bug():\n    assert add(0, 0) == 1\n"
TESTS_PASSING = "from calc import add\n\ndef test_always_passes():\n    assert add(0, 0) == 0\n"


def make_repo(path: Path) -> Repo:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "t@example.test")
    git(path, "config", "user.name", "t")
    r = Repo(path)
    r.write("calc.py", BUGGY)
    r.write("tests/__init__.py", "")
    r.write("tests/test_calc.py", TESTS)
    r.write("tests/test_other.py", TESTS_OTHER)
    r.write("tests/test_always.py", TESTS_PASSING)
    inst = sh([sys.executable, "-m", "bug_ledger", "install", str(path)], path)
    assert inst.rc == 0, inst.text
    r.commit("initial")
    return r


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "target")


REG = "tests/test_calc.py::test_add_regression"
OTHER = "tests/test_other.py::test_other_bug"
PASSING = "tests/test_always.py::test_always_passes"
