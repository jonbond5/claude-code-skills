#!/usr/bin/env python3
"""Conformance runner for the bug-ledger plugin.

release.sh runs every `tests/test_*.py` of a plugin with plain python3 and gates on the exit status. The
skill's own suite is a pytest suite (under skills/bug-ledger/tests), and a pytest file executed by python3
does nothing and exits 0 -- a gate that passes without running anything. So this file runs that suite
through pytest and exits with pytest's status.

Excluded on purpose: tests/test_classifier_live.py. It calls a real model through the `claude` CLI, needs a
login and costs money; a release gate must be hermetic. The classifier is exercised everywhere else against
a fake `claude`. When pytest is not installed this exits 1 (FAIL), never 77: release.sh treats 77 as a SKIP
and carries on, and a plugin that ships code must never be released with its suite skipped.
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.join(HERE, "..", "skills", "bug-ledger")


def main():
    try:
        import pytest  # noqa: F401
    except ImportError:
        print("  FAIL bug-ledger suite: pytest is not installed, so the suite cannot run. This plugin ships code, so a\n"
              "  release must not skip its suite (exit 77 would be reported as a SKIP): install pytest and rerun")
        return 1
    env = {k: v for k, v in os.environ.items() if k != "BUG_LEDGER_CHECK_ACTIVE"}
    env["BUG_LEDGER_CLASSIFIER"] = "off"
    # The suite runs against the STAGED tree, which is then leak-scanned and published: no bytecode may land in it.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x",
           "--ignore", os.path.join(SKILL, "tests", "test_classifier_live.py"),
           os.path.join(SKILL, "tests")]
    r = subprocess.run(cmd, cwd=SKILL, env=env, capture_output=True, text=True)
    for dirpath, dirnames, _ in os.walk(SKILL):
        for d in [d for d in dirnames if d in ("__pycache__", ".pytest_cache")]:
            shutil.rmtree(os.path.join(dirpath, d), ignore_errors=True)
    sys.stdout.write(r.stdout[-3000:])
    sys.stderr.write(r.stderr[-1500:])
    last = [ln for ln in r.stdout.splitlines() if " passed" in ln or " failed" in ln]
    if r.returncode == 0:
        print("  PASS bug-ledger suite: " + (last[-1].strip() if last else "ok"))
    else:
        print("  FAIL bug-ledger suite (pytest exit %d)" % r.returncode)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
