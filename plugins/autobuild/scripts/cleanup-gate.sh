#!/usr/bin/env bash
# cleanup-gate.sh — turn a verified disposal record into removals, or refuse.
#
#   cleanup-gate.sh --record PATH [--apply]
#
# WITHOUT --apply it only reports: reporting is the default and deletion is the exception, per run.
# WITH --apply it removes ONLY entries the verifier marked DISPOSE with a proof, one literal path at
# a time. It never expands a glob, never takes a pattern, and refuses the whole batch if any entry
# looks like one -- a pattern delete on a shared host is how you take out another tenant's work.
set -uo pipefail
RECORD= APPLY=0
while [ $# -gt 0 ]; do
    case "$1" in
        --record) RECORD="$2"; shift 2 ;;
        --apply)  APPLY=1; shift ;;
        *) echo "cleanup-gate: unknown argument $1" >&2; exit 2 ;;
    esac
done
[ -n "$RECORD" ] || { echo "cleanup-gate: --record is required" >&2; exit 2; }
[ -f "$RECORD" ] || { echo "CLEANUP GATE FAIL [missing] no disposal record at $RECORD" >&2; exit 1; }

# --- Validate the record before anything is removed --------------------------------------
python3 - "$RECORD" <<'PY'
import json, sys, os
path = sys.argv[1]
try:
    rec = json.load(open(path))
except Exception as e:
    print(f"CLEANUP GATE FAIL [parse] {path} is not valid JSON: {e}"); raise SystemExit(1)
cands = rec.get("candidates")
if not isinstance(cands, list):
    print("CLEANUP GATE FAIL [shape] no candidates list"); raise SystemExit(1)

rc = 0
PROTECTED = ("/", "/home", "/Users", "/tmp", "/var", "/etc", "/usr",
             os.path.expanduser("~"), os.path.expanduser("~/.claude"))
for c in cands:
    cid, verdict = c.get("id", ""), c.get("verdict")
    if verdict not in ("DISPOSE", "KEEP"):
        print(f"CLEANUP GATE FAIL [verdict] {cid!r} has verdict {verdict!r}"); rc = 1; continue
    if verdict != "DISPOSE":
        continue
    if any(ch in cid for ch in "*?[]"):
        print(f"CLEANUP GATE FAIL [glob] {cid!r} is a PATTERN, not a literal path. A prefix this run "
              f"uses is a prefix another run may use too -- resolve it to literal ids first")
        rc = 1
    if not str(c.get("proof_cmd", "")).strip() or not str(c.get("proof_output", "")).strip():
        print(f"CLEANUP GATE FAIL [proof] {cid!r} is marked DISPOSE with no command and output behind "
              f"it. Not provably redundant means KEEP")
        rc = 1
    if c.get("class") == "process":
        print(f"CLEANUP GATE FAIL [process] {cid!r} is a live process. A running job is a disclosure, "
              f"never an artifact to delete"); rc = 1
    if cid.rstrip("/") in [p.rstrip("/") for p in PROTECTED]:
        print(f"CLEANUP GATE FAIL [protected] {cid!r} is a protected root"); rc = 1
    if c.get("class") in ("dir", "file") and not cid.startswith("/"):
        print(f"CLEANUP GATE FAIL [relative] {cid!r} is a relative path -- what it resolves to depends "
              f"on who runs this"); rc = 1
    # A branch is not a path and a worktree is not just a directory. Removing either with `rm -rf`
    # silently does nothing to the ref and leaves a REGISTERED orphan whose retry reports "is not a
    # working tree". Both need the repo they belong to.
    if c.get("class") in ("branch", "worktree") and not str(c.get("repo", "")).strip():
        print(f"CLEANUP GATE FAIL [repo] {cid!r} is a {c['class']} with no 'repo' field -- a branch or "
              f"worktree can only be removed through the repository that owns it"); rc = 1
raise SystemExit(rc)
PY
[ $? -eq 0 ] || { echo "CLEANUP GATE FAIL — nothing removed"; exit 1; }

mapfile -t DISPOSE < <(python3 -c "
import json,sys
for c in json.load(open('$RECORD'))['candidates']:
    if c.get('verdict')=='DISPOSE': print(c['id'])")
mapfile -t KEEP < <(python3 -c "
import json,sys
for c in json.load(open('$RECORD'))['candidates']:
    if c.get('verdict')=='KEEP': print(c['id'])")

echo "KEEP (${#KEEP[@]}) — not provably redundant, or not this run's:"
for k in "${KEEP[@]}"; do echo "    $k"; done
echo "DISPOSE (${#DISPOSE[@]}) — proven redundant:"
for d in "${DISPOSE[@]}"; do echo "    $d"; done

if [ "$APPLY" -ne 1 ]; then
    echo "CLEANUP GATE: report only. Nothing was removed. Re-run with --apply to remove the DISPOSE set."
    exit 0
fi

removed=0
# Class-specific removal. Worktrees go through git so the registration goes with them, and they go
# BEFORE their branches -- git refuses to delete a branch a worktree still holds.
while IFS=$'\t' read -r cls cid repo; do
    case "$cls" in
        worktree)
            if git -C "$repo" worktree remove --force "$cid" 2>/dev/null; then
                echo "  removed worktree $cid"; removed=$((removed+1))
            elif [ -e "$cid" ]; then
                echo "  FAILED to remove worktree $cid -- left in place, not forced"
            else echo "  already gone $cid"; fi
            ;;
        branch)
            if git -C "$repo" branch -D "$cid" >/dev/null 2>&1; then
                echo "  deleted branch $cid"; removed=$((removed+1))
            else echo "  already gone (or still held) $cid"; fi
            ;;
        *)
            if [ -e "$cid" ]; then rm -rf -- "$cid" && { echo "  removed $cid"; removed=$((removed+1)); }
            else echo "  already gone $cid"; fi
            ;;
    esac
done < <(python3 -c "
import json
order = {'worktree': 0, 'branch': 1}
cs = [c for c in json.load(open('$RECORD'))['candidates'] if c.get('verdict') == 'DISPOSE']
for c in sorted(cs, key=lambda c: order.get(c.get('class'), 2)):
    print('\t'.join([c.get('class',''), c['id'], c.get('repo','')]))")
git -C "${REPO_HINT:-.}" worktree prune 2>/dev/null || true
echo "CLEANUP GATE APPLIED: $removed removed, ${#KEEP[@]} kept"
