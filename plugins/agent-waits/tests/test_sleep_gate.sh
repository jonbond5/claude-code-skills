#!/usr/bin/env bash
# Conformance suite for sleep-gate's scripts. Every guard is driven in both
# directions: a constructed violation it must refuse, and legitimate input it
# must stay quiet on. Needs only bash and git. Runs entirely in a temp HOME.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS="$HERE/../skills/sleep-gate/scripts"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home"; mkdir -p "$HOME"
FAILS=0

pass() { echo "  PASS $1"; }
fail() { echo "  FAIL $1"; FAILS=$((FAILS + 1)); }
# expect <name> <want_exit> <cmd...>: asserts on the real exit status.
expect() {
  local name="$1" want="$2"; shift 2
  local out rc
  out="$("$@" 2>&1)"; rc=$?
  if [[ $rc -eq $want ]]; then pass "$name"; else fail "$name (want exit $want, got $rc): $out"; fi
  LAST_OUT="$out"
}

# --- parse_duration: bad input refused, good input converted -----------------
expect "parse_duration rejects empty"   2 bash "$SCRIPTS/parse_duration.sh"
expect "parse_duration rejects garbage" 2 bash "$SCRIPTS/parse_duration.sh" "soon"
expect "parse_duration rejects -5m"     2 bash "$SCRIPTS/parse_duration.sh" "-5m"
for pair in "30s:30" "3m:180" "1h:3600" "90:90"; do
  expect "parse_duration ${pair%%:*}" 0 bash "$SCRIPTS/parse_duration.sh" "${pair%%:*}"
  [[ "$LAST_OUT" == "${pair##*:}" ]] || fail "parse_duration ${pair%%:*} printed '$LAST_OUT', want ${pair##*:}"
done

# --- snapshot + resume_check: clean, then drift, then missing breadcrumb -----
REPO="$TMP/repo"; mkdir -p "$REPO"
git -C "$REPO" init -q -b main
git -C "$REPO" -c user.email=t@t -c user.name=t commit -q --allow-empty -m one
# snapshot.sh links ~/.claude/sleep-gate/state/current without creating that
# directory itself (a latent upstream bug), so the real layout is used here.
STATE="$HOME/.claude/sleep-gate/state/run1"
( cd "$REPO" && bash "$SCRIPTS/snapshot.sh" "$STATE" 60 "test" >/dev/null )
[[ -f "$STATE/on-resume.md" ]] && pass "snapshot writes breadcrumb" || fail "snapshot wrote no breadcrumb"
grep -q '^git_branch: main' "$STATE/on-resume.md" && pass "snapshot records branch" || fail "snapshot missed branch"

expect "resume_check clean state exits 0" 0 bash "$SCRIPTS/resume_check.sh" "$STATE"
git -C "$REPO" -c user.email=t@t -c user.name=t commit -q --allow-empty -m two
expect "resume_check detects HEAD drift" 1 bash "$SCRIPTS/resume_check.sh" "$STATE"
[[ "$LAST_OUT" == *"DRIFT git HEAD changed"* ]] || fail "drift run did not say HEAD changed"
git -C "$REPO" checkout -q -b other
expect "resume_check detects branch drift" 1 bash "$SCRIPTS/resume_check.sh" "$STATE"
expect "resume_check missing breadcrumb exits 2" 2 bash "$SCRIPTS/resume_check.sh" "$TMP/nowhere"
expect "resume_check follows 'current' symlink" 1 bash "$SCRIPTS/resume_check.sh" current

# --- log_event: appends one tab-separated line per call ----------------------
bash "$SCRIPTS/log_event.sh" slept 60 ok
bash "$SCRIPTS/log_event.sh" woke 61 ok
n="$(wc -l < "$HOME/.claude/sleep-gate/telemetry.log")"
[[ "$n" -eq 2 ]] && pass "log_event appends one line per call" || fail "log_event wrote $n lines, want 2"
awk -F'\t' 'NF!=4{bad=1} END{exit bad}' "$HOME/.claude/sleep-gate/telemetry.log" \
  && pass "log_event lines have four fields" || fail "log_event line is not four fields"

# --- preflight: advisory only, always exits 0, warns on a dirty tree ---------
( cd "$REPO" && bash "$SCRIPTS/preflight.sh" ) >"$TMP/pf_clean" 2>&1; rc=$?
[[ $rc -eq 0 ]] && pass "preflight exits 0 on a clean tree" || fail "preflight exit $rc"
grep -q 'WARN dirty' "$TMP/pf_clean" && fail "preflight warned on a clean tree" || pass "preflight quiet on a clean tree"
echo x > "$REPO/untracked.txt"
( cd "$REPO" && bash "$SCRIPTS/preflight.sh" ) >"$TMP/pf_dirty" 2>&1; rc=$?
[[ $rc -eq 0 ]] && pass "preflight still exits 0 on a dirty tree" || fail "preflight exit $rc on dirty tree"
grep -q 'WARN dirty' "$TMP/pf_dirty" && pass "preflight warns on a dirty tree" || fail "preflight did not warn on a dirty tree"

echo
if [[ $FAILS -eq 0 ]]; then echo "all passed"; exit 0; fi
echo "$FAILS failed"; exit 1
