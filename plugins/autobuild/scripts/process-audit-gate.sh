#!/usr/bin/env bash
# process-audit-gate.sh — did this agent's CLAIMS come from its own evidence, or from somewhere
# a reviewer of its transcript would never see?
#
# Every other gate in this suite grades the OUTPUT (does the criterion hold, does the coverage map
# add up). This one grades the PROCESS that produced the output: whether a "MEASURED" tag has a real
# tool call behind it, whether a quoted string exists anywhere in the transcript's own tool results,
# whether a first-person "I fetched/ran/read this myself" has the matching call, and whether the
# summary a reader sees carries the same qualifiers the body does.
#
# Root cause this exists to catch (MEASURED against a labelled 2026-09-02 transcript corpus): a
# research fan-out produced confidently wrong claims via five distinct mechanisms — a summarizing
# fetch tool standing in for raw bytes, a "verifier" that delegated every check and reported its
# sub-agents' work as its own first-person retrieval, zero-evidence agents applying a MEASURED tag
# by the dozen, cited sources never actually retrieved, and a compression step that drops a sample
# size / possessive attribution / bound direction between a document's body and its own summary.
#
#   process-audit-gate.sh --transcript PATH[=DOC] [--transcript PATH[=DOC] ...] [--json OUT]
#   process-audit-gate.sh --dir SUBAGENTS_DIR --map agent_id_to_doc.json [--json OUT]
#
# Exit 0 only if no check raised a flag on any named transcript. Every flag names the agent, the
# check, and quotes the offending text — never a description of it.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TRANSCRIPTS=() DIR= MAP= JSON_OUT= QUOTE_MIN=40 FETCH_MIN=2000

while [ $# -gt 0 ]; do
    case "$1" in
        --transcript)  TRANSCRIPTS+=("$2"); shift 2 ;;
        --dir)         DIR="$2";  shift 2 ;;
        --map)         MAP="$2";  shift 2 ;;
        --json)        JSON_OUT="$2"; shift 2 ;;
        --quote-min)   QUOTE_MIN="$2"; shift 2 ;;
        --fetch-min)   FETCH_MIN="$2"; shift 2 ;;
        *) echo "process-audit-gate: unknown argument $1" >&2; exit 2 ;;
    esac
done

if [ "${#TRANSCRIPTS[@]}" -eq 0 ] && [ -z "$DIR" ]; then
    echo "process-audit-gate: need at least one --transcript, or --dir + --map" >&2
    exit 2
fi

python3 "$HERE/process_audit_checks.py" \
    --quote-min "$QUOTE_MIN" --fetch-min "$FETCH_MIN" \
    ${DIR:+--dir "$DIR"} ${MAP:+--map "$MAP"} ${JSON_OUT:+--json "$JSON_OUT"} \
    -- "${TRANSCRIPTS[@]}"
