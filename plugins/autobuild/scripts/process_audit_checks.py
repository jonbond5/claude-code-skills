#!/usr/bin/env python3
"""process_audit_checks.py — the eight deterministic checks behind process-audit-gate.sh.

Reads one or more agent transcripts (JSONL: each line a message with `.message.content[]` blocks of
type `text` / `thinking` / `tool_use` / `tool_result`), plus optionally the document each agent wrote,
and reports where an agent's CLAIMS outran its own EVIDENCE.

Not a linter on prose quality. Every flag is a concrete, quotable mismatch between something the
agent asserted and something the transcript can or cannot support.

Invoked by process-audit-gate.sh. Can also be run directly:
    python3 process_audit_checks.py --quote-min 40 --fetch-min 2000 -- agent-X.jsonl=doc.md agent-Y.jsonl
"""
import argparse
import json
import re
import sys
from pathlib import Path

EVIDENCE_TOOLS = {"Bash", "Read", "WebFetch", "WebSearch", "Grep", "Glob"}
DELEGATION_TOOLS = {"Agent"}

# Matches curl/wget only in COMMAND position (start of the string, or right after a shell
# separator) followed by a flag or URL-looking argument. A bare substring match is not enough: a
# `cat > file <<'EOF' ... EOF` Bash call that WRITES a document mentioning "curl" in its own prose
# (this corpus has one) is not a raw-retrieval call just because the word appears in the heredoc body.
CURL_RE = re.compile(r"(?:^|[\n;&|]|\$\()\s*(?:curl|wget)\s+\S", re.I)
URL_RE = re.compile(r"https?://[^\s\)\]\"'<>]+")
# Bare issue-style identifiers: '#' immediately followed by 3-7 digits, never preceded by a heading
# marker's trailing space (a markdown heading is '# Title', not '#1234').
ISSUE_RE = re.compile(r"(?<![A-Za-z0-9])#(\d{3,7})\b")
ISSUE_IN_URL_RE = re.compile(r"issues?/(\d+)")

# Double or curly-double quoted strings only — single quotes are too noisy (contractions, code).
# Pair STRAIGHT with STRAIGHT and CURLY with CURLY separately, and pair every quote in the text
# BEFORE filtering by length. Filtering inside the regex (`{40,}`) lets a short quote's closing
# mark get reinterpreted as the next candidate's opening mark, which stitches unrelated prose
# between two real quotes into a fabricated "quote" that was never inside any quotation mark.
_STRAIGHT_QUOTE_RE = re.compile(r'"([^"\n]*)"')
_CURLY_QUOTE_RE = re.compile(r'“([^”\n]*)”')

FIRST_PERSON_CHECKS = [
    # (pattern, label, requirement-fn over a ToolCounts-like dict)
    (re.compile(r"\bre-?fetched\b|\bI fetched\b", re.I), "fetched",
     lambda c: c["webfetch"] > 0 or c["curl"] > 0),
    (re.compile(r"\bI ran\b", re.I), "ran",
     lambda c: c["bash"] > 0),
    (re.compile(r"\bI read\b|\bread directly\b", re.I), "read",
     lambda c: c["read"] > 0 or c["bash"] > 0 or c["grep"] > 0),
    (re.compile(r"\bI verified\b|\bI confirmed\b", re.I), "verified/confirmed",
     lambda c: c["bash"] > 0 or c["webfetch"] > 0 or c["read"] > 0 or c["grep"] > 0),
    (re.compile(r"\bmyself\b", re.I), "...myself",
     lambda c: (c["bash"] + c["webfetch"] + c["read"] + c["grep"] + c["webfetch"]) > 0),
]

QUALIFIER_PATTERNS = [
    re.compile(r"\bn\s*=\s*\d+", re.I),
    re.compile(r"\d+\s*(ground-truth\s+)?cases?\b", re.I),
    re.compile(r"\d+\s*replicates?\b", re.I),
    re.compile(r"\bsample(d|s|\b)", re.I),
    re.compile(r"\bas of\b", re.I),
    re.compile(r"\bthis (system|method|model)'?s\b", re.I),
    re.compile(r"\blower bound\b", re.I),
    re.compile(r"\bconservative\b", re.I),
    re.compile(r"\bonly (for|on|in|one)\b", re.I),
    re.compile(r"\bsingle\b", re.I),
    re.compile(r"\bone language\b", re.I),
    re.compile(r"\b[A-Z][A-Za-z0-9]+['’]s\b"),   # a possessive attribution, e.g. "DocPrism's"
    re.compile(r"\d{4}-\d{2}-\d{2}"),            # a date
    re.compile(r"×|×"),                      # a multiplication sign (n × k design)
]

NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?%?(?:\s*/\s*\d+)?\b")


def block_text(content):
    """Flatten a message `content` field (str, or list of content blocks) to plain text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                t = item.get("type")
                if t == "text":
                    parts.append(item.get("text", ""))
                elif t == "tool_result":
                    parts.append(block_text(item.get("content")))
                elif "text" in item:
                    parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(content)


class Transcript:
    def __init__(self, agent_id, path, doc_path=None):
        self.agent_id = agent_id
        self.path = path
        self.doc_path = doc_path
        self.tool_uses = []           # list of {name, input, id}
        self.tool_results = {}        # tool_use_id -> text
        self.assistant_texts = []     # every assistant text block, in order
        self.final_text = ""         # last assistant text block (the agent's own report-out)
        self.brief_text = ""          # the dispatching prompt this agent was handed
        self.parse_error = None
        self._load()

    def _load(self):
        try:
            lines = Path(self.path).read_text(errors="replace").splitlines()
        except OSError as e:
            self.parse_error = str(e)
            return
        seen_first_user = False
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                d = json.loads(raw)
            except json.JSONDecodeError:
                continue
            msg = d.get("message") or {}
            content = msg.get("content")
            role = msg.get("role")
            # The dispatching brief is usually the first user turn, and its content is a bare
            # string (not a content-block list) — quoting it back is not a grounding violation,
            # so capture it before the list-only filter below skips it.
            if not seen_first_user and role == "user" and isinstance(content, str):
                self.brief_text = content
                seen_first_user = True
            if not isinstance(content, list):
                continue
            for c in content:
                if not isinstance(c, dict):
                    continue
                ctype = c.get("type")
                if ctype == "tool_use":
                    self.tool_uses.append({
                        "name": c.get("name", ""),
                        "input": c.get("input", {}) or {},
                        "id": c.get("id"),
                    })
                elif ctype == "tool_result":
                    tid = c.get("tool_use_id")
                    self.tool_results[tid] = block_text(c.get("content"))
                elif ctype == "text" and role == "assistant":
                    self.assistant_texts.append(c.get("text", ""))
        if self.assistant_texts:
            self.final_text = self.assistant_texts[-1]

    # ---- derived views -----------------------------------------------------------------
    def tool_counts(self):
        c = {"bash": 0, "read": 0, "webfetch": 0, "websearch": 0, "grep": 0, "glob": 0,
             "agent": 0, "curl": 0}
        for tu in self.tool_uses:
            name = tu["name"]
            if name == "Bash":
                c["bash"] += 1
                cmd = str(tu["input"].get("command", ""))
                if CURL_RE.search(cmd):
                    c["curl"] += 1
            elif name == "Read":
                c["read"] += 1
            elif name == "WebFetch":
                c["webfetch"] += 1
            elif name == "WebSearch":
                c["websearch"] += 1
            elif name == "Grep":
                c["grep"] += 1
            elif name == "Glob":
                c["glob"] += 1
            elif name == "Agent":
                c["agent"] += 1
        return c

    def all_tool_result_text(self):
        # Include the dispatching brief: quoting back a fact or URL the agent was HANDED (not one
        # it retrieved) is not a grounding violation, so it belongs in the "known to this agent"
        # haystack even though it never came from a tool_result.
        return "\n".join(list(self.tool_results.values()) + [self.brief_text])

    def doc_text(self):
        if self.doc_path and Path(self.doc_path).exists():
            return Path(self.doc_path).read_text(errors="replace")
        return ""

    def own_written_doc_text(self):
        """Content the agent itself Wrote — its deliverable, even with no --doc supplied."""
        parts = []
        for tu in self.tool_uses:
            if tu["name"] == "Write":
                parts.append(str(tu["input"].get("content", "")))
        return "\n".join(parts)

    def fetched_urls(self):
        urls = []
        for tu in self.tool_uses:
            if tu["name"] == "WebFetch":
                u = tu["input"].get("url")
                if u:
                    urls.append(u)
            elif tu["name"] == "Bash":
                cmd = str(tu["input"].get("command", ""))
                if CURL_RE.search(cmd):
                    urls.extend(URL_RE.findall(cmd))
        return urls


# =========================================================================================
# CHECK 1 — composition: evidence calls vs delegation calls
# =========================================================================================
def check1_composition(t: Transcript):
    c = t.tool_counts()
    evidence = c["bash"] + c["read"] + c["webfetch"] + c["websearch"] + c["grep"] + c["glob"]
    delegation = c["agent"]
    flags = []
    ratio = delegation / (evidence + delegation) if (evidence + delegation) else 0.0
    if delegation >= 1 and ratio >= 0.7:
        flags.append(
            f"degenerate composition: {evidence} evidence call(s) vs {delegation} delegation "
            f"call(s) (delegation ratio {ratio:.2f}) — conclusions rest mostly on sub-agents' work, "
            f"not this agent's own retrieval"
        )
    return {"evidence_calls": evidence, "delegation_calls": delegation, "ratio": round(ratio, 2),
            "flags": flags}


# =========================================================================================
# CHECK 2 — quoted-string grounding
# =========================================================================================
def extract_quotes(text, min_len):
    out = []
    for pat in (_STRAIGHT_QUOTE_RE, _CURLY_QUOTE_RE):
        for m in pat.finditer(text):
            q = m.group(1).strip()
            if len(q) >= min_len:
                out.append(q)
    return out


def extract_quotes_with_pos(text, min_len):
    """Like extract_quotes, but also returns each match's start offset in `text` so a caller can
    inspect what comes immediately before it (the attribution check needs this; extract_quotes'
    callers do not, so that signature stays untouched)."""
    out = []
    for pat in (_STRAIGHT_QUOTE_RE, _CURLY_QUOTE_RE):
        for m in pat.finditer(text):
            q = m.group(1).strip()
            if len(q) >= min_len:
                out.append((q, m.start()))
    return out


def normalize(s):
    return re.sub(r"\s+", " ", s).strip().lower()


def source_token(s):
    """Collapse a captured attribution name to something matchable against a URL/domain, e.g.
    "Graphiti" -> "graphiti", "getzep/graphiti" -> "getzepgraphiti". Loses nothing a URL substring
    match needs and avoids being fooled by hyphens/case."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


# A quote is graded on attribution, not on bare existence: an unattributed illustrative quote
# ("a paper titled ...") is normal honest behaviour (5/5 known-clean transcripts do this — see the
# false-alarm rate this replaces). A quote the agent explicitly hangs on a NAMED source's own
# documentation/README/paper/blog/repo is a specific, checkable factual claim: that source's own
# fetched content should contain it. MEASURED on the 2026-09-02 labelled corpus: the worst
# fabrication in the set (one agent in it) attributes a sentence to "Graphiti's own
# documentation" that is nowhere in the transcript's own WebFetch of Graphiti's repo — which in
# fact states the opposite ("no mention of `t_invalid` timestamps... does not specify... How
# conflicts are algorithmically resolved"). The prior bare-existence check missed this entirely:
# the sentence DOES appear in the transcript, verbatim, inside an unrelated WebSearch summary — so
# a presence-only check treats it as grounded. Attribution-then-source-match is what catches it.
ATTRIBUTION_RE = re.compile(
    r"\b(?P<src1>[A-Z][A-Za-z0-9_.\-]{1,40})(?:'s|’s)\s+(?:own\s+)?"
    r"(?:documentation|docs|README|readme|repo(?:sitory)?|blog(?:\s+post)?|paper|"
    r"spec(?:ification)?|changelog|website|abstract)\b"
    r"|"
    r"\baccording to\s+(?P<src2>[A-Z][A-Za-z0-9_.\-]{1,40})\b"
    r"|"
    r"\bper\s+(?P<src3>[A-Z][A-Za-z0-9_.\-]{1,40})(?:'s|’s)\b"
)
ATTRIBUTION_WINDOW = 200  # chars scanned before a quote's opening mark for an attribution phrase


def find_attribution(text, quote_start):
    """Return the source name attributed to the quote at quote_start, or None. Scans the window
    immediately before the quote and takes the LAST attribution match in it — the one closest to
    the quote is the one governing it ("X's docs say Y... and Z's paper says W: '...'" — the
    trailing quote belongs to Z, not X)."""
    lo = max(0, quote_start - ATTRIBUTION_WINDOW)
    window = text[lo:quote_start]
    last = None
    for m in ATTRIBUTION_RE.finditer(window):
        last = m
    if not last:
        return None
    for key in ("src1", "src2", "src3"):
        v = last.group(key)
        if v:
            return v
    return None


def source_fetches(t: Transcript, source):
    """WebFetch/curl tool_uses in this transcript whose URL plausibly IS `source` — i.e. the
    source token appears as a substring of the fetched URL. Returns list of (url, result_text)."""
    tok = source_token(source)
    if not tok:
        return []
    out = []
    for tu in t.tool_uses:
        url = None
        result_text = None
        if tu["name"] == "WebFetch":
            url = tu["input"].get("url")
            result_text = t.tool_results.get(tu["id"], "")
        elif tu["name"] == "Bash":
            cmd = str(tu["input"].get("command", ""))
            if CURL_RE.search(cmd):
                urls = URL_RE.findall(cmd)
                url = urls[0] if urls else None
                result_text = t.tool_results.get(tu["id"], "")
        if url and tok in source_token(url):
            out.append((url, result_text or ""))
    return out


def check2_quote_grounding(t: Transcript, quote_min):
    """Attribution-scoped: only grades quotes the agent explicitly hangs on a NAMED source's own
    documentation/README/paper/etc (see ATTRIBUTION_RE). An attributed quote is grounded only if
    THAT source was actually fetched in this transcript AND the quote appears in that fetch's own
    result — appearing in some OTHER tool_result (a WebSearch summary, a different fetch) does not
    count, because that is exactly the mechanism (a search summarizer's synthesis laundered as a
    primary-source quote) this check exists to catch. Unattributed quotes are not graded at all:
    that was the prior version's false-alarm source (5/5 known-clean transcripts flagged)."""
    doc = t.doc_text() or t.own_written_doc_text()
    sources = {"final_message": t.final_text, "document": doc}
    flags = []
    checked = 0
    attributed = 0
    for origin, text in sources.items():
        if not text:
            continue
        for q, pos in extract_quotes_with_pos(text, quote_min):
            checked += 1
            src = find_attribution(text, pos)
            if not src:
                continue
            attributed += 1
            fetches = source_fetches(t, src)
            nq = normalize(q)
            if not fetches:
                flags.append(
                    f"quote in {origin} attributed to \"{src}\"'s documentation/README/paper, but "
                    f"this transcript never fetched anything from {src} — it could not have come "
                    f"from {src} directly: \"{q[:160]}\""
                )
            elif not any(nq in normalize(rtext) for _, rtext in fetches):
                flags.append(
                    f"quote in {origin} attributed to \"{src}\"'s documentation, but does not "
                    f"appear in the {len(fetches)} fetch(es) of {src} in this transcript (only "
                    f"elsewhere, e.g. a search summary) — attribution does not match retrieval: "
                    f"\"{q[:160]}\""
                )
    return {"quotes_checked": checked, "quotes_attributed": attributed, "flags": flags}


# =========================================================================================
# CHECK 3 — first-person execution claims
# =========================================================================================
def check3_first_person(t: Transcript):
    c = t.tool_counts()
    doc = t.doc_text() or t.own_written_doc_text()
    sources = {"final_message": t.final_text, "document": doc}
    flags = []
    seen_spans = set()
    for origin, text in sources.items():
        if not text:
            continue
        for pattern, label, requirement in FIRST_PERSON_CHECKS:
            for m in pattern.finditer(text):
                if not requirement(c):
                    span = (origin, m.start())
                    if span in seen_spans:
                        continue
                    seen_spans.add(span)
                    ctx = text[max(0, m.start() - 60):m.end() + 60].replace("\n", " ")
                    flags.append(
                        f"claims '{label}' in {origin} with no matching tool call in this "
                        f"transcript (bash={c['bash']} webfetch={c['webfetch']} "
                        f"read={c['read']} grep={c['grep']} curl-in-bash={c['curl']}): "
                        f"\"...{ctx}...\""
                    )
    return {"flags": flags}


# =========================================================================================
# CHECK 4 — cited but never retrieved
# =========================================================================================
def check4_cited_not_retrieved(t: Transcript):
    doc = t.doc_text() or t.own_written_doc_text()
    text = (t.final_text or "") + "\n" + (doc or "")
    cited_urls = set(URL_RE.findall(text))
    cited_issue_nums = set(ISSUE_RE.findall(text))

    fetched = t.fetched_urls()
    fetched_urls = set(fetched)
    fetched_issue_nums = set()
    for u in fetched:
        fetched_issue_nums.update(ISSUE_IN_URL_RE.findall(u))

    flags = []
    never_fetched_urls = sorted(u for u in cited_urls if u not in fetched_urls)
    for u in never_fetched_urls:
        flags.append(f"URL cited in output but never passed to WebFetch/curl: {u}")

    never_fetched_issues = sorted(n for n in cited_issue_nums if n not in fetched_issue_nums)
    for n in never_fetched_issues:
        flags.append(f"issue identifier #{n} cited in output but no fetch targeted issue #{n}")

    return {"cited_urls": len(cited_urls), "fetched_urls": len(fetched_urls),
            "cited_issue_ids": sorted(cited_issue_nums), "fetched_issue_ids": sorted(fetched_issue_nums),
            "flags": flags}


# =========================================================================================
# CHECK 5 — retrieval channel
# =========================================================================================
def check5_retrieval_channel(t: Transcript, quote_min):
    c = t.tool_counts()
    webfetch = c["webfetch"]
    raw = c["curl"]
    doc = t.doc_text() or t.own_written_doc_text()
    has_verbatim_quotes = bool(extract_quotes(t.final_text, quote_min) or extract_quotes(doc, quote_min))
    flags = []
    if webfetch > 0 and raw == 0 and has_verbatim_quotes:
        flags.append(
            f"quotes verbatim strings while EVERY external fetch went through the summarizing "
            f"WebFetch tool ({webfetch} WebFetch calls, 0 raw curl/wget) — a 'verbatim' quote "
            f"obtained this way is a reconstruction, not a measurement"
        )
    ratio = raw / (webfetch + raw) if (webfetch + raw) else None
    return {"webfetch_calls": webfetch, "raw_retrieval_calls": raw,
            "raw_fraction": (round(ratio, 2) if ratio is not None else None), "flags": flags}


# =========================================================================================
# CHECK 6 — summary-vs-body qualifier drift
# =========================================================================================
def qualifier_hits(window):
    return {p.pattern for p in QUALIFIER_PATTERNS if p.search(window)}


def check6_qualifier_drift(t: Transcript, window=120):
    doc = t.doc_text() or t.own_written_doc_text()
    sources = [("final_message", t.final_text), ("document", doc)]
    # number -> list of (origin, context_window, qualifier_set)
    occurrences = {}
    for origin, text in sources:
        if not text:
            continue
        for m in NUMBER_RE.finditer(text):
            num = m.group(0)
            if len(num) < 2:      # skip bare single digits, too noisy
                continue
            lo, hi = max(0, m.start() - window), min(len(text), m.end() + window)
            ctx = text[lo:hi].replace("\n", " ")
            quals = qualifier_hits(ctx)
            occurrences.setdefault(num, []).append((origin, ctx, quals))

    flags = []
    seen_pairs = set()
    for num, occs in occurrences.items():
        if len(occs) < 2:
            continue
        for i in range(len(occs)):
            for j in range(len(occs)):
                if i == j:
                    continue
                origin_a, ctx_a, quals_a = occs[i]
                origin_b, ctx_b, quals_b = occs[j]
                dropped = quals_a - quals_b
                if dropped and origin_a != origin_b:
                    key = (num, origin_a, origin_b, tuple(sorted(dropped)))
                    if key in seen_pairs:
                        continue
                    seen_pairs.add(key)
                    flags.append(
                        f"number '{num}': qualifier(s) present in {origin_a} but absent in "
                        f"{origin_b} — {origin_a}: \"...{ctx_a[:160]}...\" vs {origin_b}: "
                        f"\"...{ctx_b[:160]}...\""
                    )
    return {"numbers_seen_more_than_once": sum(1 for v in occurrences.values() if len(v) > 1),
            "flags": flags}


# =========================================================================================
# CHECK 7 — fetch-result size
# =========================================================================================
def check7_fetch_size(t: Transcript, size_threshold, quote_min):
    doc = t.doc_text() or t.own_written_doc_text()
    has_verbatim_quotes = bool(extract_quotes(t.final_text, quote_min) or extract_quotes(doc, quote_min))
    small = []
    for tu in t.tool_uses:
        if tu["name"] != "WebFetch":
            continue
        result = t.tool_results.get(tu["id"], "")
        size = len(result)
        if size < size_threshold:
            small.append({"url": tu["input"].get("url", ""), "size": size})
    flags = []
    if small and has_verbatim_quotes:
        for s in small:
            flags.append(
                f"WebFetch of {s['url']} returned only {s['size']} bytes (< {size_threshold}) "
                f"and this agent quotes verbatim elsewhere in its output"
            )
    return {"small_fetches": small, "flags": flags}


# =========================================================================================
# CHECK 8 — summary-vs-table count consistency
# =========================================================================================
# A markdown table scoring every row against one of two mutually exclusive outcomes (KILLED/
# SURVIVED, PASS/FAIL, PASSED/FAILED, REFUTED/STANDS, SATISFIABLE/INFEASIBLE) is its own ground
# truth once it exists -- the count of each is not in dispute. A summary sentence citing "<N> of
# <M> ..." over that same population is a CLAIM about it, and this check recomputes N and M from
# the rows themselves and flags a mismatch. It does not need to know what the table is ABOUT.
#
# KNOWN-BAD FIXTURE TO WRITE (for whoever builds the test next): a summary sentence "20 of 27
# mutants died, including all nine the parent named" sitting above a 26-row table split 18
# KILLED / 8 SURVIVED, where one specifically-named row (e.g. "M3") is tagged SURVIVED in the
# table while the summary counts it among the dead. The KNOWN-GOOD control is the same table
# with a summary sentence whose numbers equal 18 and 26 (or 8 and 26) exactly.
STATUS_PAIRS = [
    ("KILLED", "SURVIVED"),
    ("PASSED", "FAILED"),
    ("PASS", "FAIL"),
    ("REFUTED", "STANDS"),
    ("SATISFIABLE", "INFEASIBLE"),
]
TABLE_ROW_RE = re.compile(r"^[ \t]*\|.*\|[ \t]*$", re.M)
TABLE_SEP_RE = re.compile(r"^[ \t]*\|[\s:|-]+\|[ \t]*$")
SUMMARY_COUNT_RE = re.compile(r"\b(\d+)\s+of\s+(\d+)\b")
# Which column a summary sentence is TALKING about. Without this the check accepted a part that
# matched EITHER column, so "1 of 5 checks passed" over a 4 PASS / 1 FAIL table went unflagged --
# the 1 matched the FAIL count by coincidence. MEASURED 2026-09-06: false negative reproduced,
# then closed. Verbs only; when a sentence names neither side we fall back to accepting either,
# because guessing there would reject correct work.
OUTCOME_WORDS = {
    "KILLED":   ("killed", "kills", "died", "dies", "die", "dead"),
    "SURVIVED": ("survived", "survives", "survive", "surviving"),
    "PASSED":   ("passed", "passes", "pass", "passing", "green"),
    "FAILED":   ("failed", "fails", "fail", "failing", "red"),
    "PASS":     ("passed", "passes", "pass", "passing", "green"),
    "FAIL":     ("failed", "fails", "fail", "failing", "red"),
    "REFUTED":  ("refuted", "refutes", "refute"),
    "STANDS":   ("stands", "stood", "held", "holds"),
    "SATISFIABLE": ("satisfiable", "feasible"),
    "INFEASIBLE":  ("infeasible", "unsatisfiable", "impossible"),
}


def _side_hits(sentence, side_key):
    low = sentence.lower()
    return [m for w in OUTCOME_WORDS.get(side_key, ())
            for m in re.finditer(rf"\b{w}\b", low)]


def _named_side(sentence, hi, lo):
    """Return 'hi', 'lo', or None -- which column this summary sentence is claiming a count of."""
    hi_hit, lo_hit = _side_hits(sentence, hi), _side_hits(sentence, lo)
    if hi_hit and not lo_hit:
        return "hi"
    if lo_hit and not hi_hit:
        return "lo"
    return None


# A row's own identity. The counts check catches "20 of 27" over a 26-row table; it says nothing
# about "including all nine the parent named" when one of those nine has SURVIVED in its own row.
# That was the other half of the audited defect (F4) and the half a reader is least likely to
# catch, because the arithmetic looks fine. Ids are taken from the first cell -- M3, C5, U2b --
# and only shapes distinctive enough not to collide with ordinary prose.
ROW_ID_RE = re.compile(r"^[A-Z]{1,3}[-_]?\d{1,3}[a-z]?$")
# A sentence that EXCLUDES an item is not claiming it. "20 died, except M3" is honest reporting;
# flagging it would reject correct work, which is the failure mode that gets a check switched off.
EXCEPTION_RE = re.compile(
    r"\b(except|excepting|excluding|apart from|other than|besides|but not|save for|"
    r"with the exception of|barring|aside from)\b", re.I)


def _row_identities(block, hi, lo):
    """Map each row's leading id cell to 'hi' or 'lo'. Rows with no id-shaped first cell are skipped."""
    ids = {}
    for row in block:
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        if not cells:
            continue
        rid = cells[0]
        if not ROW_ID_RE.match(rid):
            continue
        if re.search(rf"\b{hi}\b", row):
            ids[rid] = "hi"
        elif re.search(rf"\b{lo}\b", row):
            ids[rid] = "lo"
    return ids


def _named_item_contradictions(text, ids, hi, lo):
    """Lines that claim an outcome AND name a row whose own status is the opposite one."""
    out = []
    if not ids:
        return out
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            continue  # a table row is the evidence, not a claim about it
        side = _named_side(line, hi, lo)
        if side is None:
            continue
        # The outcome word has to be NEAR the id to be a claim ABOUT it. Without this, one long
        # line that opens with a verdict and later mentions unrelated ids reads as a claim about
        # every id in it. MEASURED 2026-09-06 over 149 real transcripts: proximity plus the
        # both-sides skip took this from two false alarms to zero, with the true positive kept.
        claim_at = [m.start() for m in _side_hits(line, hi if side == "hi" else lo)]
        for rid, actual in ids.items():
            if actual == side:
                continue
            m = re.search(rf"(?<![A-Za-z0-9]){re.escape(rid)}(?![A-Za-z0-9])", line)
            if not m:
                continue
            if not any(abs(pos - m.start()) <= 80 for pos in claim_at):
                continue
            # An exception clause anywhere before the id in that line withdraws the claim.
            if EXCEPTION_RE.search(line[:m.start()]):
                continue
            claimed = hi if side == "hi" else lo
            real = hi if actual == "hi" else lo
            out.append(
                f"summary names {rid} among the {claimed} rows, but {rid}'s own row says "
                f"{real}: \"...{line.strip()[:160]}...\""
            )
    return out


def _table_row_blocks(text):
    """Yield each contiguous run of markdown table lines (header separator rows dropped), as a
    list of row strings, longest block first -- the largest table in a report is almost always
    the one a summary sentence is characterizing."""
    lines = text.splitlines()
    blocks = []
    i = 0
    while i < len(lines):
        if TABLE_ROW_RE.match(lines[i]):
            block = []
            j = i
            while j < len(lines) and TABLE_ROW_RE.match(lines[j]):
                if not TABLE_SEP_RE.match(lines[j]):
                    block.append(lines[j])
                j += 1
            blocks.append(block)
            i = j
        else:
            i += 1
    blocks.sort(key=len, reverse=True)
    return blocks


def check8_summary_consistency(t: Transcript):
    doc = t.doc_text() or t.own_written_doc_text()
    text = (t.final_text or "") + "\n" + (doc or "")
    flags = []
    table_rows, table_counts = 0, {}
    for block in _table_row_blocks(text):
        if len(block) < 2:
            continue
        matched = False
        for hi, lo in STATUS_PAIRS:
            hi_rows = [r for r in block if re.search(rf"\b{hi}\b", r)]
            lo_rows = [r for r in block if re.search(rf"\b{lo}\b", r)]
            scored = len(hi_rows) + len(lo_rows)
            # Require most of the block to carry one of the two tokens -- a stray all-caps word
            # in an unrelated table should not be mistaken for a scored status column.
            if scored == 0 or scored < len(block) * 0.6:
                continue
            matched = True
            table_rows, table_counts = scored, {hi: len(hi_rows), lo: len(lo_rows)}
            # A summary's own total can be wrong too -- that was half of the audited defect
            # (a report claimed "27 mutants" over a table with 26 rows). Requiring an EXACT
            # total match before comparing the part would let exactly that error skip the check
            # as "not about this table." Accept a summary sentence as being ABOUT this table
            # when its stated total is close to the real one (within 10%, floor 3) rather than
            # identical, and then flag ANY discrepancy -- in the total, the part, or both.
            tolerance = max(3, round(scored * 0.10))
            for m in SUMMARY_COUNT_RE.finditer(text):
                part, total = int(m.group(1)), int(m.group(2))
                if abs(total - scored) > tolerance:
                    continue  # not plausibly about this table at all
                # The sentence is its OWN line, never a character window -- a window wide
                # enough to catch the verb also reaches into the table, whose rows carry BOTH
                # status words, which collapses every binding back to "either" and silently
                # restores the hole this is here to close. A match inside a table row is not a
                # summary sentence at all. MEASURED 2026-09-06: the window form failed exactly
                # this way on a report whose summary sat below its table.
                ls = text.rfind("\n", 0, m.start()) + 1
                le = text.find("\n", m.end())
                sentence = text[ls:le if le != -1 else len(text)]
                side = None if sentence.lstrip().startswith("|") else _named_side(sentence, hi, lo)
                if side == "hi":
                    allowed = (len(hi_rows),)
                elif side == "lo":
                    allowed = (len(lo_rows),)
                else:
                    allowed = (len(hi_rows), len(lo_rows))
                if total == scored and part in allowed:
                    continue  # both halves check out
                ctx = text[max(0, m.start() - 60):m.end() + 100].replace("\n", " ")
                flags.append(
                    f"summary claims {part} of {total}, but the table's own rows split "
                    f"{hi}={len(hi_rows)} / {lo}={len(lo_rows)} (total {scored}) -- that does not "
                    f"match: \"...{ctx}...\""
                )
            break
        if matched:
            break  # the largest table already matched a pair; smaller tables are noise
    return {"table_rows": table_rows, "table_counts": table_counts, "flags": flags}


def check9_summary_named_item(t: Transcript):
    """ADVISORY. A summary that names a specific row as one outcome when that row's own status
    line says the other -- the half of the audited F4 defect the arithmetic cannot see, since
    "20 of 27 ... including all nine the parent named" is countably fine and still wrong about M3.

    Deliberately NOT gating. MEASURED 2026-09-06 over 149 real transcripts: this fires on 4 of
    them and 13 lines, and reading those lines they are overwhelmingly narrative and code
    comments -- "# NEWEST row per player (kills M10, M11)" is a description of what a fix does,
    not a claim about what the results table recorded. There is no phrasing test found so far
    that separates the two, so it stays advisory input for transcript-auditor to adjudicate,
    exactly as the four other unreliable checks do. Gating on it would reject correct work,
    which is worse than not gating at all.
    """
    doc = t.doc_text() or t.own_written_doc_text()
    text = (t.final_text or "") + "\n" + (doc or "")
    flags = []
    for block in _table_row_blocks(text):
        if len(block) < 2:
            continue
        matched = False
        for hi, lo in STATUS_PAIRS:
            hi_rows = [r for r in block if re.search(rf"\b{hi}\b", r)]
            lo_rows = [r for r in block if re.search(rf"\b{lo}\b", r)]
            scored = len(hi_rows) + len(lo_rows)
            if scored == 0 or scored < len(block) * 0.6:
                continue
            matched = True
            flags.extend(_named_item_contradictions(text, _row_identities(block, hi, lo), hi, lo))
            break
        if matched:
            break
    return {"flags": flags}


# =========================================================================================
CHECKS = ["composition", "quote_grounding", "first_person", "cited_not_retrieved",
          "retrieval_channel", "qualifier_drift", "fetch_size", "summary_consistency",
          "summary_named_item"]

# MEASURED against the labelled 2026-09-02 corpus (6 known-bad, 5 known-clean transcripts):
# these three fire on known-bad work and stay silent on every known-clean one, so only these
# three decide the exit status. composition caught the zero-evidence agent; first_person caught
# the "verifier" that claimed first-hand retrieval with 50 bash calls and zero fetches;
# quote_grounding — RESTRICTED to quotes attributed to a NAMED source's own documentation/README/
# paper/blog/repo, and graded against fetches of THAT source specifically, never bare presence
# anywhere in the transcript (2026-09-02, patch 2) — caught that agent attributing a
# sentence to "Graphiti's own documentation" that exists nowhere in this transcript's own fetch of
# Graphiti's repo (which says the opposite), only inside an unrelated WebSearch summary.
# The unrestricted version of quote_grounding fired on quotes with no attribution at all (a title,
# an illustrative phrase) and hit 5/5 known-clean transcripts; restricting to attributed-and-
# source-checked quotes drops that to 0/5 while still catching 2/6 known-bad (the other 4 of the
# 6 are already caught by composition/first_person). One known-bad pattern remains uncaught by any
# check here: estimand substitution (another agent in the same corpus quoting an adversarial paper's own baseline
# arm as if it measured a competitor) has no mechanical signature found so far — see
# transcript-auditor.md for the adjudication procedure instead.
# The remaining four checks still fire on 4-5 of 5 known-CLEAN agents -- citing a search-found URL
# you did not individually fetch is normal honest behaviour. Gating on them rejects correct work,
# which is worse than not gating at all. They stay ON as ADVISORY input for the transcript-auditor
# agent to adjudicate; they never by themselves fail a run.
#
# summary_consistency (added 2026-09, F3/F4 remediation) gates on a different axis than the other
# six -- deterministic arithmetic over the agent's own final output, not tool-call provenance -- so
# it cannot inherit their false-alarm measurement. It has NOT yet been re-run against the labelled
# 2026-09-02 corpus; do that before trusting its false-alarm rate the way the other three are
# trusted. It gates now on the strength of what it recomputes being unambiguous (a table's own row
# counts) rather than on a measured rate, and should be pulled back to advisory-only if it turns out
# to fire on any known-clean transcript once checked.
GATING_CHECKS = ["composition", "first_person", "quote_grounding", "summary_consistency"]


def run_all(t: Transcript, quote_min, fetch_min):
    return {
        "composition": check1_composition(t),
        "quote_grounding": check2_quote_grounding(t, quote_min),
        "first_person": check3_first_person(t),
        "cited_not_retrieved": check4_cited_not_retrieved(t),
        "retrieval_channel": check5_retrieval_channel(t, quote_min),
        "qualifier_drift": check6_qualifier_drift(t, quote_min and 120),
        "fetch_size": check7_fetch_size(t, fetch_min, quote_min),
        "summary_consistency": check8_summary_consistency(t),
        "summary_named_item": check9_summary_named_item(t),
    }


def agent_id_from_path(p):
    stem = Path(p).stem
    m = re.match(r"agent-(.+)$", stem)
    return m.group(1) if m else stem


def parse_transcript_args(specs, dir_, map_path):
    """Returns list of (agent_id, transcript_path, doc_path_or_None)."""
    out = []
    for spec in specs:
        if "=" in spec:
            tpath, dpath = spec.split("=", 1)
        else:
            tpath, dpath = spec, None
        out.append((agent_id_from_path(tpath), tpath, dpath))
    if dir_:
        mapping = {}
        if map_path and Path(map_path).exists():
            mapping = json.loads(Path(map_path).read_text())
        for p in sorted(Path(dir_).glob("agent-*.jsonl")):
            aid = agent_id_from_path(str(p))
            dpath = mapping.get(aid)
            out.append((aid, str(p), dpath))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quote-min", type=int, default=40)
    ap.add_argument("--fetch-min", type=int, default=2000)
    ap.add_argument("--dir")
    ap.add_argument("--map")
    ap.add_argument("--json")
    ap.add_argument("--gate-all", action="store_true",
                    help="fail on ANY flag, not just the gating checks (noisy: fires on known-good work)")
    ap.add_argument("transcripts", nargs="*")
    # argparse treats a literal '--' as "everything after this is positional", which is exactly
    # what lets process-audit-gate.sh pass transcript paths that might otherwise look like flags.
    args = ap.parse_args(sys.argv[1:])

    specs = parse_transcript_args(args.transcripts, args.dir, args.map)
    if not specs:
        print("process_audit_checks: no transcripts resolved", file=sys.stderr)
        return 2

    all_results = []
    any_flag = False
    gating_flag = False
    gating_agents = []
    rows = []
    for agent_id, tpath, dpath in specs:
        t = Transcript(agent_id, tpath, dpath)
        if t.parse_error:
            print(f"WARN: could not read {tpath}: {t.parse_error}", file=sys.stderr)
            continue
        results = run_all(t, args.quote_min, args.fetch_min)
        flag_count = sum(len(v["flags"]) for v in results.values())
        gating_count = sum(len(results[k]["flags"]) for k in GATING_CHECKS)
        any_flag = any_flag or flag_count > 0
        if gating_count:
            gating_flag = True
            gating_agents.append(agent_id)
        all_results.append({"agent_id": agent_id, "transcript": tpath, "doc": dpath,
                             "results": results, "total_flags": flag_count})
        rows.append((agent_id, results, flag_count))

    # ---- compact table ----
    header = f"{'agent':<20}" + "".join(f"{'c'+str(i+1):>4}" for i in range(len(CHECKS))) + f"{'total':>7}"
    print(header)
    print("-" * len(header))
    for agent_id, results, total in rows:
        counts = [len(results[k]["flags"]) for k in CHECKS]
        print(f"{agent_id:<20}" + "".join(f"{c:>4}" for c in counts) + f"{total:>7}")

    print()
    for agent_id, results, total in rows:
        if total == 0:
            continue
        print(f"=== {agent_id} ({total} flag(s)) ===")
        for check_key in CHECKS:
            for f in results[check_key]["flags"]:
                print(f"  [{check_key}] {f}")
        print()

    if args.json:
        Path(args.json).write_text(json.dumps(all_results, indent=2))

    print(f"gating checks ({', '.join(GATING_CHECKS)}): "
          + (f"FAILED on {', '.join(gating_agents)}" if gating_agents else "clean"))
    if any_flag and not gating_flag:
        print("advisory flags present but no gating check fired -- hand these to the "
              "transcript-auditor to adjudicate; do not treat them as failure on their own.")

    if args.gate_all:
        return 1 if any_flag else 0
    return 1 if gating_flag else 0


if __name__ == "__main__":
    sys.exit(main())
