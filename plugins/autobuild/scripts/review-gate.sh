#!/usr/bin/env bash
# review-gate.sh — did the review actually happen, and did it leave the work alone?
#
# This is the link between `build` and `review`. `build` calls review as a mandatory stage, and
# a mandatory stage that cannot be checked is a stage that gets skipped under pressure -- which
# is exactly what happened to the lane check earlier in this suite's life.
#
#   review-gate.sh --verdict PATH --worktree DIR --expect-head SHA \
#                  [--criteria "AC1 AC2"] [--lenses "a b c"]
#
# Exit 0 only if: the verdict artifact exists and parses, every named lens reported, every named
# criterion carries a skeptic verdict, nothing is blocking, and the reviewed tree is byte-unchanged.
set -uo pipefail

VERDICT= WORKTREE= EXPECT_HEAD= CRITERIA= LENSES=
DEFAULT_LENSES="code-reviewer silent-failure-hunter pr-test-analyzer type-design-analyzer comment-analyzer lens-security"
while [ $# -gt 0 ]; do
    case "$1" in
        --verdict)     VERDICT="$2";     shift 2 ;;
        --worktree)    WORKTREE="$2";    shift 2 ;;
        --expect-head) EXPECT_HEAD="$2"; shift 2 ;;
        --criteria)    CRITERIA="$2";    shift 2 ;;
        --lenses)      LENSES="$2";      shift 2 ;;
        *) echo "review-gate: unknown argument $1" >&2; exit 2 ;;
    esac
done
[ -n "$VERDICT" ] || { echo "review-gate: --verdict is required" >&2; exit 2; }
LENSES="${LENSES:-$DEFAULT_LENSES}"

rc=0
fail() { echo "REVIEW GATE FAIL [$1] $2"; rc=1; }

# ---- 1. The artifact exists. Absent evidence is a finding, never a pass. -----------------
if [ ! -f "$VERDICT" ]; then
    echo "REVIEW GATE FAIL [missing] no verdict at $VERDICT -- the review did not run, or ran and"
    echo "       recorded nothing. Either way this unit is UNREVIEWED, which is not the same as clean."
    exit 1
fi

# ---- 2..4. Contents: lenses reported, criteria attacked, nothing blocking. ---------------
python3 - "$VERDICT" "$LENSES" "$CRITERIA" <<'PY'
import json, sys
path, lenses, criteria = sys.argv[1], sys.argv[2].split(), sys.argv[3].split()
try:
    v = json.load(open(path))
except Exception as e:
    print(f"REVIEW GATE FAIL [parse] {path} is not valid JSON: {e}"); raise SystemExit(1)

rc = 0
verdict = v.get("verdict")
if verdict not in ("clean", "findings", "blocked"):
    print(f"REVIEW GATE FAIL [verdict] {verdict!r} is not clean|findings|blocked"); rc = 1

# Every lens must have reported SOMETHING. A lens that is simply absent from the record is the
# dangerous case: it reads as clean and was never run.
reported = {l.get("name"): l for l in v.get("lenses", []) if isinstance(l, dict)}
for name in lenses:
    l = reported.get(name)
    if l is None:
        print(f"REVIEW GATE FAIL [lens] {name} is absent from the record -- a lens that did not "
              f"report is UNREVIEWED, and unreviewed reads as clean if nobody checks")
        rc = 1
    elif l.get("status") not in ("ran", "skipped", "failed"):
        print(f"REVIEW GATE FAIL [lens] {name} has status {l.get('status')!r}"); rc = 1
    elif l.get("status") in ("skipped", "failed") and not str(l.get("reason", "")).strip():
        print(f"REVIEW GATE FAIL [lens] {name} was {l['status']} with no reason given -- "
              f"a silently skipped lens is indistinguishable from a clean one")
        rc = 1
    elif l.get("status") in ("skipped", "failed"):
        print(f"  UNREVIEWED: {name} ({l['status']}: {l['reason']})")

# Every criterion the unit claims must have been attacked, and the three skeptic verdicts are
# not interchangeable -- 'unverifiable' is not 'stands'.
attacked = {c.get("id"): c for c in v.get("criteria", []) if isinstance(c, dict)}
for cid in criteria:
    c = attacked.get(cid)
    if c is None:
        print(f"REVIEW GATE FAIL [criterion] {cid} has no skeptic verdict -- a criterion with no "
              f"verdict and no command output is unverified, and unverified is not satisfied")
        rc = 1
    elif c.get("skeptic") not in ("stands", "refuted", "unverifiable"):
        print(f"REVIEW GATE FAIL [criterion] {cid} skeptic={c.get('skeptic')!r}"); rc = 1
    elif c["skeptic"] == "refuted":
        print(f"REVIEW GATE FAIL [criterion] {cid} was REFUTED: {c.get('evidence','(no evidence quoted)')}")
        rc = 1
    elif c["skeptic"] == "unverifiable":
        # 'unverifiable' is a skeptic that tried and could not check. That IS the unverified case,
        # and the done-judge contract is explicit that unverified is not satisfied. Letting it pass
        # here would let a unit whose every criterion is uncheckable through the gate.
        print(f"REVIEW GATE FAIL [criterion] {cid} is UNVERIFIABLE -- nobody could check it "
              f"({c.get('evidence','no reason given')}). Unverified is not satisfied; either make it "
              f"checkable or take it out of the criteria, but do not bank it as a pass")
        rc = 1

blocking = v.get("blocking") or []
if blocking:
    print(f"REVIEW GATE FAIL [blocking] {len(blocking)} blocking finding(s):")
    for b in blocking[:5]:
        print(f"       - {b}")
    rc = 1
if verdict == "blocked":
    print("REVIEW GATE FAIL [blocked] the review could not run to completion -- "
          "'blocked' is not a licence to proceed")
    rc = 1
raise SystemExit(rc)
PY
[ $? -eq 0 ] || rc=1

# ---- 5. The reviewer must not have touched the work. ------------------------------------
# Five of the six lenses hold Edit and Write. The read-only instruction lives in a prompt, and a
# prompt is not an enforcement mechanism -- so verify the tree instead of trusting the sentence.
if [ -n "$WORKTREE" ] && [ -n "$EXPECT_HEAD" ]; then
    actual="$(git -C "$WORKTREE" rev-parse HEAD 2>/dev/null)"
    dirty="$(git -C "$WORKTREE" status --porcelain 2>/dev/null)"
    [ "$actual" = "$EXPECT_HEAD" ] || fail mutation "the reviewed branch MOVED during review: expected $EXPECT_HEAD, found $actual
       -- a reviewer that edits the work it grades cannot gate it"
    [ -z "$dirty" ] || fail mutation "the worktree is dirty after review -- a lens wrote to it:
$dirty"
fi

[ "$rc" -eq 0 ] && echo "REVIEW GATE PASS  every lens reported, every criterion attacked, nothing blocking, work untouched"
exit "$rc"
