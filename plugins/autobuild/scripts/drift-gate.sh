#!/usr/bin/env bash
# drift-gate.sh — did every requirement in the ask reach a verdict, and does the run admit what it
# did not build?
#
#   drift-gate.sh --coverage PATH [--allow-dropped]
#
# The gate is NOT "everything was built" -- a run that correctly declines to build on refuted
# premises is a good run. The gate is that nothing is UNACCOUNTED FOR: every requirement carries a
# status and evidence, every drop carries a justification, and a decision that contradicts the ask
# is surfaced rather than buried in a rationale.
set -uo pipefail
COVERAGE= ALLOW_DROPPED=0
while [ $# -gt 0 ]; do
    case "$1" in
        --coverage)       COVERAGE="$2"; shift 2 ;;
        --allow-dropped)  ALLOW_DROPPED=1; shift ;;
        *) echo "drift-gate: unknown argument $1" >&2; exit 2 ;;
    esac
done
[ -n "$COVERAGE" ] || { echo "drift-gate: --coverage is required" >&2; exit 2; }
if [ ! -f "$COVERAGE" ]; then
    echo "DRIFT GATE FAIL [missing] no coverage map at $COVERAGE -- nothing mapped the ask to the work,"
    echo "       so 'we built half of it on purpose' and 'we built half of it' are the same artifact"
    exit 1
fi

python3 - "$COVERAGE" "$ALLOW_DROPPED" <<'PY'
import json, sys
path, allow_dropped = sys.argv[1], sys.argv[2] == "1"
try:
    c = json.load(open(path))
except Exception as e:
    print(f"DRIFT GATE FAIL [parse] {path} is not valid JSON: {e}"); raise SystemExit(1)

reqs = c.get("requirements")
if not isinstance(reqs, list) or not reqs:
    print("DRIFT GATE FAIL [empty] the coverage map lists no requirements -- an ask that decomposes "
          "into nothing was not decomposed"); raise SystemExit(1)

rc = 0
VALID = {"satisfied", "partial", "dropped", "reinterpreted", "unverifiable"}
NEEDS_JUSTIFICATION = {"dropped", "partial", "reinterpreted"}
counts = {}
for r in reqs:
    rid = r.get("id", "<no id>")
    st = r.get("status")
    counts[st] = counts.get(st, 0) + 1
    if st not in VALID:
        print(f"DRIFT GATE FAIL [status] {rid} has status {st!r}"); rc = 1; continue
    if not str(r.get("text", "")).strip():
        print(f"DRIFT GATE FAIL [text] {rid} does not quote the ask's own words -- a requirement "
              f"restated in the auditor's words is the drift, not the measurement"); rc = 1
    if st == "satisfied" and not str(r.get("evidence", "")).strip():
        print(f"DRIFT GATE FAIL [evidence] {rid} is 'satisfied' with no evidence -- a satisfied "
              f"claim with nothing run behind it is the thing this gate exists to catch"); rc = 1
    if st in NEEDS_JUSTIFICATION and not str(r.get("justification", "")).strip():
        print(f"DRIFT GATE FAIL [justification] {rid} is '{st}' with no justification. A justified "
              f"drop is fine; an unexplained one is the run quietly narrowing the ask"); rc = 1
    if st == "unverifiable":
        print(f"DRIFT GATE FAIL [unverifiable] {rid} could not be checked ({r.get('evidence','no reason')}) "
              f"-- unverified is not satisfied"); rc = 1

dropped = [r for r in reqs if r.get("status") in ("dropped", "partial", "reinterpreted")]
if dropped and not allow_dropped:
    print(f"DRIFT GATE FAIL [delta] {len(dropped)} of {len(reqs)} requirements were not delivered as "
          f"asked. Each carries a justification, so this may well be correct -- but it is the USER's "
          f"call, not the run's. Re-run with --allow-dropped once it has been surfaced to them:")
    for r in dropped:
        print(f"       - {r.get('id')} [{r.get('status')}] {str(r.get('text',''))[:80]}")
        print(f"         because: {str(r.get('justification',''))[:100]}")
    rc = 1

contradictions = [d for d in c.get("decision_audit", []) if d.get("kind") == "contradicts_ask"]
if contradictions:
    print(f"DRIFT GATE FAIL [decision] {len(contradictions)} decision(s) CONTRADICT the ask rather than "
          f"resolving a silence in it. A recorded rationale does not launder this:")
    for d in contradictions:
        print(f"       - decided: {str(d.get('decision',''))[:80]}")
        print(f"         ask says: {str(d.get('ask_words',''))[:80]}")
    rc = 1

extras = c.get("unasked_additions") or []
if extras:
    print(f"  NOTE: {len(extras)} thing(s) built that no requirement asked for (not a failure, but the "
          f"user should see them):")
    for e in extras[:5]:
        print(f"       - {e}")

print(f"  coverage: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
raise SystemExit(rc)
PY
rc=$?
[ "$rc" -eq 0 ] && echo "DRIFT GATE PASS  every requirement mapped, evidenced, and accounted for"
exit "$rc"
