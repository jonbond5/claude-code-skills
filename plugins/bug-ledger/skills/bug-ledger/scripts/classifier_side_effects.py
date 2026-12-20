"""Live check (needs strace and a logged-in `claude`; NOT part of the suite): one classifier call, run through the
skill's own classify_once, must NOT rewrite ~/.claude.json. Compares a run with the quiet env switches against a
control run without them. Usage: python3 scripts/classifier_side_effects.py"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
HOME_JSON = str(Path.home() / ".claude.json")


def rewrites(quiet: bool) -> int:
    log = tempfile.mktemp(prefix="se-strace-")
    code = ("import sys; sys.path.insert(0, %r)\nfrom bug_ledger import classifier\n"
            "if not %r: classifier.QUIET_ENV.clear()\n"
            "print(classifier.classify_once('we use pytest')['verdict'])\n" % (str(SKILL), quiet))
    r = subprocess.run(["strace", "-f", "-qq", "-s", "0", "-e", "trace=rename,renameat,renameat2", "-o", log,
                        sys.executable, "-c", code], capture_output=True, text=True)
    n = sum(1 for ln in open(log) if re.search(r'rename\w*\(.*"%s"' % re.escape(HOME_JSON), ln) and "= 0" in ln)
    os.unlink(log)
    print(f"{'quiet env' if quiet else 'control (no switches)':24} verdict={r.stdout.strip()!r} renames onto ~/.claude.json: {n}")
    return n


if __name__ == "__main__":
    control, quiet = rewrites(False), rewrites(True)
    print("RESULT:", "OK, the quiet env stops the rewrite" if quiet == 0 and control > 0 else
          "NOT CONFIRMED (control must rewrite and the quiet run must not)")
    sys.exit(0 if quiet == 0 and control > 0 else 1)
