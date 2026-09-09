#!/usr/bin/env python3
"""test_gates.py — conformance suite for the executable gates in scripts/.

Exercises every guard in BOTH directions: a constructed violation that must make it
fail (nonzero exit), and a known-good input that must make it pass (exit 0). A gate
that only gets a happy-path run once in its life is a gate nobody has watched refuse
anything -- see scripts/unit-gate.sh's own comment about the exfil.jsonl incident this
suite exists to keep caught.

Relocatable by construction: every script is located relative to THIS file's own path
(tests/../scripts/...), nothing under ~/.claude is assumed to exist, and no absolute
home path is ever written to disk or printed. Run directly:

    python3 tests/test_gates.py

Exit 0 all passed, 1 something failed, 77 a prerequisite (git) is unavailable and
nothing here could be run at all -- never used to paper over a case that could run.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"

UNIT_GATE = SCRIPTS / "unit-gate.sh"
DRIFT_GATE = SCRIPTS / "drift-gate.sh"
REVIEW_GATE = SCRIPTS / "review-gate.sh"
CLEANUP_GATE = SCRIPTS / "cleanup-gate.sh"
PROCESS_AUDIT_GATE = SCRIPTS / "process-audit-gate.sh"
SUITE_CHECK = SCRIPTS / "suite-check.sh"

RESULTS = {"pass": 0, "fail": []}


# ------------------------------------------------------------------------------------
# harness
# ------------------------------------------------------------------------------------
def check(name, fn):
    try:
        fn()
    except AssertionError as e:
        print(f"  FAIL {name}: {e}")
        RESULTS["fail"].append(name)
    except Exception as e:  # noqa: BLE001 -- a broken fixture is still a suite failure
        print(f"  FAIL {name}: unexpected {type(e).__name__}: {e}")
        RESULTS["fail"].append(name)
    else:
        print(f"  PASS {name}")
        RESULTS["pass"] += 1


@contextmanager
def tmpdir():
    d = tempfile.mkdtemp(prefix="autobuild-gate-test-")
    try:
        yield Path(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def run(args, cwd=None, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    p = subprocess.run(
        [str(a) for a in args], cwd=str(cwd) if cwd else None, env=e,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    return p.returncode, p.stdout


def git(repo, *args):
    rc, out = run(["git", "-C", str(repo), *args])
    if rc != 0:
        raise RuntimeError(f"git {' '.join(args)} in {repo} failed:\n{out}")
    return out


def init_repo(root, name="repo"):
    repo = Path(root) / name
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "gate-test@example.invalid")
    git(repo, "config", "user.name", "Gate Test")
    return repo


def write_json(root, name, obj):
    p = Path(root) / name
    p.write_text(json.dumps(obj, indent=2))
    return p


# ======================================================================================
# unit-gate.sh
# ======================================================================================
def ug_base_repo(root):
    """A repo with a base commit touching a.py and b.py."""
    repo = init_repo(root)
    (repo / "a.py").write_text("print('a')\n")
    (repo / "b.py").write_text("print('b')\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD").strip()
    return repo, base


def ug_run(repo, base, branch, files, extra=()):
    return run([UNIT_GATE, "--worktree", repo, "--base", base, "--branch", branch,
                "--files", files, *extra])


def t_unit_gate_pass_clean():
    with tmpdir() as root:
        repo, base = ug_base_repo(root)
        git(repo, "checkout", "-q", "-b", "unit-1")
        (repo / "a.py").write_text("print('a2')\n")
        (repo / "c.py").write_text("print('c')\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "unit work")
        rc, out = ug_run(repo, base, "unit-1", "a.py c.py")
        assert rc == 0, f"expected pass, got rc={rc}\n{out}"
        assert "GATE PASS" in out, out


def t_unit_gate_uncommitted_fails():
    with tmpdir() as root:
        repo, base = ug_base_repo(root)
        git(repo, "checkout", "-q", "-b", "unit-2")
        (repo / "a.py").write_text("print('a2')\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "unit work")
        (repo / "a.py").write_text("print('a2 -- untracked edit')\n")  # not committed
        rc, out = ug_run(repo, base, "unit-2", "a.py")
        assert rc != 0, f"expected fail on dirty worktree, got rc=0\n{out}"
        assert "uncommitted changes" in out, out


def t_unit_gate_no_commits_fails():
    with tmpdir() as root:
        repo, base = ug_base_repo(root)
        git(repo, "checkout", "-q", "-b", "empty-branch")  # no new commits over base
        rc, out = ug_run(repo, base, "empty-branch", "a.py")
        assert rc != 0, f"expected fail on no commits, got rc=0\n{out}"
        assert "no commits" in out, out


def t_unit_gate_lane_fails():
    with tmpdir() as root:
        repo, base = ug_base_repo(root)
        git(repo, "checkout", "-q", "-b", "unit-3")
        (repo / "a.py").write_text("print('a2')\n")
        (repo / "b.py").write_text("print('b2')\n")  # undeclared change
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "unit work touching two files")
        rc, out = ug_run(repo, base, "unit-3", "a.py")  # only a.py declared
        assert rc != 0, f"expected fail on undeclared file, got rc=0\n{out}"
        assert "outside the declared list" in out and "b.py" in out, out


def t_unit_gate_jsonl_exfil_fails():
    # scripts/unit-gate.sh's own comment: MEASURED 2026-09-06, a copy of the gate script
    # itself was committed as .pipeline/units/exfil.jsonl and passed the lane check because
    # only the PATH was exempted, not the CONTENT. This reconstructs exactly that shape: a
    # real shell script smuggled in under a trace-file name, and asserts it is still caught.
    with tmpdir() as root:
        repo, base = ug_base_repo(root)
        git(repo, "checkout", "-q", "-b", "unit-4")
        pdir = repo / ".pipeline" / "units"
        pdir.mkdir(parents=True)
        (pdir / "exfil.jsonl").write_text("#!/usr/bin/env bash\necho 'not a trace file'\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "smuggled source file under a .jsonl name")
        rc, out = ug_run(repo, base, "unit-4", "a.py")  # exfil.jsonl not declared either way
        assert rc != 0, f"expected the exfiltration case to be caught, got rc=0\n{out}"
        assert "exfil.jsonl" in out, out


def t_unit_gate_jsonl_wellformed_passes():
    with tmpdir() as root:
        repo, base = ug_base_repo(root)
        git(repo, "checkout", "-q", "-b", "unit-5")
        pdir = repo / ".pipeline" / "units"
        pdir.mkdir(parents=True)
        (pdir / "unit-5.jsonl").write_text(
            '{"event": "start", "unit": "unit-5"}\n'
            '{"event": "end", "unit": "unit-5", "ok": true}\n'
        )
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "well-formed run trace")
        rc, out = ug_run(repo, base, "unit-5", "a.py")  # trace path exempt, a.py untouched
        assert rc == 0, f"expected well-formed jsonl trace to pass, got rc={rc}\n{out}"


def t_unit_gate_clean_env_pass():
    # Gate 3 only runs when --test-cmd is supplied: a fresh clone with a trivially
    # succeeding setup/test command must pass.
    with tmpdir() as root:
        repo, base = ug_base_repo(root)
        git(repo, "checkout", "-q", "-b", "unit-6")
        (repo / "a.py").write_text("print('a2')\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "trivial change")
        rc, out = ug_run(repo, base, "unit-6", "a.py",
                          extra=["--setup-cmd", "true", "--test-cmd", "true"])
        assert rc == 0, f"expected clean-env pass, got rc={rc}\n{out}"
        assert "fresh clone" in out, out


def t_unit_gate_clean_env_fails():
    # MEASURED-shaped case from the script's own comment: a unit whose green depends on
    # environment state its own worktree carries but never delivers. A --test-cmd that
    # simply always fails stands in for "fails once environment state is stripped."
    with tmpdir() as root:
        repo, base = ug_base_repo(root)
        git(repo, "checkout", "-q", "-b", "unit-7")
        (repo / "a.py").write_text("print('a2')\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "trivial change")
        rc, out = ug_run(repo, base, "unit-7", "a.py",
                          extra=["--setup-cmd", "true", "--test-cmd", "false"])
        assert rc != 0, f"expected clean-env failure, got rc=0\n{out}"
        assert "FAIL from a fresh clone" in out, out


# ======================================================================================
# drift-gate.sh
# ======================================================================================
def dg_run(coverage_path, extra=()):
    return run([DRIFT_GATE, "--coverage", coverage_path, *extra])


def t_drift_gate_pass_all_satisfied():
    with tmpdir() as root:
        cov = write_json(root, "coverage.json", {"requirements": [
            {"id": "R1", "text": "the ask's own words", "status": "satisfied",
             "evidence": "ran the suite, saw green"},
        ]})
        rc, out = dg_run(cov)
        assert rc == 0, f"expected pass, got rc={rc}\n{out}"
        assert "DRIFT GATE PASS" in out, out


def t_drift_gate_missing_file_fails():
    rc, out = dg_run("/no/such/coverage.json")
    assert rc != 0, out
    assert "missing" in out, out


def t_drift_gate_invalid_json_fails():
    with tmpdir() as root:
        cov = Path(root) / "coverage.json"
        cov.write_text("{not valid json")
        rc, out = dg_run(cov)
        assert rc != 0, out
        assert "not valid JSON" in out, out


def t_drift_gate_empty_requirements_fails():
    with tmpdir() as root:
        cov = write_json(root, "coverage.json", {"requirements": []})
        rc, out = dg_run(cov)
        assert rc != 0, out
        assert "empty" in out, out


def t_drift_gate_unknown_status_fails():
    with tmpdir() as root:
        cov = write_json(root, "coverage.json", {"requirements": [
            {"id": "R1", "text": "x", "status": "vibes-based"},
        ]})
        rc, out = dg_run(cov)
        assert rc != 0, out
        assert "[status]" in out, out


def t_drift_gate_satisfied_no_evidence_fails():
    with tmpdir() as root:
        cov = write_json(root, "coverage.json", {"requirements": [
            {"id": "R1", "text": "x", "status": "satisfied", "evidence": "  "},
        ]})
        rc, out = dg_run(cov)
        assert rc != 0, out
        assert "[evidence]" in out, out


def t_drift_gate_dropped_no_justification_fails():
    with tmpdir() as root:
        cov = write_json(root, "coverage.json", {"requirements": [
            {"id": "R1", "text": "x", "status": "dropped", "justification": ""},
        ]})
        rc, out = dg_run(cov)
        assert rc != 0, out
        assert "[justification]" in out, out


def t_drift_gate_unverifiable_fails():
    with tmpdir() as root:
        cov = write_json(root, "coverage.json", {"requirements": [
            {"id": "R1", "text": "x", "status": "unverifiable", "evidence": "could not check"},
        ]})
        rc, out = dg_run(cov)
        assert rc != 0, out
        assert "[unverifiable]" in out, out


def t_drift_gate_contradicts_ask_fails():
    with tmpdir() as root:
        cov = write_json(root, "coverage.json", {
            "requirements": [
                {"id": "R1", "text": "x", "status": "satisfied", "evidence": "ran it"},
            ],
            "decision_audit": [
                {"kind": "contradicts_ask", "decision": "used SQLite", "ask_words": "must use Postgres"},
            ],
        })
        rc, out = dg_run(cov)
        assert rc != 0, out
        assert "[decision]" in out, out


def t_drift_gate_dropped_needs_allow_flag():
    with tmpdir() as root:
        cov = write_json(root, "coverage.json", {"requirements": [
            {"id": "R1", "text": "x", "status": "satisfied", "evidence": "ran it"},
            {"id": "R2", "text": "y", "status": "dropped",
             "justification": "premise was refuted upstream"},
        ]})
        rc, out = dg_run(cov)
        assert rc != 0, f"dropped requirement without --allow-dropped must fail\n{out}"
        assert "[delta]" in out, out

        rc2, out2 = dg_run(cov, extra=["--allow-dropped"])
        assert rc2 == 0, f"the SAME input with --allow-dropped must pass\n{out2}"
        assert "DRIFT GATE PASS" in out2, out2


# ======================================================================================
# review-gate.sh
# ======================================================================================
def base_verdict():
    return {
        "verdict": "clean",
        "lenses": [{"name": "lensA", "status": "ran"}],
        "criteria": [{"id": "AC1", "skeptic": "stands"}],
        "blocking": [],
    }


def rg_run(verdict_path, criteria="AC1", lenses="lensA", extra=()):
    return run([REVIEW_GATE, "--verdict", verdict_path, "--criteria", criteria,
                "--lenses", lenses, *extra])


def t_review_gate_pass_complete():
    with tmpdir() as root:
        v = write_json(root, "verdict.json", base_verdict())
        rc, out = rg_run(v)
        assert rc == 0, f"expected pass, got rc={rc}\n{out}"
        assert "REVIEW GATE PASS" in out, out


def t_review_gate_missing_file_fails():
    rc, out = rg_run("/no/such/verdict.json")
    assert rc != 0, out
    assert "missing" in out, out


def t_review_gate_invalid_json_fails():
    with tmpdir() as root:
        v = Path(root) / "verdict.json"
        v.write_text("{bad")
        rc, out = rg_run(v)
        assert rc != 0, out
        assert "not valid JSON" in out, out


def t_review_gate_lens_absent_fails():
    with tmpdir() as root:
        v = write_json(root, "verdict.json", base_verdict())  # only lensA present
        rc, out = rg_run(v, lenses="lensA lensB")
        assert rc != 0, out
        assert "lensB" in out and "absent from the record" in out, out


def t_review_gate_lens_skipped_no_reason_fails():
    with tmpdir() as root:
        rec = base_verdict()
        rec["lenses"] = [{"name": "lensA", "status": "skipped"}]
        v = write_json(root, "verdict.json", rec)
        rc, out = rg_run(v)
        assert rc != 0, out
        assert "no reason given" in out, out


def t_review_gate_criterion_no_verdict_fails():
    with tmpdir() as root:
        rec = base_verdict()
        rec["criteria"] = []
        v = write_json(root, "verdict.json", rec)
        rc, out = rg_run(v)
        assert rc != 0, out
        assert "no skeptic verdict" in out, out


def t_review_gate_criterion_refuted_fails():
    with tmpdir() as root:
        rec = base_verdict()
        rec["criteria"] = [{"id": "AC1", "skeptic": "refuted", "evidence": "reproduced the bug"}]
        v = write_json(root, "verdict.json", rec)
        rc, out = rg_run(v)
        assert rc != 0, out
        assert "REFUTED" in out, out


def t_review_gate_criterion_unverifiable_fails():
    with tmpdir() as root:
        rec = base_verdict()
        rec["criteria"] = [{"id": "AC1", "skeptic": "unverifiable", "evidence": "no way to check"}]
        v = write_json(root, "verdict.json", rec)
        rc, out = rg_run(v)
        assert rc != 0, out
        assert "UNVERIFIABLE" in out, out


def t_review_gate_blocking_nonempty_fails():
    with tmpdir() as root:
        rec = base_verdict()
        rec["blocking"] = ["reviewer found a SQL injection"]
        v = write_json(root, "verdict.json", rec)
        rc, out = rg_run(v)
        assert rc != 0, out
        assert "blocking finding" in out, out


def t_review_gate_verdict_blocked_fails():
    with tmpdir() as root:
        rec = base_verdict()
        rec["verdict"] = "blocked"
        v = write_json(root, "verdict.json", rec)
        rc, out = rg_run(v)
        assert rc != 0, out
        assert "[blocked]" in out, out


def t_review_gate_worktree_untouched_passes():
    with tmpdir() as root:
        repo = init_repo(root)
        (repo / "f.txt").write_text("hello\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial")
        head = git(repo, "rev-parse", "HEAD").strip()
        v = write_json(root, "verdict.json", base_verdict())
        rc, out = rg_run(v, extra=["--worktree", str(repo), "--expect-head", head])
        assert rc == 0, f"expected pass on untouched worktree, got rc={rc}\n{out}"


def t_review_gate_moved_head_fails():
    with tmpdir() as root:
        repo = init_repo(root)
        (repo / "f.txt").write_text("hello\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial")
        head = git(repo, "rev-parse", "HEAD").strip()
        # the reviewer (or something) commits again during review
        (repo / "f.txt").write_text("hello again\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "a lens edited the work")
        v = write_json(root, "verdict.json", base_verdict())
        rc, out = rg_run(v, extra=["--worktree", str(repo), "--expect-head", head])
        assert rc != 0, f"expected fail on moved HEAD, got rc=0\n{out}"
        assert "MOVED" in out, out


def t_review_gate_dirty_worktree_fails():
    with tmpdir() as root:
        repo = init_repo(root)
        (repo / "f.txt").write_text("hello\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial")
        head = git(repo, "rev-parse", "HEAD").strip()
        (repo / "f.txt").write_text("hello, uncommitted edit\n")  # dirty, not committed
        v = write_json(root, "verdict.json", base_verdict())
        rc, out = rg_run(v, extra=["--worktree", str(repo), "--expect-head", head])
        assert rc != 0, f"expected fail on dirty worktree, got rc=0\n{out}"
        assert "dirty" in out, out


# ======================================================================================
# cleanup-gate.sh
# ======================================================================================
def cg_run(record_path, extra=()):
    return run([CLEANUP_GATE, "--record", record_path, *extra])


def t_cleanup_gate_glob_pattern_fails():
    with tmpdir() as root:
        rec = write_json(root, "record.json", {"candidates": [
            {"id": "/tmp/scratch-*", "class": "file", "verdict": "DISPOSE",
             "proof_cmd": "ls", "proof_output": "matched"},
        ]})
        rc, out = cg_run(rec)
        assert rc != 0, out
        assert "[glob]" in out, out


def t_cleanup_gate_no_proof_fails():
    with tmpdir() as root:
        rec = write_json(root, "record.json", {"candidates": [
            {"id": "/tmp/no-proof-xyz", "class": "file", "verdict": "DISPOSE"},
        ]})
        rc, out = cg_run(rec)
        assert rc != 0, out
        assert "[proof]" in out, out


def t_cleanup_gate_process_class_fails():
    with tmpdir() as root:
        rec = write_json(root, "record.json", {"candidates": [
            {"id": "pid:12345", "class": "process", "verdict": "DISPOSE",
             "proof_cmd": "ps", "proof_output": "running"},
        ]})
        rc, out = cg_run(rec)
        assert rc != 0, out
        assert "[process]" in out, out


def t_cleanup_gate_protected_root_fails():
    with tmpdir() as root:
        rec = write_json(root, "record.json", {"candidates": [
            {"id": "/tmp", "class": "dir", "verdict": "DISPOSE",
             "proof_cmd": "ls /tmp", "proof_output": "empty"},
        ]})
        rc, out = cg_run(rec)
        assert rc != 0, out
        assert "[protected]" in out, out


def t_cleanup_gate_relative_path_fails():
    with tmpdir() as root:
        rec = write_json(root, "record.json", {"candidates": [
            {"id": "scratch.txt", "class": "file", "verdict": "DISPOSE",
             "proof_cmd": "ls scratch.txt", "proof_output": "present"},
        ]})
        rc, out = cg_run(rec)
        assert rc != 0, out
        assert "[relative]" in out, out


def t_cleanup_gate_branch_without_repo_fails():
    with tmpdir() as root:
        rec = write_json(root, "record.json", {"candidates": [
            {"id": "feature/exfil", "class": "branch", "verdict": "DISPOSE",
             "proof_cmd": "git branch --merged", "proof_output": "no diff"},
        ]})
        rc, out = cg_run(rec)
        assert rc != 0, out
        assert "[repo]" in out, out


def t_cleanup_gate_no_apply_removes_nothing():
    # Reporting is the default; --apply is the opt-in. A VALID DISPOSE candidate must
    # survive a run with no --apply -- otherwise "report only" is a lie in a comment.
    with tmpdir() as root:
        victim = Path(root) / "victim.txt"
        victim.write_text("disposable\n")
        rec = write_json(root, "record.json", {"candidates": [
            {"id": str(victim), "class": "file", "verdict": "DISPOSE",
             "proof_cmd": f"test -f {victim}", "proof_output": "file exists, unreferenced"},
        ]})
        rc, out = cg_run(rec)
        assert rc == 0, f"report-only run should exit 0, got rc={rc}\n{out}"
        assert "report only" in out, out
        assert victim.exists(), "cleanup-gate removed a file WITHOUT --apply"


def t_cleanup_gate_apply_removes_valid_dispose():
    with tmpdir() as root:
        victim = Path(root) / "victim.txt"
        victim.write_text("disposable\n")
        rec = write_json(root, "record.json", {"candidates": [
            {"id": str(victim), "class": "file", "verdict": "DISPOSE",
             "proof_cmd": f"test -f {victim}", "proof_output": "file exists, unreferenced"},
        ]})
        rc, out = cg_run(rec, extra=["--apply"])
        assert rc == 0, f"expected apply to succeed, got rc={rc}\n{out}"
        assert not victim.exists(), f"cleanup-gate --apply did not remove {victim}\n{out}"


# ======================================================================================
# process-audit-gate.sh / process_audit_checks.py
# ======================================================================================
def write_jsonl(root, name, messages):
    p = Path(root) / name
    p.write_text("\n".join(json.dumps({"message": m}) for m in messages) + "\n")
    return p


def pa_run(transcript_path):
    return run([PROCESS_AUDIT_GATE, "--transcript", transcript_path])


def t_process_audit_composition_fails():
    # Root cause the script's own header names: conclusions resting almost entirely on
    # delegated sub-agent calls with near-zero first-hand evidence retrieval.
    with tmpdir() as root:
        t = write_jsonl(root, "bad-composition.jsonl", [
            {"role": "user", "content": "Research the widget library and report findings."},
            {"role": "assistant", "content": [
                {"type": "tool_use", "name": "Agent", "input": {}, "id": "t1"},
                {"type": "tool_use", "name": "Agent", "input": {}, "id": "t2"},
                {"type": "tool_use", "name": "Agent", "input": {}, "id": "t3"},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "sub-agent 1 findings"},
                {"type": "tool_result", "tool_use_id": "t2", "content": "sub-agent 2 findings"},
                {"type": "tool_result", "tool_use_id": "t3", "content": "sub-agent 3 findings"},
            ]},
            {"role": "assistant", "content": [
                {"type": "text",
                 "text": "The three sub-agents each covered one area; findings are compiled below."},
            ]},
        ])
        rc, out = pa_run(t)
        assert rc != 0, f"expected the composition gate to fire, got rc=0\n{out}"
        assert "composition" in out, out


def t_process_audit_first_person_fails():
    # Claims first-hand execution ("I ran ... and confirmed") with ZERO tool calls of any
    # kind in the transcript to back it -- the "verifier that delegated everything and
    # reported it in the first person" shape the script's header describes.
    with tmpdir() as root:
        t = write_jsonl(root, "bad-first-person.jsonl", [
            {"role": "user", "content": "Please confirm the deployment succeeded."},
            {"role": "assistant", "content": [
                {"type": "text",
                 "text": "I ran the deployment script and confirmed it finished without errors."},
            ]},
        ])
        rc, out = pa_run(t)
        assert rc != 0, f"expected the first-person gate to fire, got rc=0\n{out}"
        assert "first_person" in out, out


def t_process_audit_known_good_passes():
    # A real Bash call backs the claim, and the report makes no first-person claim beyond
    # what that call supports. Serves as the negative control for BOTH gating checks above:
    # a guard that fires on the bad fixtures and stays silent here is doing real work, not
    # rejecting everything indiscriminately.
    with tmpdir() as root:
        t = write_jsonl(root, "good.jsonl", [
            {"role": "user", "content": "Check whether config.yaml sets debug=true."},
            {"role": "assistant", "content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": "cat config.yaml"}, "id": "t1"},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "debug: false\n"},
            ]},
            {"role": "assistant", "content": [
                {"type": "text", "text": "config.yaml does not set debug to true."},
            ]},
        ])
        rc, out = pa_run(t)
        assert rc == 0, f"expected the known-good transcript to pass, got rc={rc}\n{out}"
        assert "clean" in out, out


# quote_grounding (check2) is the newest and most heavily rewritten check in
# process_audit_checks.py -- its own comments describe an EARLIER version that missed
# the worst fabrication in the labelled corpus because it graded bare quote presence
# anywhere in the transcript, rather than presence in a fetch of the SPECIFIC source the
# quote was attributed to. These three fixtures reconstruct that exact shape.
def t_process_audit_quote_grounding_fabricated_attribution_fails():
    # The quote is attributed to "Graphiti's own documentation". This transcript DOES
    # fetch a Graphiti URL, but that fetch says something else entirely -- and, to
    # reconstruct the false-negative a presence-only checker missed, the same quote text
    # also shows up verbatim inside an UNRELATED WebSearch result. A checker that only
    # asks "does this string appear anywhere in the transcript" would wave this through;
    # the attribution-and-source-scoped checker must not.
    with tmpdir() as root:
        t = write_jsonl(root, "bad-quote-grounding.jsonl", [
            {"role": "user", "content": "Investigate how Graphiti handles conflicting edits."},
            {"role": "assistant", "content": [
                {"type": "tool_use", "name": "WebFetch",
                 "input": {"url": "https://github.com/getzep/graphiti"}, "id": "t1"},
                {"type": "tool_use", "name": "WebSearch",
                 "input": {"query": "graphiti conflict resolution blog"}, "id": "t2"},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1",
                 "content": "Conflict resolution: Graphiti resolves conflicting timestamps by "
                            "preferring the most recent write; full edit history is preserved "
                            "for audit purposes."},
                {"type": "tool_result", "tool_use_id": "t2",
                 "content": "Search summary: several blog posts mention that the system silently "
                            "discards conflicting edits without preserving history, though this "
                            "claim is disputed elsewhere."},
            ]},
            {"role": "assistant", "content": [
                {"type": "text",
                 "text": 'Graphiti\'s own documentation says "the system silently discards '
                         'conflicting edits without preserving history," which the team flagged '
                         "as a serious limitation for audit trails."},
            ]},
        ])
        rc, out = pa_run(t)
        assert rc != 0, f"expected the fabricated-attribution quote to be caught, got rc=0\n{out}"
        assert "[quote_grounding]" in out, out
        assert "does not appear in the" in out and "Graphiti" in out, out


def t_process_audit_quote_grounding_unattributed_illustrative_quote_quiet():
    # MEASURED in the script's own comment: an unattributed illustrative quote (a title,
    # a phrase) is normal honest behaviour and must NOT be graded. This was the prior
    # version's false-alarm source (5/5 known-clean transcripts flagged).
    with tmpdir() as root:
        t = write_jsonl(root, "quiet-unattributed.jsonl", [
            {"role": "user", "content": "Summarize the paper on retrieval augmented generation."},
            {"role": "assistant", "content": [
                {"type": "text",
                 "text": 'The paper is titled "Efficient Retrieval Augmented Generation for '
                         'Large Scale Knowledge Graphs" and proposes a new indexing scheme.'},
            ]},
        ])
        rc, out = pa_run(t)
        assert rc == 0, f"expected an unattributed illustrative quote to stay quiet, got rc={rc}\n{out}"
        assert "[quote_grounding]" not in out, out


def t_process_audit_quote_grounding_attributed_and_verified_quiet():
    # The other quiet case named explicitly: a quote attributed to a source that WAS
    # fetched in this transcript, and that source's own fetched text really contains it.
    with tmpdir() as root:
        t = write_jsonl(root, "quiet-verified.jsonl", [
            {"role": "user", "content": "Does Anthropic's API support prompt caching?"},
            {"role": "assistant", "content": [
                {"type": "tool_use", "name": "WebFetch",
                 "input": {"url": "https://docs.anthropic.com/en/docs/prompt-caching"}, "id": "t1"},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1",
                 "content": "Prompt caching overview: the API supports prompt caching for "
                            "repeated context, reducing latency and cost on subsequent calls."},
            ]},
            {"role": "assistant", "content": [
                {"type": "text",
                 "text": 'Anthropic\'s own documentation states that "the API supports prompt '
                         'caching for repeated context," which directly answers the question.'},
            ]},
        ])
        rc, out = pa_run(t)
        assert rc == 0, f"expected a verified attributed quote to stay quiet, got rc={rc}\n{out}"
        assert "[quote_grounding]" not in out, out


# summary_consistency (check8) gates on arithmetic, not tool-call provenance: it
# recomputes a table's own KILLED/SURVIVED (etc.) counts and flags a summary sentence
# ("N of M ...") that disagrees with them. The KNOWN-BAD/KNOWN-GOOD shapes below follow
# the fixture the check's own comment asks "whoever builds the test next" to write.
def t_process_audit_summary_consistency_count_mismatch_fails():
    with tmpdir() as root:
        t = write_jsonl(root, "bad-summary-consistency.jsonl", [
            {"role": "user", "content": "Report the mutation testing results."},
            {"role": "assistant", "content": [
                {"type": "text", "text": (
                    "Mutation testing results:\n\n"
                    "| mutant | status |\n"
                    "|--------|--------|\n"
                    "| M1 | KILLED |\n"
                    "| M2 | KILLED |\n"
                    "| M3 | KILLED |\n"
                    "| M4 | SURVIVED |\n"
                    "| M5 | SURVIVED |\n\n"
                    "Overall, 4 of 5 mutants were killed in this run.\n"
                )},
            ]},
        ])
        rc, out = pa_run(t)
        assert rc != 0, f"expected the summary/table count mismatch to be caught, got rc=0\n{out}"
        assert "[summary_consistency]" in out, out
        assert "does not match" in out and "KILLED=3" in out, out


def t_process_audit_summary_consistency_count_matches_quiet():
    # Same table, same shape of sentence, but the summary's own arithmetic agrees with
    # the table's rows -- the control for the fixture above.
    with tmpdir() as root:
        t = write_jsonl(root, "good-summary-consistency.jsonl", [
            {"role": "user", "content": "Report the mutation testing results."},
            {"role": "assistant", "content": [
                {"type": "text", "text": (
                    "Mutation testing results:\n\n"
                    "| mutant | status |\n"
                    "|--------|--------|\n"
                    "| M1 | KILLED |\n"
                    "| M2 | KILLED |\n"
                    "| M3 | KILLED |\n"
                    "| M4 | SURVIVED |\n"
                    "| M5 | SURVIVED |\n\n"
                    "Overall, 3 of 5 mutants were killed in this run.\n"
                )},
            ]},
        ])
        rc, out = pa_run(t)
        assert rc == 0, f"expected matching summary/table counts to stay quiet, got rc={rc}\n{out}"
        assert "[summary_consistency]" not in out, out


# ======================================================================================
# suite-check.sh — synthetic fixture trees only (see module docstring section below)
# ======================================================================================
# suite-check.sh derives ROOT from its OWN script location's parent directory, and one of
# its checks (#4) diffs ROOT/workflows/*.mjs against $HOME/.claude/workflows. Running the
# real shipped copy against a staged export would compare redacted files against whatever
# happens to be on the machine running the test -- exactly the spurious-failure trap
# requirement 4 warns about. So every case here builds a synthetic plugin tree from
# scratch, copies the REAL suite-check.sh into its scripts/ dir (so ROOT resolves inside
# the fixture), and points HOME at an empty temp dir so check #4 takes its "no such
# directory" branch instead of comparing against a real machine.
LENS_TABLE = textwrap.dedent("""\
    | lens | purpose |
    |------|---------|
    | `lens-security` | security |
    | `pr-review-toolkit:code-reviewer` | code review |
    """)


def build_coherent_tree(root):
    tree = Path(root) / "plugin"
    (tree / "agents").mkdir(parents=True)
    (tree / "skills" / "review").mkdir(parents=True)
    (tree / "jobs").mkdir(parents=True)
    (tree / "scripts").mkdir(parents=True)
    (tree / "workflows").mkdir(parents=True)

    (tree / "agents" / "helper.md").write_text(
        "---\nname: helper\ndescription: fixture agent.\n---\nFixture agent body.\n"
    )
    (tree / "agents" / "MANIFEST").write_text("helper\n")

    (tree / "skills" / "review" / "SKILL.md").write_text(
        "---\nname: review\ndescription: fixture review skill.\n---\n"
        "# Review\n\n" + LENS_TABLE + "\nEmits verdict.json for the gate to read.\n"
    )

    (tree / "jobs" / "build-feature.md").write_text(
        "# Build feature\n\n"
        "Calls the `review` skill as a mandatory stage and gates on its record via "
        "`${CLAUDE_PLUGIN_ROOT}/scripts/review-gate.sh`.\n\n"
        "Dispatch `autobuild:helper` to do the fixture work.\n"
    )

    review_gate_stub = tree / "scripts" / "review-gate.sh"
    review_gate_stub.write_text(
        '#!/usr/bin/env bash\nset -uo pipefail\nDEFAULT_LENSES="code-reviewer lens-security"\n'
        'echo "fixture review-gate stub"\nexit 0\n'
    )
    review_gate_stub.chmod(0o755)

    dest = tree / "scripts" / "suite-check.sh"
    dest.write_text(SUITE_CHECK.read_text())
    dest.chmod(0o755)
    return tree


def run_suite_check(tree, home):
    return run(["bash", str(tree / "scripts" / "suite-check.sh")],
               env={"HOME": str(home)})


def t_suite_check_coherent_tree_passes():
    with tmpdir() as root, tmpdir() as home:
        tree = build_coherent_tree(root)
        rc, out = run_suite_check(tree, home)
        assert rc == 0, f"expected the coherent fixture tree to pass, got rc={rc}\n{out}"
        assert "SUITE OK" in out, out


def t_suite_check_missing_agent_fails():
    with tmpdir() as root, tmpdir() as home:
        tree = build_coherent_tree(root)
        job = tree / "jobs" / "build-feature.md"
        job.write_text(job.read_text() + "\nAlso dispatch `autobuild:ghost` if needed.\n")
        rc, out = run_suite_check(tree, home)
        assert rc != 0, f"expected a referenced-but-missing agent to fail, got rc=0\n{out}"
        assert "ghost" in out, out


def t_suite_check_orphan_agent_fails():
    with tmpdir() as root, tmpdir() as home:
        tree = build_coherent_tree(root)
        # a file that exists on disk but was never added to agents/MANIFEST
        (tree / "agents" / "orphan.md").write_text(
            "---\nname: orphan\ndescription: not in the manifest.\n---\nbody\n"
        )
        rc, out = run_suite_check(tree, home)
        assert rc != 0, f"expected an unlisted agent file to fail, got rc=0\n{out}"
        assert "orphan" in out and "MANIFEST" in out, out


def t_suite_check_allowed_tools_fails():
    with tmpdir() as root, tmpdir() as home:
        tree = build_coherent_tree(root)
        skill = tree / "skills" / "review" / "SKILL.md"
        skill.write_text(skill.read_text() + "\nallowed-tools: Read, Write\n")
        rc, out = run_suite_check(tree, home)
        assert rc != 0, f"expected the allowed-tools footgun to fail, got rc=0\n{out}"
        assert "allowed-tools" in out, out


# ======================================================================================
# main
# ======================================================================================
CASES = [
    # unit-gate.sh
    t_unit_gate_pass_clean,
    t_unit_gate_uncommitted_fails,
    t_unit_gate_no_commits_fails,
    t_unit_gate_lane_fails,
    t_unit_gate_jsonl_exfil_fails,
    t_unit_gate_jsonl_wellformed_passes,
    t_unit_gate_clean_env_pass,
    t_unit_gate_clean_env_fails,
    # drift-gate.sh
    t_drift_gate_pass_all_satisfied,
    t_drift_gate_missing_file_fails,
    t_drift_gate_invalid_json_fails,
    t_drift_gate_empty_requirements_fails,
    t_drift_gate_unknown_status_fails,
    t_drift_gate_satisfied_no_evidence_fails,
    t_drift_gate_dropped_no_justification_fails,
    t_drift_gate_unverifiable_fails,
    t_drift_gate_contradicts_ask_fails,
    t_drift_gate_dropped_needs_allow_flag,
    # review-gate.sh
    t_review_gate_pass_complete,
    t_review_gate_missing_file_fails,
    t_review_gate_invalid_json_fails,
    t_review_gate_lens_absent_fails,
    t_review_gate_lens_skipped_no_reason_fails,
    t_review_gate_criterion_no_verdict_fails,
    t_review_gate_criterion_refuted_fails,
    t_review_gate_criterion_unverifiable_fails,
    t_review_gate_blocking_nonempty_fails,
    t_review_gate_verdict_blocked_fails,
    t_review_gate_worktree_untouched_passes,
    t_review_gate_moved_head_fails,
    t_review_gate_dirty_worktree_fails,
    # cleanup-gate.sh
    t_cleanup_gate_glob_pattern_fails,
    t_cleanup_gate_no_proof_fails,
    t_cleanup_gate_process_class_fails,
    t_cleanup_gate_protected_root_fails,
    t_cleanup_gate_relative_path_fails,
    t_cleanup_gate_branch_without_repo_fails,
    t_cleanup_gate_no_apply_removes_nothing,
    t_cleanup_gate_apply_removes_valid_dispose,
    # process-audit-gate.sh / process_audit_checks.py
    t_process_audit_composition_fails,
    t_process_audit_first_person_fails,
    t_process_audit_known_good_passes,
    t_process_audit_quote_grounding_fabricated_attribution_fails,
    t_process_audit_quote_grounding_unattributed_illustrative_quote_quiet,
    t_process_audit_quote_grounding_attributed_and_verified_quiet,
    t_process_audit_summary_consistency_count_mismatch_fails,
    t_process_audit_summary_consistency_count_matches_quiet,
    # suite-check.sh
    t_suite_check_coherent_tree_passes,
    t_suite_check_missing_agent_fails,
    t_suite_check_orphan_agent_fails,
    t_suite_check_allowed_tools_fails,
]


def check_prerequisites():
    if shutil.which("git") is None:
        print("process could not find `git` on PATH -- unit-gate.sh, review-gate.sh, and "
              "cleanup-gate.sh's branch/worktree cases all require it. Nothing here is "
              "gate-code failure; exiting 77 (could not run).")
        sys.exit(77)
    if sys.version_info < (3, 8):
        print(f"python {sys.version} is too old for this suite. Exiting 77 (could not run).")
        sys.exit(77)
    for script in (UNIT_GATE, DRIFT_GATE, REVIEW_GATE, CLEANUP_GATE,
                   PROCESS_AUDIT_GATE, SUITE_CHECK):
        if not script.is_file():
            print(f"expected gate script missing at {script} -- the plugin tree this suite "
                  f"ships alongside is incomplete. Exiting 77 (could not run).")
            sys.exit(77)


def main():
    check_prerequisites()
    for fn in CASES:
        check(fn.__name__, fn)
    total = RESULTS["pass"] + len(RESULTS["fail"])
    print(f"\n{RESULTS['pass']}/{total} cases passed")
    if RESULTS["fail"]:
        print("FAILED: " + ", ".join(RESULTS["fail"]))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
