"""The TRUST TABLE: every field a ledger file can hold, who reads it, how it is re-derived (from git or from a re-run) and
what a one-field hand edit does. docs/trust.md is generated from it (`python3 tests/trust_table.py > docs/trust.md`);
tests/test_trust_fuzz.py walks the REAL files of eight ledger states and requires every leaf it finds to match a row here,
then applies one-field edits and asserts the role. Roles: "derived" = an edit goes red on check, the pytest check and a
fresh clone; "display-only" = an edit changes no status, brief or retirements output (and is listed as such here)."""
import re

ENTRY_WHY = ("entry seal + append-only committed history (`history_problems`): the committed versions of an entry file may "
             "only grow")
TOMB_WHY = ("a tombstone is WRITE-ONCE: the file must byte-equal the file as the commit that ADDED it recorded it; "
            "its bound entry must byte-equal the entry committed before it; the reproducer is re-run at the adding commit")

# (file kind, path pattern, role, read by, how it is re-derived, what a one-field hand edit does)
ROWS = [
    ("entry", "id", "derived", "everything", "must equal the file name; sealed", "red (malformed / seal)"),
    ("entry", "title", "derived", "status, brief, retirements", ENTRY_WHY, "red"),
    ("entry", "mechanism", "derived", "brief grouping", ENTRY_WHY, "red"),
    ("entry", "class", "derived", "brief", ENTRY_WHY, "red"),
    ("entry", "state", "derived", "status, brief, check", "re-derived from the history events; a mismatch is red", "red"),
    ("entry", "fix_commit", "derived", "check (regression window)", "must be a real commit and equal the `fixed` event's commit", "red"),
    ("entry", "close_reason", "derived", "retirements, claims", ENTRY_WHY, "red"),
    ("entry", "duplicate_of", "derived", "check, claims", "must name an existing entry or tombstone; sealed", "red"),
    ("entry", "seal", "derived", "check", "sha256 over the entry body, recomputed", "red"),
    ("entry", "reproducer.kind", "derived", "check, fix", "sealed + fingerprint", "red"),
    ("entry", "reproducer.target", "derived", "check, fix", "sealed; the target must exist and its source fingerprint match", "red"),
    ("entry", "reproducer.source", "derived", "check, tombstone re-run", "recomputed from the reproducer file; sealed", "red"),
    ("entry", "reproducer.fingerprint", "derived", "check", "recomputed from the reproducer source", "red"),
    ("entry", "reproducer.file_sha256", "derived", "check", "recomputed from the reproducer file", "red"),
    ("entry", "reproducer.conftests.*", "derived", "check", "recomputed from the conftest files above the reproducer", "red"),
    ("entry", "reproducer.recorded_commit", "derived", "check", "must be a real commit; sealed", "red"),
    ("entry", "reproducer.failure_signature", "derived", "check (open = fails THIS way)", "re-run: the failure must match", "red"),
    ("entry", "reproducer.fails_with", "derived", "check", "re-run; sealed", "red"),
    ("entry", "reproducer.versions[].*", "derived", "fix, check", "re-run against every recorded version; sealed", "red"),
    ("entry", "evidence.command", "derived", "history display", ENTRY_WHY, "red"),
    ("entry", "evidence.output", "derived", "history display", ENTRY_WHY, "red"),
    ("entry", "evidence.recorded_at", "derived", "history display", ENTRY_WHY, "red"),
    ("entry", "evidence.commit", "derived", "history display", ENTRY_WHY, "red"),
    ("entry", "history[].at", "derived", "history, ordering", ENTRY_WHY, "red"),
    ("entry", "history[].event", "derived", "state derivation", ENTRY_WHY, "red"),
    ("entry", "history[].from", "derived", "state derivation", ENTRY_WHY, "red"),
    ("entry", "history[].to", "derived", "state derivation", ENTRY_WHY, "red"),
    ("entry", "history[].commit", "derived", "fix window, history", "must be a real commit; " + ENTRY_WHY, "red"),
    ("entry", "history[].reason", "derived", "retirements, claims, history", ENTRY_WHY, "red"),
    ("entry", "history[].*", "derived", "state derivation / history", ENTRY_WHY, "red"),
    ("attestation", "id", "display-only", "check (finds the file by name)", "must equal the file name; an edit makes the attestation not match",
     "unchanged: the tombstone is then judged at its own adding commit, as before the attestation"),
    ("attestation", "tombstone_sha256", "display-only", "check", "must equal the sha256 of the tombstone file as it is; a mismatch "
     "means the attestation attests another tombstone and is IGNORED", "unchanged: judged at the tombstone's own adding commit"),
    ("attestation", "*", "display-only", "nothing derived", "`at`, `verdict`, `commit` are labels; an attestation grants no verdict, "
     "it only moves the commit the strict re-run is judged at", "unchanged"),
    ("tombstone", "*", "derived", "check, retirements, claims, restore", TOMB_WHY, "red (write-once)"),
]


def _rx(pattern):
    return re.compile("^" + re.escape(pattern).replace(r"\*", ".*").replace(r"\[\]", r"\[[0-9-]+\]") + "$")


def row_for(kind, path):
    """The table row for a concrete leaf path ('history[2].at', 'entry.state'); a tombstone's bound entry reuses the
    entry rows under its own `*` row. None = an undocumented field."""
    for r in ROWS:
        if r[0] == kind and _rx(r[1]).match(path):
            return r
    return None


def render():
    out = ["# Trust table", "",
           "The ledger trusts git history and re-runs; a field written into a ledger file is evidence to re-derive, never a fact.",
           "", "Generated from `tests/trust_table.py` (`python3 tests/trust_table.py > docs/trust.md`); "
           "`tests/test_trust_fuzz.py` applies one-field edits to every field of eight real ledger states.", "",
           "| file | field | role | read by | re-derived by | a one-field edit |", "|---|---|---|---|---|---|"]
    for k, p, role, who, how, eff in ROWS:
        out.append(f"| {k} | `{p}` | {role} | {who} | {how} | {eff} |")
    n_der = sum(1 for r in ROWS if r[2] == "derived")
    out += ["", f"{len(ROWS)} rows: {n_der} derived (an edit goes red), {len(ROWS) - n_der} display-only."]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(render(), end="")
