"""The conformance runner shipped with the plugin must FAIL (exit 1), never skip (exit 77), when pytest is missing:
the release script treats 77 as a SKIP and carries on, and a plugin that ships code must never be released with its
suite skipped. The runner is only present where the plugin is packaged, so this skips in a bare skill checkout."""
import os
import subprocess
import sys

import pytest

from conftest import SKILL

NAME = "test_bug_ledger_suite.py"
CANDIDATES = [SKILL.parent.parent / "tests" / NAME,                                    # the published plugin layout
              SKILL.parent.parent / "publish" / "assets" / "plugins" / "bug-ledger" / "tests" / NAME]   # the source tree
RUNNER = next((p for p in CANDIDATES if p.is_file()), None)


@pytest.mark.skipif(RUNNER is None, reason="the plugin conformance runner is not packaged here")
def test_runner_exits_1_not_77_when_pytest_cannot_be_imported(tmp_path):
    blocker = tmp_path / "sitecustomize.py"
    blocker.write_text("import sys\nsys.modules['pytest'] = None   # `import pytest` now raises ImportError\n")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "BUG_LEDGER_CHECK_ACTIVE")}
    env["PYTHONPATH"] = str(tmp_path)
    r = subprocess.run([sys.executable, str(RUNNER)], env=env, capture_output=True, text=True, cwd=str(tmp_path))
    assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
    assert "FAIL" in r.stdout and "pytest is not installed" in r.stdout, r.stdout
    # control: the same runner is NOT short-circuited by the blocker for any other reason (the import is what trips it)
    probe = subprocess.run([sys.executable, "-c", "import pytest"], env=env, capture_output=True, text=True)
    assert probe.returncode != 0 and "ModuleNotFoundError" in probe.stderr, probe.stderr
