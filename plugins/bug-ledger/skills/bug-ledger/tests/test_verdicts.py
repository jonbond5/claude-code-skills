"""Verdict semantics: a verdict is exactly ONE test whose CALL phase passed or failed.
Everything else (setup error, skip, xfail, teardown error, 0 or >1 selected, collection error) is
'cannot judge': reproduce/fix refuse, and the check fails loudly, never as stale-open or regression."""
import os
import time

import pytest

from conftest import BUGGY, FIXED, OTHER, REG, git, sh
import sys

CONFTEST_DB = '''import os
import pytest

@pytest.fixture
def db():
    mode = os.environ.get("DB_MODE", "ok")
    if mode == "unreachable":
        raise RuntimeError("socket.gaierror: db unreachable")
    if mode == "skip":
        pytest.skip("no database in this environment")
    return "db"
'''


def with_db_test(repo):
    repo.write("tests/conftest.py", CONFTEST_DB)
    repo.write("tests/test_db_logic.py",
               "def test_logic_passes_but_needs_db(db):\n    assert 1 + 1 == 2\n")
    repo.write("tests/test_db.py",
               "from calc import add\n\n"
               "def test_add_needs_db(db):\n    assert add(2, 3) == 5\n")
    repo.commit("db tests")


def test_b1_setup_error_is_not_a_failing_reproducer(repo):
    with_db_test(repo)
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_db_logic.py::test_logic_passes_but_needs_db",
                    env=repo.env({"DB_MODE": "unreachable"}))
    assert r.rc == 1 and "no verdict" in r.err and "setup" in r.err
    e = repo.entry(eid)
    assert e["state"] == "candidate" and e["reproducer"] is None


def test_b2_skip_is_not_a_pass_and_cannot_close_a_bug(repo):
    with_db_test(repo)
    node = "tests/test_db.py::test_add_needs_db"
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", node).rc == 0           # DB present: really fails
    repo.commit("entry")
    nodb = repo.env({"DB_MODE": "skip"})
    red = repo.check_test(env=nodb)                                          # DB absent: test SKIPS
    assert red.rc != 0 and "cannot judge" in red.text and "stale open" not in red.text
    fx = repo.ledger("fix", eid, env=nodb)
    assert fx.rc == 1 and "does not PASS" in fx.err                          # the unfixed bug is NOT closed
    assert repo.entry(eid)["state"] == "reproduced"
    assert repo.check_test(env=nodb).rc != 0                                 # still not green
    assert repo.check_test().rc == 0                                         # DB back: open and quiet


def test_unreachable_database_is_never_a_regression_either(repo):
    with_db_test(repo)
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", "tests/test_db.py::test_add_needs_db").rc == 0
    repo.write("calc.py", FIXED); repo.commit("fix")
    assert repo.ledger("fix", eid).rc == 0
    red = repo.check_test(env=repo.env({"DB_MODE": "unreachable"}))
    assert red.rc != 0 and "cannot judge" in red.text and "regression" not in red.text


@pytest.mark.parametrize("body,why", [
    ("import pytest\n\n@pytest.mark.xfail\ndef test_x():\n    assert False\n", "xfail"),
    ("import pytest\n\n@pytest.mark.xfail\ndef test_x():\n    assert True\n", "xfail"),
    ("import pytest\n\ndef test_x():\n    pytest.skip('in-body skip')\n    assert False\n", "skipped"),
    ("import pytest\n\n@pytest.mark.skip(reason='r')\ndef test_x():\n    assert False\n", "skipped"),
    ("import pytest\n\n@pytest.fixture\ndef f():\n    yield\n    raise RuntimeError('td')\n\n"
     "def test_x(f):\n    assert False\n", "teardown"),
    ("import pytest\n\n@pytest.mark.parametrize('n', [1, 2])\ndef test_x(n):\n    assert False\n", "2 tests selected"),
])
def test_other_non_verdicts_are_refused(repo, body, why):
    repo.write("tests/test_nv.py", body)
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_nv.py::test_x")
    assert r.rc == 1 and "no verdict" in r.err and why in r.err, r.text
    assert repo.entry(eid)["state"] == "candidate"


def test_unmatched_param_id_selects_nothing_and_is_refused(repo):
    repo.write("tests/test_p.py", "import pytest\n\n@pytest.mark.parametrize('n', [1])\ndef test_x(n):\n    assert False\n")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_p.py::test_x[nope]")
    assert r.rc == 1 and "no verdict" in r.err


def test_failure_signature_a_different_exception_is_cannot_judge_not_open(repo):
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", REG).rc == 0
    assert repo.entry(eid)["reproducer"]["failure_signature"] == "AssertionError"
    repo.write("calc.py", "def add(a, b):\n    raise TypeError('environment changed')\n")
    red = repo.check_test()
    assert red.rc != 0 and "TypeError" in red.text and "not 'still open'" in red.text
    assert "CANNOT-JUDGE" in repo.ledger("status").out
    assert "- " + eid not in repo.ledger("session-brief").out


def test_command_reproducer_needs_fails_with_and_is_pinned_to_it(repo):
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--command", "python3 -c 'import sys; sys.exit(1)'")
    assert r.rc != 0                                                          # --fails-with is required
    cmd = "python3 -c 'import sys; print(\"db unreachable\"); sys.exit(1)'"
    r = repo.ledger("reproduce", eid, "--command", cmd, "--fails-with", "wrong value")
    assert r.rc == 1 and "does not match fails_with" in r.err                  # unrelated non-zero exit
    assert repo.entry(eid)["state"] == "candidate"
    ok = "python3 -c 'import sys; print(\"wrong value 3\"); sys.exit(1)'"
    assert repo.ledger("reproduce", eid, "--command", ok, "--fails-with", "wrong value").rc == 0
    e = repo.entry(eid)
    assert e["reproducer"]["fails_with"] == "wrong value"
    # the command (edited by hand to something that fails differently) is red, not 'open'
    e["reproducer"]["target"] = cmd
    from bug_ledger import check_template as ct
    e["reproducer"]["fingerprint"] = ct.fingerprint_command(cmd)
    e["seal"] = ct.compute_seal(e)
    repo.save_entry(e)
    red = repo.check_test()
    assert red.rc != 0 and "cannot judge" in red.text


# ---- addopts / markers ---------------------------------------------------------------------
def test_marker_deselected_reproducer_runs_and_the_projects_addopts_are_kept(repo):
    repo.write("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "-m \\"not slow\\""\n'
                                 'markers = ["slow: slow"]\n')
    repo.write("tests/test_slow.py", "import pytest\n\n@pytest.mark.slow\ndef test_slow_bug():\n    assert False\n")
    repo.commit("slow")
    node = "tests/test_slow.py::test_slow_bug"
    own = sh([sys.executable, "-m", "pytest", node, "-q", "-p", "no:cacheprovider"], repo.path)
    assert own.rc == 5                                                       # the project's own run deselects it
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", node)
    assert r.rc == 0, r.text                                                  # ...yet the ledger runs it
    assert repo.check_test().rc == 0


def test_project_addopts_are_not_dropped(repo):
    repo.write("conftest.py", "def pytest_addoption(parser):\n    parser.addoption('--dbname', default='missing')\n")
    repo.write("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "--dbname=ok"\n')
    repo.write("tests/test_opt.py", "def test_uses_addopts(request):\n    assert request.config.getoption('dbname') == 'ok'\n")
    repo.commit("opt")
    node = "tests/test_opt.py::test_uses_addopts"
    assert sh([sys.executable, "-m", "pytest", node, "-q", "-p", "no:cacheprovider"], repo.path).rc == 0   # correct code
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", node)
    assert r.rc == 1 and "PASSES now" in r.err                                # must NOT be recorded as a bug


def test_asyncio_mode_project_passing_test_is_refused(repo):
    pytest.importorskip("pytest_asyncio")
    repo.write("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "--asyncio-mode=auto"\n')
    repo.write("svc.py", "async def total(xs):\n    return sum(xs)\n")
    repo.write("tests/test_svc.py", "from svc import total\n\nasync def test_total():\n    assert await total([1, 2, 3]) == 6\n")
    repo.commit("svc")
    eid = repo.new()
    r = repo.ledger("reproduce", eid, "--pytest", "tests/test_svc.py::test_total")
    assert r.rc == 1 and "PASSES now" in r.err


# ---- stale .pyc, serial runs ---------------------------------------------------------------
def test_stale_pyc_cannot_give_a_false_green(repo):
    eid = repo.new()
    assert repo.ledger("reproduce", eid, "--pytest", REG).rc == 0
    repo.commit("entry")
    plain = repo.env(drop=("PYTHONDONTWRITEBYTECODE",))
    assert sh([sys.executable, "-m", "pytest", REG, "-q", "-p", "no:cacheprovider"], repo.path, env=plain).rc == 1  # writes pyc
    src = repo.path / "calc.py"
    st = src.stat()
    src.write_text(FIXED)                                  # same size, ...
    os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))     # ...same mtime: the pyc looks valid
    stale = sh([sys.executable, "-m", "pytest", REG, "-q", "-p", "no:cacheprovider"], repo.path, env=plain)
    assert stale.rc == 1                                   # CONTROL: plain python really reads the stale .pyc
    red = repo.check_test(env=plain)
    assert red.rc != 0 and "stale open" in red.text        # the ledger sees the real source


def test_reproducers_run_in_parallel_by_default_and_one_at_a_time_when_asked(repo, tmp_path):
    lock = tmp_path / "lock"
    script = tmp_path / "probe.py"
    script.write_text(
        "import os, sys, time\n"
        f"try:\n    os.mkdir({str(lock)!r})\nexcept FileExistsError:\n    print('OVERLAP'); sys.exit(3)\n"
        f"time.sleep(1.0); os.rmdir({str(lock)!r}); print('BOOM_FAILURE_7'); sys.exit(1)\n")
    cmd = f"python3 {script}"
    for _ in range(2):
        eid = repo.new()
        assert repo.ledger("reproduce", eid, "--command", cmd, "--fails-with", "(?m)^BOOM_FAILURE_7$").rc == 0
    assert repo.check_test(env=repo.env({"BUG_LEDGER_WORKERS": "1"})).rc == 0       # knob: one at a time, no overlap
    red = repo.check_test()
    assert red.rc != 0 and "cannot judge" in red.text      # the default is parallel, and parallel really overlaps
