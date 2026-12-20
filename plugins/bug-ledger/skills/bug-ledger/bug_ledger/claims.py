"""Detect sentences that ASSERT BUG STATUS (open / fixed / still broken / regressed ...).

Used by the memory-guard hook (refuse the write) and by migrate-notes (draft candidates).
Heuristic and deliberately conservative: a sentence is a claim only when it pairs a status phrase
with a bug subject, and rules/lessons/pointers are exempt unless they carry a concrete reference
(ledger id, issue number, commit hash) -- a concrete reference plus a status is a claim in any dress.
"""
from __future__ import annotations

import re

_F = re.IGNORECASE

CONCRETE_REF = re.compile(
    r"B-\d{8}-[0-9a-f]{6}"
    r"|(?<![\w/])#\d+\b"
    r"|\b(?:issue|bug|GH)[ -]#?\d+\b"
    r"|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b",
    _F,
)

BUG_NOUN = re.compile(
    r"\b(?:bugs?|defects?|regressions?|issues?|crash(?:es)?|glitch(?:es)?|known[- ]broken|problems?|"
    r"errors?|failures?|leaks?|leakage|race conditions?|mismatch(?:es)?|off-by-one|hangs?|oom)\b"
    r"|B-\d{8}-[0-9a-f]{6}", _F)

# status phrases that are claims on their own (the subject is implicit)
STATUS_STRONG = re.compile(
    r"\bstill\s+(?:broken|fails?|failing|reproduc\w+)\b"
    r"|\bknown[- ]broken\b"
    r"|\bunfixed\b"
    r"|\bnot\s+(?:yet\s+)?fixed(?![-\w])"
    r"|\b(?:regressed|reopened|re-opened)\b"
    r"|\bstatus\s*[:=]\s*(?:open|fixed|closed|resolved|patched|broken)\b", _F)

# status phrases that count only next to a bug subject
STATUS_WEAK = re.compile(
    r"\b(?:is|are|was|were|has\s+been|have\s+been|been|now|got|gets|remains?|still|already)\s+"
    r"(?:been\s+)?(?:fixed|open|resolved|closed|patched|solved|unresolved|outstanding|closed-fixed)\b"
    r"|\b(?:fixed|resolved|patched|closed)\s+(?:in|by|on|at)\b"
    r"|\b(?:fixed|patched|resolved|solved|squashed)(?![-\w])"
    r"|\bno\s+longer\s+(?:happens?|occurs?|reproduc\w+|fails?)\b|\b(?:is|are)\s+gone\b"
    r"|\b(?:unresolved|outstanding|addressed|corrected|repaired|unpatched|persists?|(?:is|are)\s+back|(?:got|been)\s+fixed)\b"
    r"|\b(?:hasn'?t|has\s+not|have\s+not|haven'?t)\s+(?:been\s+)?(?:fixed|repaired|patched|resolved)\b"
    r"|\bno\s+longer\s+reproducible\b|\b(?:broken|open)\s+again\b|\bis\s+back\b"
    r"|\b(?:reappear(?:ed|s)|resurfac\w+|came\s+back)\b"
    r"|\bstill\s+(?:open|there|present|happens?|occurs?|exists?)\b"
    r"|\b(?:open|fixed|resolved|closed)\s*[:—–-]\s"
    r"|\((?:open|fixed|resolved|closed|unfixed)\)", _F)

LESSON_START = re.compile(
    r"^[\s>*\-\d.)]*(?:rule|lesson|how to apply|why|never|always|don'?t|do not|avoid|prefer|remember|"
    r"when|whenever|if|before|after|gotcha|tip|reminder|use|run|see|check|query)\b", _F)
LESSON_ANYWHERE = re.compile(
    r"\b(?:should|must|do not|don'?t|rather than|instead of)\b"
    r"|\bnever\s+(?:mark|write|record|store|trust|assume|claim|close|say|put|keep|rely)\b"
    r"|\balways\s+(?:run|check|verify|write|add|use)\b", _F)

POINTER = re.compile(
    r"ledger.*\b(?:lives?|tracked|recorded|stored|see|check|consult|query|run|derive[sd]?|read)\b"
    r"|\b(?:lives?|tracked|recorded|stored|see|check|consult|query|run|derive[sd]?|read|against|from)\b"
    r".*ledger", _F)   # no \b around 'ledger': it must also match bug_ledger / bug-ledger

_SPLIT = re.compile(r"\n+|(?<=[.!?;])\s+")


def sentences(text: str) -> list:
    return [s.strip() for s in _SPLIT.split(text) if s.strip()]


def is_status_claim(sentence: str, lenient: bool = False) -> bool:
    """lenient=True (migrate-notes only): a status phrase alone suffices; over-drafting a candidate is cheap."""
    has_status = bool(STATUS_STRONG.search(sentence)) or (
        (lenient or bool(BUG_NOUN.search(sentence))) and bool(STATUS_WEAK.search(sentence)))
    if not has_status:
        return False
    if CONCRETE_REF.search(sentence):
        return True
    if LESSON_START.search(sentence) or LESSON_ANYWHERE.search(sentence):
        return False
    if "ledger" in sentence.lower() and POINTER.search(sentence):
        return False
    return True


def find_claims(text: str, lenient: bool = False) -> list:
    return [s for s in sentences(text) if is_status_claim(s, lenient)]


def added_claims(before: str, after: str) -> list:
    """Claims in `after` that `before` did not already contain (multiset difference)."""
    remaining = list(find_claims(before))
    out = []
    for c in find_claims(after):
        if c in remaining:
            remaining.remove(c)
        else:
            out.append(c)
    return out


def added_text(before: str, after: str) -> str:
    """Lines of `after` not present in `before` (what an edit actually introduces)."""
    old = list(before.splitlines())
    out = []
    for line in after.splitlines():
        if line in old:
            old.remove(line)
        else:
            out.append(line)
    return "\n".join(out)


_ANY_STATUS = [STATUS_STRONG, STATUS_WEAK]


def neutral_title(sentence: str) -> str:
    """A title that names the bug but carries no status: the text before the first status phrase."""
    hits = [m for pat in _ANY_STATUS for m in [pat.search(sentence)] if m]
    subject = sentence[:min(m.start() for m in hits)] if hits else sentence
    subject = re.sub(r"\b(?:is|are|was|were|has|have|been|now|still|already|not|yet|no longer)\s*$", "",
                     subject.strip(), flags=_F).strip()
    subject = re.sub(r"^(?:[-*>\s]*)(?:note:|bug:|known-broken:)?\s*", "", subject, flags=_F)
    subject = re.sub(r"\s+", " ", subject).strip(" ,;:-")
    if len(subject) < 4:
        return "unclassified note claim (see origin)"
    return subject[:100]
