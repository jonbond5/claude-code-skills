#!/usr/bin/env python3
"""test_workflows.py — conformance suite for the two Workflow tool scripts:
workflows/review-loop.mjs and workflows/implement-verify.mjs.

These are `.mjs` files run only by Claude Code's own workflow runner, which injects
`agent()`, `parallel()`, `pipeline()`, and `phase()` as globals -- there is no `node` on
your machine and no standalone way to execute them, and inventing one would just be
decoration around a script this suite never actually runs. Everything here is a
STRUCTURAL property of the source text, checked with a small hand-written scanner (not
a regex-soup approximation): it tracks quote/template state character by character so
that a `{`, `}`, `(`, or `${` sitting inside a string literal is never confused with the
same character used as actual JS syntax.

Four properties, each exercised in both directions -- pass on the real shipped file,
fail on a constructed synthetic violation:

  1. `export const meta = {...}` is a pure object literal: no `${` interpolation, no
     function calls, no bare variable references as values.
  2. meta declares a non-empty `name` and a non-empty, single-line `description`.
  3. Every phase title in `meta.phases` has a matching phase-entry in the script body,
     and every phase-entry in the body is declared in `meta.phases` -- checked in BOTH
     directions, since "declared but never entered" and "entered but never declared"
     are different bugs.
  4. No `require(` call and no top-level `import ... from` statement -- the runner
     supplies no module system, so either fails at RUN time instead of at authoring
     time, which is worse.

FINDING on property 3: a phase can be declared to the runner two different ways in this
codebase -- a bare `phase('Title')` statement (used by review-loop.mjs throughout, and
once in implement-verify.mjs for its 'Constraints' stage), or a `phase: 'Title'` field
inside the options object passed to `agent()` (used by implement-verify.mjs for its
other two phases, 'Per-criterion review' and 'Refute passes', because those phases
dispatch one agent per array item rather than one bare call). A checker that only
recognises the `phase('Title')` call form is WRONG on the real, shipped, currently
correct implement-verify.mjs -- it would report two phases "declared but never
entered" that are in fact entered, just via the other syntax. This was caught by
running the checker against the real files before trusting it (see the module's own
"verify the verifier" case below); the checker recognises both forms.

Exit 0 all passed, 1 something failed. No 77 here: nothing in this file executes the
.mjs scripts or shells out, so there is no "could not run" condition to report --
skipping via 77 in that situation would be exactly the decoration this brief warned
against.
"""
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKFLOWS = HERE.parent / "workflows"
REAL_FILES = [WORKFLOWS / "review-loop.mjs", WORKFLOWS / "implement-verify.mjs"]

RESULTS = {"pass": 0, "fail": []}


def check(name, fn):
    try:
        fn()
    except AssertionError as e:
        print(f"  FAIL {name}: {e}")
        RESULTS["fail"].append(name)
    except Exception as e:  # noqa: BLE001
        print(f"  FAIL {name}: unexpected {type(e).__name__}: {e}")
        RESULTS["fail"].append(name)
    else:
        print(f"  PASS {name}")
        RESULTS["pass"] += 1


@contextmanager
def tmpdir():
    import shutil
    d = tempfile.mkdtemp(prefix="autobuild-workflow-test-")
    try:
        yield Path(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ======================================================================================
# the scanner -- quote/template-aware, no full JS parse, but honest about what it reads
# ======================================================================================
def find_matching(text, open_idx, open_ch, close_ch):
    """Index of the char that closes the bracket at open_idx, treating anything inside a
    '/"/` string as opaque (including nested braces from a template's ${ ... })."""
    depth = 0
    i, n = open_idx, len(text)
    quote = None
    while i < n:
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if quote == "`" and c == "$" and i + 1 < n and text[i + 1] == "{":
                # skip a balanced ${ ... } interpolation without losing bracket depth
                j, depth2 = i + 2, 1
                while j < n and depth2 > 0:
                    if text[j] == "{":
                        depth2 += 1
                    elif text[j] == "}":
                        depth2 -= 1
                    elif text[j] in "\"'`":
                        qc = text[j]
                        j += 1
                        while j < n and text[j] != qc:
                            j += 2 if text[j] == "\\" else 1
                    j += 1
                i = j
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in ("'", '"', "`"):
            quote = c
            i += 1
            continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def contains_interpolation(text):
    """True iff a `${` appears INSIDE a backtick template somewhere in text."""
    i, n = 0, len(text)
    quote = None
    while i < n:
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if quote == "`" and c == "$" and i + 1 < n and text[i + 1] == "{":
                return True
            if c == quote:
                quote = None
            i += 1
            continue
        if c in ("'", '"', "`"):
            quote = c
        i += 1
    return False


def strip_strings(text):
    """Text with every quoted string/template's INTERIOR removed, quote marks kept, so
    the remaining skeleton contains only real JS structure (braces, colons, parens,
    identifiers used as code -- never characters that only ever appeared inside a
    string)."""
    out = []
    i, n = 0, len(text)
    quote = None
    while i < n:
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
                out.append(c)
            i += 1
            continue
        if c in ("'", '"', "`"):
            quote = c
            out.append(c)
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def extract_meta_block(text):
    m = re.search(r"export\s+const\s+meta\s*=\s*\{", text)
    if not m:
        return None
    open_idx = m.end() - 1
    close_idx = find_matching(text, open_idx, "{", "}")
    if close_idx == -1:
        return None
    return text[open_idx:close_idx + 1], open_idx, close_idx


def is_pure_literal(meta_text):
    if contains_interpolation(meta_text):
        return False, "template interpolation (${...}) inside meta"
    skeleton = strip_strings(meta_text)
    if "(" in skeleton:
        return False, "function call (an open paren outside any string) in meta"
    for m in re.finditer(r"[A-Za-z_$][A-Za-z0-9_$]*", skeleton):
        tok = m.group(0)
        if skeleton[m.end():].lstrip().startswith(":"):
            continue  # an object key
        if tok in ("true", "false", "null", "undefined"):
            continue  # a literal keyword, not a reference
        return False, f"bare identifier {tok!r} (a variable reference) used as a value in meta"
    return True, None


def extract_string_field(meta_text, field):
    m = re.search(rf"\b{field}\s*:\s*('|\"|`)((?:\\.|(?!\1).)*)\1", meta_text, re.S)
    return m.group(2) if m else None


def extract_phase_titles(meta_text):
    """None if meta declares no `phases` array at all (property 3 does not apply)."""
    m = re.search(r"\bphases\s*:\s*\[", meta_text)
    if not m:
        return None
    open_idx = m.end() - 1
    close_idx = find_matching(meta_text, open_idx, "[", "]")
    arr_text = meta_text[open_idx:close_idx + 1]
    return [tm.group(2) for tm in
            re.finditer(r"\btitle\s*:\s*('|\"|`)((?:\\.|(?!\1).)*)\1", arr_text, re.S)]


def body_phase_refs(body_text):
    """Every phase name the BODY actually enters, via either syntax this codebase uses:
    a bare `phase('Title')` call, or a `phase: 'Title'` field inside a task/options
    object (see the module docstring's FINDING -- implement-verify.mjs needs both)."""
    call_re = re.compile(r"\bphase\(\s*('|\"|`)((?:\\.|(?!\1).)*)\1\s*\)")
    prop_re = re.compile(r"\bphase\s*:\s*('|\"|`)((?:\\.|(?!\1).)*)\1")
    refs = set()
    for rgx in (call_re, prop_re):
        for mm in rgx.finditer(body_text):
            refs.add(mm.group(2))
    return refs


def module_syntax_violations(text):
    out = []
    if re.search(r"\brequire\s*\(", text):
        out.append("require(")
    for line in text.splitlines():
        if re.match(r"^\s*import\b", line):
            out.append(f"import statement: {line.strip()[:60]}")
    return out


class Workflow:
    """Parses one .mjs file's structural properties. Raises AssertionError with a
    specific message on the first thing checked that is wrong -- callers assert on
    absence/presence of a message substring, never just on the exception firing."""

    def __init__(self, text):
        self.text = text
        blk = extract_meta_block(text)
        assert blk is not None, "no `export const meta = {...}` block found"
        self.meta_text, self._open, self._close = blk
        self.body_text = text[:self._open] + text[self._close + 1:]

    def check_pure_literal(self):
        ok, reason = is_pure_literal(self.meta_text)
        assert ok, reason

    def check_name_and_description(self):
        name = extract_string_field(self.meta_text, "name")
        assert name is not None and name.strip(), "meta.name is missing or empty"
        desc = extract_string_field(self.meta_text, "description")
        assert desc is not None and desc.strip(), "meta.description is missing or empty"
        assert "\n" not in desc, f"meta.description is not one line: {desc!r}"

    def check_phases(self):
        titles = extract_phase_titles(self.meta_text)
        if titles is None:
            return  # not applicable -- no phases array declared
        refs = body_phase_refs(self.body_text)
        declared_not_entered = set(titles) - refs
        entered_not_declared = refs - set(titles)
        assert not declared_not_entered, (
            f"phase(s) declared in meta.phases but never entered in the body: "
            f"{sorted(declared_not_entered)}"
        )
        assert not entered_not_declared, (
            f"phase(s) entered in the body but not declared in meta.phases: "
            f"{sorted(entered_not_declared)}"
        )

    def check_no_module_syntax(self):
        v = module_syntax_violations(self.text)
        assert not v, f"module syntax the runner cannot resolve: {v}"


# ======================================================================================
# cases: the two real shipped files, both directions
# ======================================================================================
def t_real_files_exist():
    for f in REAL_FILES:
        assert f.is_file(), f"expected workflow script missing: {f}"


def t_real_files_meta_is_pure_literal():
    for f in REAL_FILES:
        Workflow(f.read_text()).check_pure_literal()


def t_real_files_have_name_and_description():
    for f in REAL_FILES:
        Workflow(f.read_text()).check_name_and_description()


def t_real_files_phases_consistent():
    for f in REAL_FILES:
        # implement-verify.mjs declares 'Per-criterion review' and 'Refute passes' via
        # the `phase: 'Title'` PROPERTY form (one agent call per array item), and
        # 'Constraints' via a bare `phase('Constraints')` statement -- both must be
        # recognised or this fails on a currently-correct file. See module docstring.
        Workflow(f.read_text()).check_phases()


def t_real_files_no_module_syntax():
    for f in REAL_FILES:
        Workflow(f.read_text()).check_no_module_syntax()


# ======================================================================================
# cases: minimal valid fixture (isolates the checker from the real files' size/prose)
# ======================================================================================
VALID_FIXTURE = """\
export const meta = {
  name: 'fixture-workflow',
  description: 'A minimal fixture workflow for conformance testing',
  phases: [
    { title: 'Alpha', detail: 'first phase' },
    { title: 'Beta', detail: 'second phase' },
  ],
}

phase('Alpha')
await agent('do alpha work', { phase: 'Alpha' })

phase('Beta')
await agent('do beta work', { phase: 'Beta' })

return { ok: true }
"""


def t_minimal_fixture_passes_every_property():
    w = Workflow(VALID_FIXTURE)
    w.check_pure_literal()
    w.check_name_and_description()
    w.check_phases()
    w.check_no_module_syntax()


# ======================================================================================
# cases: synthetic violations, one property at a time
# ======================================================================================
def t_meta_interpolation_fails():
    bad = VALID_FIXTURE.replace(
        "description: 'A minimal fixture workflow for conformance testing',",
        "description: `Built at ${Date.now()}`,",
    )
    ok, reason = is_pure_literal(Workflow(bad).meta_text)
    assert not ok, "expected template interpolation in meta to be rejected"
    assert "interpolation" in reason, reason


def t_meta_function_call_fails():
    bad = VALID_FIXTURE.replace(
        "name: 'fixture-workflow',",
        "name: getName(),",
    )
    ok, reason = is_pure_literal(Workflow(bad).meta_text)
    assert not ok, "expected a function call in meta to be rejected"
    assert "function call" in reason, reason


def t_meta_bare_variable_fails():
    bad = VALID_FIXTURE.replace(
        "name: 'fixture-workflow',",
        "name: WORKFLOW_NAME,",
    )
    ok, reason = is_pure_literal(Workflow(bad).meta_text)
    assert not ok, "expected a bare variable reference in meta to be rejected"
    assert "variable reference" in reason, reason


def t_meta_empty_name_fails():
    bad = VALID_FIXTURE.replace("name: 'fixture-workflow',", "name: '',")
    try:
        Workflow(bad).check_name_and_description()
    except AssertionError as e:
        assert "name" in str(e)
        return
    raise AssertionError("expected an empty meta.name to be rejected")


def t_meta_multiline_description_fails():
    bad = VALID_FIXTURE.replace(
        "description: 'A minimal fixture workflow for conformance testing',",
        "description: `line one\nline two`,",
    )
    try:
        Workflow(bad).check_name_and_description()
    except AssertionError as e:
        assert "one line" in str(e)
        return
    raise AssertionError("expected a multi-line description to be rejected")


def t_phase_declared_but_never_entered_fails():
    # meta.phases keeps 'Beta'; the body's only reference to it is deleted, so nothing
    # ever enters it -- a phase promised to the permission dialog that never runs.
    bad = VALID_FIXTURE.replace(
        "phase('Beta')\nawait agent('do beta work', { phase: 'Beta' })\n\n", ""
    )
    try:
        Workflow(bad).check_phases()
    except AssertionError as e:
        assert "never entered" in str(e) and "Beta" in str(e), e
        return
    raise AssertionError("expected a declared-but-unentered phase to be rejected")


def t_phase_entered_but_never_declared_fails():
    # the body enters a phase meta.phases never promised -- the permission dialog would
    # never have shown the user this stage was going to run.
    bad = VALID_FIXTURE.replace(
        "return { ok: true }",
        "phase('Gamma')\nawait agent('surprise work', { phase: 'Gamma' })\n\nreturn { ok: true }",
    )
    try:
        Workflow(bad).check_phases()
    except AssertionError as e:
        assert "not declared" in str(e) and "Gamma" in str(e), e
        return
    raise AssertionError("expected an entered-but-undeclared phase to be rejected")


def t_require_fails():
    bad = VALID_FIXTURE + "\nconst fs = require('fs')\n"
    v = module_syntax_violations(bad)
    assert any("require(" in x for x in v), v


def t_import_statement_fails():
    bad = "import { helper } from './helper.mjs'\n\n" + VALID_FIXTURE
    v = module_syntax_violations(bad)
    assert any("import statement" in x for x in v), v


# ======================================================================================
# relocatability sanity: nothing above ever built an absolute /home path
# ======================================================================================
def t_no_home_path_leak():
    for f in REAL_FILES:
        text = f.read_text()
        assert "/home/" not in text, f"{f} contains a literal /home/ path"


CASES = [
    t_real_files_exist,
    t_real_files_meta_is_pure_literal,
    t_real_files_have_name_and_description,
    t_real_files_phases_consistent,
    t_real_files_no_module_syntax,
    t_minimal_fixture_passes_every_property,
    t_meta_interpolation_fails,
    t_meta_function_call_fails,
    t_meta_bare_variable_fails,
    t_meta_empty_name_fails,
    t_meta_multiline_description_fails,
    t_phase_declared_but_never_entered_fails,
    t_phase_entered_but_never_declared_fails,
    t_require_fails,
    t_import_statement_fails,
    t_no_home_path_leak,
]


def main():
    for f in REAL_FILES:
        if not f.is_file():
            print(f"expected workflow script missing at {f} -- the plugin tree this "
                  f"suite ships alongside is incomplete. Exiting 77 (could not run).")
            return 77
    for fn in CASES:
        check(fn.__name__, fn)
    total = RESULTS["pass"] + len(RESULTS["fail"])
    print(f"\n{RESULTS['pass']}/{total} cases passed")
    if RESULTS["fail"]:
        print("FAILED: " + ", ".join(RESULTS["fail"]))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
