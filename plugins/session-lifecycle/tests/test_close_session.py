#!/usr/bin/env python3
"""Conformance suite for close-session's close_session.py.

Every guard is driven in both directions: a constructed violation it must
refuse (already closed, no surface, a CLI that disagrees) and legitimate input
it must accept. Runs in a temp HOME with a stub `claude` on PATH; touches
nothing real. Asserts on exit status and on what the script wrote.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "skills", "close-session", "scripts", "close_session.py")
FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("  PASS " + name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAILS.append(name)


def make_env(tmp, name, claude_stub):
    home = os.path.join(tmp, "home")
    job = os.path.join(tmp, "job")
    os.makedirs(home, exist_ok=True)
    os.makedirs(job, exist_ok=True)
    state = os.path.join(job, "state.json")
    with open(state, "w") as f:
        json.dump({"name": name, "nameSource": "auto"}, f)
    bindir = os.path.join(tmp, "bin")
    os.makedirs(bindir, exist_ok=True)
    with open(os.path.join(bindir, "claude"), "w") as f:
        f.write(claude_stub)
    os.chmod(os.path.join(bindir, "claude"), 0o755)
    env = dict(os.environ, HOME=home, CLAUDE_JOB_DIR=job, CLAUDE_CODE_SESSION_ID="sid-1",
               PATH=bindir + os.pathsep + os.environ["PATH"])
    env.pop("CLAUDE_PID", None)
    return env, state, home


def run(env, *args):
    return subprocess.run([sys.executable, "-I", SCRIPT, *args], env=env,
                          capture_output=True, text=True)


FAIL_STUB = "#!/bin/sh\nexit 1\n"          # CLI unavailable: files verified, CLI not consulted
STALE_STUB = '#!/bin/sh\necho \'[{"sessionId":"sid-1","name":"STALE"}]\'\n'  # CLI disagrees


def main():
    # 1. OPEN_ is swapped, not stacked; nameSource pinned; record written.
    with tempfile.TemporaryDirectory() as tmp:
        env, state, home = make_env(tmp, "OPEN_thread", FAIL_STUB)
        r = run(env, "close", "--note", "t")
        check("close exits 0", r.returncode == 0, r.stderr)
        o = json.load(open(state))
        check("OPEN_ swapped for CLOSED_", o["name"] == "CLOSED_thread", o["name"])
        check("nameSource pinned to user", o["nameSource"] == "user")
        check("close record written",
              os.path.exists(os.path.join(home, ".claude", "session-closes", "sid-1.json")))
        # 2. Closing again is refused, and changes nothing.
        r = run(env, "close")
        check("already-closed refused with exit 2", r.returncode == 2, r.stderr)
        check("refused close left the name alone", json.load(open(state))["name"] == "CLOSED_thread")
        # 3. reopen undoes it and removes the record.
        r = run(env, "reopen", "--open-prefix")
        check("reopen exits 0", r.returncode == 0, r.stderr)
        check("reopen restores OPEN_ name", json.load(open(state))["name"] == "OPEN_thread")
        check("reopen deletes close record",
              not os.path.exists(os.path.join(home, ".claude", "session-closes", "sid-1.json")))
        r = run(env, "reopen")
        check("reopen on an open session is exit 2", r.returncode == 2, r.stderr)

    # 4. --literal stacks the prefix instead of swapping.
    with tempfile.TemporaryDirectory() as tmp:
        env, state, _ = make_env(tmp, "OPEN_x", FAIL_STUB)
        r = run(env, "close", "--literal")
        check("--literal exits 0", r.returncode == 0, r.stderr)
        check("--literal prefixes verbatim", json.load(open(state))["name"] == "CLOSED_OPEN_x")

    # 5. A CLI that still reports the old name means NOT closed: exit 3.
    with tempfile.TemporaryDirectory() as tmp:
        env, _, _ = make_env(tmp, "OPEN_y", STALE_STUB)
        r = run(env, "close")
        check("CLI disagreement is exit 3, not success", r.returncode == 3, r.stderr)

    # 6. No surface at all: refused with exit 3, nothing written.
    with tempfile.TemporaryDirectory() as tmp:
        env, _, home = make_env(tmp, "OPEN_z", FAIL_STUB)
        env.pop("CLAUDE_JOB_DIR")
        r = run(env, "close")
        check("no surface is exit 3", r.returncode == 3, r.stderr)
        # A later guard also returns 3, so the exit code alone cannot tell which
        # guard fired. Assert on the no-surfaces guard's own message.
        check("no surface refused by the no-surfaces guard",
              "found neither a job state file" in r.stderr, r.stderr)
        check("no surface wrote no close record",
              not os.path.exists(os.path.join(home, ".claude", "session-closes")))

    # 7. status is read-only.
    with tempfile.TemporaryDirectory() as tmp:
        env, state, _ = make_env(tmp, "OPEN_s", FAIL_STUB)
        before = open(state).read()
        r = run(env, "status")
        check("status exits 0", r.returncode == 0, r.stderr)
        check("status reports the surface name", "OPEN_s" in r.stdout)
        check("status changed nothing", open(state).read() == before)

    print()
    if FAILS:
        print("%d failed" % len(FAILS))
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
