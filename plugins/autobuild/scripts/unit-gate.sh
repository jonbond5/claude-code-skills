#!/usr/bin/env bash
# unit-gate.sh — the three checks an orchestrator must run on a finished unit, as one
# command whose exit status is the verdict.
#
# These existed as prose in jobs/build-feature.md and were skipped in the 2026-08-18 live
# runs by the orchestrator that wrote them. A gate nobody is forced to run is a suggestion.
# This is not a hook: it runs only when invoked, touches only the paths it is given, and
# cannot outlive the run that called it.
#
#   unit-gate.sh --worktree DIR --base SHA --branch NAME --files "a.py b.py" \
#                [--setup-cmd CMD] [--test-cmd CMD]
#
# Exit 0 only if every gate passes. Any failure names the gate and what it saw.
set -uo pipefail

WORKTREE= BASE= BRANCH= FILES= SETUP_CMD= TEST_CMD=
while [ $# -gt 0 ]; do
    case "$1" in
        --worktree)  WORKTREE="$2"; shift 2 ;;
        --base)      BASE="$2";     shift 2 ;;
        --branch)    BRANCH="$2";   shift 2 ;;
        --files)     FILES="$2";    shift 2 ;;
        --setup-cmd) SETUP_CMD="$2";shift 2 ;;
        --test-cmd)  TEST_CMD="$2"; shift 2 ;;
        *) echo "unit-gate: unknown argument $1" >&2; exit 2 ;;
    esac
done
for req in WORKTREE BASE BRANCH FILES; do
    [ -n "${!req}" ] || { echo "unit-gate: --${req,,} is required" >&2; exit 2; }
done
[ -d "$WORKTREE/.git" ] || [ -f "$WORKTREE/.git" ] || { echo "unit-gate: $WORKTREE is not a git worktree" >&2; exit 2; }

rc=0
fail() { echo "GATE FAIL [$1] $2"; rc=1; }

# ---- Gate 1: LANDED. `status: completed` from the harness says nothing. -------------
dirty="$(git -C "$WORKTREE" status --porcelain)"
commits="$(git -C "$WORKTREE" log --oneline "$BASE..$BRANCH" 2>/dev/null)"
[ -z "$dirty" ]    || fail landed "uncommitted changes in the worktree:
$dirty"
[ -n "$commits" ]  || fail landed "no commits on $BRANCH since $BASE -- nothing to integrate"

# ---- Gate 2: LANE. Every changed path must be one the unit declared. ----------------
# The unit's own run-trace is exempt by construction. agents/implementer.md requires every
# implementer to emit AND COMMIT .pipeline/units/<unit-id>.jsonl from its own worktree, which
# would otherwise directly contradict this gate on every single unit -- an agent caught between
# "commit your trace" and "touch nothing outside your lane" from the same system. Excluding the
# path here, rather than making every declared file list name it, is what makes the two
# instructions consistent with each other instead of leaving that choice to the agent.
changed="$(git -C "$WORKTREE" diff --name-only "$BASE..$BRANCH" 2>/dev/null)"
extra=""
for path in $changed; do
    # The exemption is for a TRACE, not for a location. Matching on the path alone let a real
    # source file ride in under a .jsonl name and leave the lane check silent -- MEASURED
    # 2026-09-06: a copy of this very script, committed as .pipeline/units/exfil.jsonl, passed
    # the gate. So the path must match AND the content must actually be one JSON object per
    # line carrying an "event" key. A file that cannot be executed as code is the point.
    case "$path" in
        .pipeline/units/*.jsonl)
            if git -C "$WORKTREE" show "$BRANCH:$path" 2>/dev/null | awk '
                /^[[:space:]]*$/ { next }
                !/^[[:space:]]*\{.*\}[[:space:]]*$/ { bad=1; exit }
                !/"event"[[:space:]]*:/               { bad=1; exit }
                { seen=1 }
                END { exit (bad || !seen) ? 1 : 0 }'; then
                continue
            fi
            ;;
    esac
    case " $FILES " in
        *" $path "*) : ;;
        *) extra="$extra $path" ;;
    esac
done
if [ -n "$extra" ]; then
    fail lane "changed files outside the declared list:$extra
       -> this is a discovery for scope-arbiter, NOT something to fix by widening the list"
fi

# ---- Gate 3: CLEAN ENVIRONMENT. The unit's green must survive its own delivery. -----
# MEASURED twice on 2026-08-18, once per fixture archetype: a unit reported its suite green
# while the delivered artifact failed, because the pass depended on a virtualenv or a
# PYTHONPATH the unit had active and then removed to leave a clean tree. Re-running in the
# unit's own worktree reproduces its environment and therefore reproduces its illusion.
# A fresh clone with the Python environment variables stripped does not.
if [ -n "$TEST_CMD" ]; then
    clone="$(mktemp -d)"
    trap 'rm -rf "$clone"' EXIT
    if ! git clone --quiet --no-hardlinks --branch "$BRANCH" "$WORKTREE" "$clone/repo" 2>/dev/null; then
        fail clean-env "could not clone $BRANCH out of the worktree"
    else
        out=""; setup_ok=1
        if [ -n "$SETUP_CMD" ]; then
            out="$(cd "$clone/repo" && env -u PYTHONPATH -u VIRTUAL_ENV -u PYTHONHOME bash -lc "$SETUP_CMD" 2>&1)"
            if [ $? -ne 0 ]; then setup_ok=0; fail clean-env "setup failed in a fresh clone:
$(printf '%s' "$out" | tail -5)"; fi
        fi
        if [ "$setup_ok" -eq 1 ]; then
            out="$(cd "$clone/repo" && env -u PYTHONPATH -u VIRTUAL_ENV -u PYTHONHOME bash -lc "$TEST_CMD" 2>&1)"
            if [ $? -ne 0 ]; then
                fail clean-env "tests pass in the worktree but FAIL from a fresh clone --
       the unit's green depends on environment state it did not deliver:
$(printf '%s' "$out" | tail -6)"
            fi
        fi
    fi
fi

[ "$rc" -eq 0 ] && echo "GATE PASS  landed + in-lane$([ -n "$TEST_CMD" ] && echo " + green from a fresh clone")"
exit "$rc"
