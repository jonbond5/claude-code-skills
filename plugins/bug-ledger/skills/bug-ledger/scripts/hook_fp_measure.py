#!/usr/bin/env python3
"""Measure the memory-guard hook through the REAL hook process (stdin JSON -> exit code).

False positives: lines in tests/data/nonstatus_memory_lines.txt that are blocked (exit 2).
Recall: lines in tests/data/status_claims.txt that are blocked.
Exit 0 always; this reports, tests/test_hook.py gates.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("BUG_LEDGER_CLASSIFIER", "off")   # regex-only unless the caller opts in
SKILL = Path(__file__).resolve().parent.parent
HOOK = SKILL / "hooks" / "memory_guard.py"
MEM = "/opt/user/.claude/projects/-demo/memory/note.md"


def blocked(text: str) -> bool:
    ev = {"tool_name": "Write", "tool_input": {"file_path": MEM, "content": text}}
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(ev), capture_output=True, text=True)
    return r.returncode == 2


def lines(name):
    return [l for l in (SKILL / "tests" / "data" / name).read_text().splitlines() if l.strip()]


if __name__ == "__main__":
    neg, pos = lines("nonstatus_memory_lines.txt"), lines("status_claims.txt")
    fp = [l for l in neg if blocked(l)]
    miss = [l for l in pos if not blocked(l)]
    print(f"false positives: {len(fp)}/{len(neg)}")
    for l in fp:
        print("  FP  ", l)
    print(f"status claims blocked: {len(pos) - len(miss)}/{len(pos)}")
    for l in miss:
        print("  MISS", l)
