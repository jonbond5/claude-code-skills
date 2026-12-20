"""Added-text analysis for the memory guard: which lines does an edit ADD, what heading/lead-in/list do they sit
in, and does that structure ALONE make them a status list (no model needed)?

A bare item such as `- retry_backoff_ms for imported accounts` says nothing by itself; under `## Still failing on
develop` it is a status claim. So the guard judges added lines together with their context."""
from __future__ import annotations

import difflib
import re

from bug_ledger.claims import POINTER, find_claims

HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*\S)\s*$")
LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
TABLE_ROW = re.compile(r"^\s*\|")

_F = re.IGNORECASE
# vocabulary that makes a heading or lead-in line a STATUS heading
STATUS_HEADING = re.compile(
    r"\b(?:still|broken|failing|failures?|unresolved|outstanding|regress\w*|not working|todo|wontfix|reopened)\b"
    r"|\bfixed(?![-\w])|\bresolved\b|\bclosed\b"
    r"|\bknown\s+(?:issues?|bugs?|broken|problems?|defects?)\b"
    r"|\bopen\s+(?:issues?|bugs?|items?|defects?|problems?|failures?|regressions?)\b"
    r"|\b(?:issues?|bugs?|defects?)\s+(?:list|tracker|status|log|backlog)\b"
    r"|^\W*(?:open|bugs?|issues?|defects?|known problems?|problems?)\W*$"
    r"|\bare\s+open\b|\bremain(?:s|ing)?\s+open\b", _F)
NEUTRAL_OPEN = re.compile(r"\bopen[- ](?:questions?|source|work|items? for discussion)\b", _F)


def is_status_heading(text: str) -> bool:
    t = NEUTRAL_OPEN.sub(" ", text)
    return bool(STATUS_HEADING.search(t))


def added_blocks(before: str, after: str):
    """Contiguous blocks of lines in `after` that `before` did not have: [(start_index, [lines])]."""
    a, b = before.splitlines(), after.splitlines()
    blocks = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("insert", "replace") and any(l.strip() for l in b[j1:j2]):
            blocks.append((j1, b[j1:j2]))
    return blocks


def heading_path(lines, idx: int) -> list:
    """Headings above line idx, outermost first (strictly decreasing level while walking up)."""
    path, level = [], 7
    for i in range(idx - 1, -1, -1):
        m = HEADING.match(lines[i])
        if m and len(m.group(1)) < level:
            path.append(lines[i].strip())
            level = len(m.group(1))
            if level == 1:
                break
    return list(reversed(path))


def lead_in(lines, idx: int):
    """The non-list line that introduces the list the line at idx belongs to (or None)."""
    i = idx - 1
    while i >= 0 and (LIST_ITEM.match(lines[i]) or TABLE_ROW.match(lines[i])):
        i -= 1
    if i >= 0 and lines[i].strip() and not HEADING.match(lines[i]):
        return lines[i].strip()
    return None


def preceding_items(lines, idx: int, limit: int = 8) -> list:
    out, i = [], idx - 1
    while i >= 0 and len(out) < limit and (LIST_ITEM.match(lines[i]) or TABLE_ROW.match(lines[i])):
        out.append(lines[i])
        i -= 1
    return out


def context_text(after: str, blocks, preceding: int = 5) -> str:
    """Heading path + up to `preceding` lines above each added block, for the classifier (marked CONTEXT)."""
    lines = after.splitlines()
    parts = []
    for start, _blk in blocks:
        ctx = heading_path(lines, start) + [l for l in lines[max(0, start - preceding):start]
                                             if l.strip() and l.strip() not in heading_path(lines, start)]
        parts.append("\n".join(ctx))
    return "\n...\n".join(p for p in parts if p)


PLACEHOLDER = re.compile(r"^\W*\(?\s*(?:none|n/?a|nothing|empty|tbd)\b[^)]*\)?\W*$", _F)


def added_line_indexes(before: str, after: str) -> list:
    a, b = before.splitlines(), after.splitlines()
    out = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            out.extend(range(j1, j2))
    return out


def structural_claims(before: str, after: str) -> list:
    """Deterministic rule, per added line (headings inside the addition count): a line that sits under a status
    heading, directly under a status lead-in, or in a list whose existing items already read as status claims,
    is blocked without asking a model. Placeholders such as `(none yet)` are not claims."""
    lines = after.splitlines()
    hits = []
    for i in added_line_indexes(before, after):
        line = lines[i]
        if not line.strip() or HEADING.match(line) or PLACEHOLDER.match(line.strip(" -*+|")):
            continue
        if "ledger" in line.lower() and POINTER.search(line):      # the guard's own advice is always exempt
            continue
        path = heading_path(lines, i)
        item = bool(LIST_ITEM.match(line) or TABLE_ROW.match(line))
        lead = lead_in(lines, i) if item else None
        if lead is None and i > 0 and lines[i - 1].strip() and not HEADING.match(lines[i - 1]) \
                and not LIST_ITEM.match(lines[i - 1]):
            lead = lines[i - 1].strip()               # the line directly above the addition
        status_items = [it for it in preceding_items(lines, i) if find_claims(it.strip(" -*+|"), lenient=True)]
        why = None
        if path and is_status_heading(path[-1]):
            why = f"under the status heading {path[-1]!r}"
        elif lead and is_status_heading(lead) and (lead.endswith(":") or item):
            why = f"directly under the status lead-in {lead!r}"
        elif status_items and item:
            why = f"added to a list whose items read as status claims ({status_items[0].strip()[:60]!r})"
        if why:
            hits.append((line.strip(), why))
    return hits


def line_context(lines, idx: int, preceding: int = 3) -> str:
    """Heading path + a few preceding lines for one line (used by migrate-notes)."""
    path = heading_path(lines, idx)
    prev = [l for l in lines[max(0, idx - preceding):idx] if l.strip() and l.strip() not in path]
    return "\n".join(path + prev)
