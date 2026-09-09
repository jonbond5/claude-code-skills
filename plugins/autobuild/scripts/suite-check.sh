#!/usr/bin/env bash
# suite-check.sh — is this suite internally coherent enough to run?
#
# Every check here exists because the thing it checks for actually happened, in this plugin,
# and was found by accident rather than by a check. Run it after editing the suite and before
# relying on it.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
rc=0
fail() { echo "SUITE FAIL [$1] $2"; rc=1; }
note() { echo "  ok   $1"; }

# --- 1. Every agent a skill or recipe names must exist -----------------------------------
# A brief that dispatches a missing agent fails at the dispatch, mid-run, after the units are cut.
missing=""
# The roster lives in agents/MANIFEST, which is INDEPENDENT of the directory listing. It was
# derived from `ls agents/` for about five minutes, until removing a newly added agent left the
# check green: if "known" comes from the files, a missing file is simply not known. Before that it
# was a hardcoded list, which made every agent added after the check invisible to it. The manifest
# is checked in BOTH directions, so adding an agent without listing it fails too.
MANIFEST="$ROOT/agents/MANIFEST"
if [ ! -f "$MANIFEST" ]; then
    fail agents "no agents/MANIFEST -- nothing independent says which agents this suite dispatches"
else
    while read -r a; do
        [ -n "$a" ] || continue
        [ -f "$ROOT/agents/$a.md" ] || missing="$missing $a"
    done < "$MANIFEST"
    for f in "$ROOT"/agents/*.md; do
        b="$(basename "$f" .md)"
        grep -qxF "$b" "$MANIFEST" || fail agents "agents/$b.md exists but is not in agents/MANIFEST"
    done
fi
for ref in $(grep -rhoE '`?autobuild:[a-z-]+`?' "$ROOT/skills" "$ROOT/jobs" 2>/dev/null \
              | tr -d '`' | sed 's/^autobuild://' | sort -u); do
    case "$ref" in
        autobuild|design|review) continue ;;
    esac
    grep -qxF "$ref" "$MANIFEST" || missing="$missing $ref"
done
[ -z "$missing" ] && note "every referenced agent exists" || fail agents "referenced but not defined:$missing"

# --- 2. No `allowed-tools:` in a skill's frontmatter --------------------------------------
# MEASURED 2026-07-31: it silently breaks MODEL invocation while leaving /slash invocation
# working, so the skill looks like it is being "chosen against" rather than misconfigured.
hits="$(grep -ln '^allowed-tools:' "$ROOT"/skills/*/SKILL.md 2>/dev/null)"
[ -z "$hits" ] && note "no allowed-tools footgun in any skill" || fail frontmatter "allowed-tools breaks model invocation: $hits"

# --- 3. Every script a recipe invokes must exist and parse --------------------------------
for s in $(grep -rhoE '\$\{CLAUDE_PLUGIN_ROOT\}/scripts/[a-z-]+\.sh' "$ROOT/jobs" "$ROOT/skills" 2>/dev/null | sed 's|.*/scripts/||' | sort -u); do
    if [ ! -f "$ROOT/scripts/$s" ]; then fail scripts "recipe invokes scripts/$s which does not exist"
    elif ! bash -n "$ROOT/scripts/$s" 2>/dev/null; then fail scripts "scripts/$s does not parse"
    else note "scripts/$s exists and parses"; fi
done

# --- 4. The workflow-script mirror must be in sync ----------------------------------------
# MEASURED 2026-08-17: two divergent tracked copies of both .mjs scripts sat side by side for
# weeks. The Workflow tool resolves {name:...} from ~/.claude/workflows/, so every by-name
# invocation ran a stale fork carrying none of the calibration -- and nothing reported it.
# The parked doc calls re-divergence "the most likely way this breaks again". This is the check
# that was missing.
mirror="$HOME/.claude/workflows"
if [ -d "$mirror" ]; then
    for f in "$ROOT"/workflows/*.mjs; do
        b="$(basename "$f")"
        if [ ! -f "$mirror/$b" ]; then fail mirror "$b missing from $mirror -- a by-name invocation would not find it"
        elif ! cmp -s "$f" "$mirror/$b"; then
            fail mirror "$b DIFFERS between the skill copy and $mirror -- a by-name invocation runs the other one"
        else note "workflows/$b in sync with the by-name resolution directory"; fi
    done
else
    note "no $mirror directory — nothing to keep in sync"
fi

# --- 4b. The build -> review link must be real, not asserted -----------------------------
# `review` is a mandatory stage of every build run. If the recipe stops calling it, or stops
# gating on its record, the suite still "has" a review skill and no longer uses it -- and the
# failure is invisible, because everything still passes.
BUILD_RECIPE="$ROOT/jobs/build-feature.md"
grep -q 'the `review` skill' "$BUILD_RECIPE" \
    || fail link "the build recipe never calls the review skill -- review is supposed to be a mandatory stage"
grep -q 'review-gate.sh' "$BUILD_RECIPE" \
    || fail link "the build recipe calls review but does not gate on its record; prose verdicts are not checkable"
grep -q 'verdict.json' "$ROOT/skills/review/SKILL.md" \
    || fail link "the review skill does not emit the verdict record the build recipe gates on"
note "build calls review, and gates on review's record"

# The lens roster lives in two places -- review's table and the gate's default. They drift silently:
# the gate would pass a review that never dispatched a lens the skill lists.
# Read the ROSTER TABLE rows only. A plain grep for backticked lens names also catches
# `code-simplifier` from the paragraph that explicitly excludes it -- which is how the first
# run of this check reported a drift that was in the check.
roster_skill="$(grep -E '^\| `(pr-review-toolkit:[a-z-]+|lens-security)`' "$ROOT/skills/review/SKILL.md" \
                | grep -oE '`[a-z:-]+`' | tr -d '`' | sed 's/^pr-review-toolkit://' | sort -u)"
roster_gate="$(grep -oE '^DEFAULT_LENSES="[^"]+"' "$ROOT/scripts/review-gate.sh" \
                | sed 's/^DEFAULT_LENSES="//; s/"$//' | tr ' ' '\n' | sort -u)"
if [ "$roster_skill" = "$roster_gate" ]; then
    note "the lens roster matches between the review skill and the gate"
else
    fail link "lens roster DRIFT between skills/review/SKILL.md and scripts/review-gate.sh:
       only in the skill: $(comm -23 <(echo "$roster_skill") <(echo "$roster_gate") | tr '\n' ' ')
       only in the gate:  $(comm -13 <(echo "$roster_skill") <(echo "$roster_gate") | tr '\n' ' ')"
fi

# --- 5. Every skill frontmatter carries a name and a description --------------------------
for s in "$ROOT"/skills/*/SKILL.md; do
    grep -q '^name:' "$s" && grep -q '^description:' "$s" \
        || fail frontmatter "$(basename "$(dirname "$s")")/SKILL.md is missing name or description"
done
note "every skill declares a name and a description"

[ "$rc" -eq 0 ] && echo "SUITE OK — coherent enough to run"
exit "$rc"
