#!/usr/bin/env python3
"""PreToolUse hook: keep bug STATUS out of memory. Bug status lives in the ledger (.ledger/bugs/).

Judged tools (one script, dispatch on tool_name):
  Write / Edit / MultiEdit / NotebookEdit into a memory directory (path resolved against the event's cwd and
    through symlinks): the RESULTING file is compared with the current one. Blocked when an added line is a
    status claim by (1) the regex fast path, (2) the structural rule (it sits under a status heading, a status
    lead-in, or in a list of status items), or (3) the model classifier, which is shown the added lines TOGETHER
    WITH their heading path and preceding lines. Removing a stale claim is allowed.
  Bash: if the command references a memory location in ANY form (absolute, ~, relative to the cwd, after a `cd`,
    quoted, //, /./, globs, through symlinks), only read-only commands are allowed (cat head tail less grep rg
    ls wc diff stat file, git log/show/diff/status); anything else is refused: use Write so the content is checked.
No silent allow: a missing/failing/degraded classifier, a malformed setting, or a crash all produce a WARNING
(stderr + systemMessage), and an unexpected exception while judging a memory write BLOCKS (fail closed).
Only unparseable input fails open (the hook cannot even tell what the tool is).
Remaining limits: a variable set in an earlier call, a script file that writes memory, and a cd in an earlier call
are only caught when the event's cwd shows it; the regex/classifier are heuristics with no recall guarantee.
Protocol: exit 2 blocks and sends stderr to the model.
"""
import fnmatch
import glob
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from bug_ledger import classifier  # noqa: E402
from bug_ledger.check_template import LEDGER_CMD, LEDGER_DIR  # noqa: E402  (the one rendering of the CLI invocation, absolute)
from bug_ledger.claims import added_claims, find_claims  # noqa: E402
from bug_ledger.context import added_blocks, context_text, structural_claims  # noqa: E402

MESSAGE = """\
BLOCKED by bug-ledger memory guard: this write to memory asserts bug status ({how}):
{claims}
Memory never holds bug status: it goes stale, and agents then chase bugs that were already fixed.
  * Track the bug in the ledger:  {cmd} new --title ... ; {cmd} reproduce ID --pytest NODEID
  * Read status with:             {cmd} status
  * Keep in memory only a rule, a lesson, or a pointer such as "bug status lives in the ledger".
Rewrite the memory text without the status claim (cite an entry id if you must, with no status)."""

BASH_MESSAGE = """\
BLOCKED by bug-ledger memory guard: this shell command references a memory directory and is not read-only
({why}). The new text cannot be checked for bug-status claims in a shell command. Use the Write (or Edit) tool for
memory files so the content is checked. Bug status never goes in memory: it lives in the ledger
({cmd} status). Read-only commands are allowed there: cat head tail less grep rg ls wc diff stat
file, git log/show/diff/status."""

FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
READONLY = {"cat", "head", "tail", "less", "grep", "rg", "ls", "wc", "diff", "stat", "file", "cd", "pwd", "true",
            "sed", "awk", "gawk", "mawk", "find", "sort", "uniq", "echo", "printf", "test", "[", "du", "git", "cut",
            "tr", "tac", "nl", "basename", "dirname", "realpath", "readlink", "sha256sum", "md5sum", "false", ":", "jq"}
GIT_READONLY = {"log", "show", "diff", "status", "ls-files", "blame", "grep", "rev-parse", "rev-list", "shortlog"}
HOME = os.path.expanduser("~")
QUARANTINE = ".bug-ledger-quarantine"
REGISTRY = ".registry.jsonl"          # inside the quarantine folder: shared by every session over one memory dir


# ---------------------------------------------------------------- paths
def in_memory_dir(path: str) -> bool:
    """path is (inside) a memory directory: a `memory` component under .claude/ or projects/."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    return QUARANTINE in parts or ("memory" in parts and (".claude" in parts or "projects" in parts))


def is_memory_path(path: str) -> bool:     # kept for callers/tests: a FILE inside a memory dir
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    return "memory" in parts[:-1] and (".claude" in parts or "projects" in parts)


def expand(token: str) -> str:
    t = token.replace("${HOME}", HOME).replace("$HOME", HOME)
    return os.path.expanduser(t)


def resolve(path: str, cwd: str) -> list:
    """Candidate absolute spellings of `path`: normalised, and symlink-resolved."""
    p = expand(path)
    if not os.path.isabs(p):
        p = os.path.join(cwd, p)
    n = os.path.normpath(p)
    return [n, os.path.realpath(n)]


def glob_matches_memory(path: str) -> bool:
    """Path with glob characters (or not): does any component pattern fnmatch `memory` under .claude/projects?"""
    parts = [x for x in path.split("/") if x]
    for i, comp in enumerate(parts):
        if i >= 2 and ".claude" in parts[:i] and "projects" in parts[:i] and fnmatch.fnmatchcase("memory", comp):
            return True
    return False


def path_hits_memory(path: str, cwd: str) -> bool:
    for cand in resolve(path, cwd):
        if in_memory_dir(cand) or glob_matches_memory(cand):
            return True
    if any(c in path for c in "*?["):
        for m in glob.glob(expand(path) if os.path.isabs(expand(path)) else os.path.join(cwd, expand(path))):
            if in_memory_dir(os.path.realpath(m)):
                return True
    return False


# ---------------------------------------------------------------- bash
def clean_text(cmd: str) -> str:
    t = cmd.replace('"', "").replace("'", "")
    t = t.replace("${HOME}", HOME).replace("$HOME", HOME).replace("~/", HOME + "/")
    t = re.sub(r"/{2,}", "/", t)
    return re.sub(r"/\./", "/", t)


TEXT_MEMORY = re.compile(r"\.claude/projects/[^/\s;|&<>]+/([^/\s;|&<>]+)")


def text_references_memory(cmd: str) -> bool:
    t = clean_text(cmd)
    return any(fnmatch.fnmatchcase("memory", m.group(1)) for m in TEXT_MEMORY.finditer(t))


_SEP = re.compile(r"&&|\|\||(?<![>&])&(?![>&])|;|\||\n")


def segments(cmd: str) -> list:
    """Split a command line at ; | || && & and newlines that are OUTSIDE quotes (`sed -n '1,5p;10p' F` is one command).
    An unbalanced quote falls back to splitting everywhere, which only ever makes the guard stricter."""
    out, cur, quote, i = [], [], None, 0
    while i < len(cmd):
        c = cmd[i]
        if quote is None and c == "\\" and i + 1 < len(cmd):
            cur.append(cmd[i:i + 2]); i += 2; continue
        if quote == '"' and c == "\\" and i + 1 < len(cmd):
            cur.append(cmd[i:i + 2]); i += 2; continue
        if c in "'\"" and (quote is None or quote == c):
            quote = None if quote == c else c
            cur.append(c); i += 1; continue
        if quote is None:
            m = _SEP.match(cmd, i)
            if m:
                out.append("".join(cur)); cur = []; i = m.end(); continue
        cur.append(c); i += 1
    if quote is not None:
        return [x for x in _SEP.split(cmd) if x.strip()]
    out.append("".join(cur))
    return [x for x in out if x.strip()]


def tokens_of(seg: str) -> list:
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def references_memory(cmd: str, cwd: str) -> bool:
    if in_memory_dir(os.path.realpath(cwd)) or in_memory_dir(cwd) or text_references_memory(cmd):
        return True
    cur = cwd
    for seg in segments(cmd):
        toks = tokens_of(seg)
        if toks and toks[0] == "cd" and len(toks) > 1:
            nxt = resolve(toks[1], cur)[1]
            if path_hits_memory(toks[1], cur):
                return True
            cur = nxt
            continue
        for tok in toks:
            for piece in re.split(r"[=<>]", tok):          # --directory=PATH, >PATH, 2>PATH
                if piece and not piece.startswith("-") and path_hits_memory(piece, cur):
                    return True
    return False


DANGEROUS_ENV = re.compile(r"^(LESSOPEN|LESSCLOSE|PAGER|GIT_\w+|BASH_ENV|ENV|EDITOR|VISUAL|LD_\w+|PYTHON\w*|PERL\w*|RUBY\w*|NODE\w*)=")
SHELL_KEYWORDS = {"for", "while", "until", "if", "then", "else", "elif", "fi", "do", "done", "in", "{", "}"}
SED_SAFE_FLAG = re.compile(r"^(-[nErszu]+|--quiet|--silent|--regexp-extended|--separate|--unbuffered)$")


SED_ADDR_NUM = re.compile(r"\d+(~\d+)?")


def _regex_end(s, i):
    """s[i] is the opening '/'; -> index just past the closing '/' (backslash escapes the next char), or None."""
    j = i + 1
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == "/":
            return j + 1
        if s[j] == "\n":
            return None
        j += 1
    return None


def _address(s, i):
    """-> index after one address starting at i, or i if there is none."""
    if i < len(s) and s[i] == "$":
        return i + 1
    m = SED_ADDR_NUM.match(s, i)
    if m:
        return m.end()
    if i < len(s) and s[i] == "/":
        j = _regex_end(s, i)
        if j is None:
            return None
        while j < len(s) and s[j] in "IM":
            j += 1
        return j
    return i


def _delim_end(s, i, delim):
    """index just past the next UNESCAPED delim at or after i, or None."""
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "\n":
            return None
        if s[i] == delim:
            return i + 1
        i += 1
    return None


def sed_script_safe(script: str):
    """True when a sed script uses ONLY read-only commands: addresses (N, $, /re/, N~M, `first,last` ranges, !) with
    p, d, =, q, s/re/repl/FLAGS (FLAGS only g p i I M m and digits: never w or e) and y/a/b/. No w, W, e, r, R, f, labels,
    blocks or anything else. Parsing is delimiter aware: a `;` or a `w` inside a regex or replacement is not a command."""
    i, n, seen, depth = 0, len(script), False, 0
    while i < n:
        while i < n and script[i] in " \t;\n":
            i += 1
        if i >= n:
            break
        j = _address(script, i)
        if j is None:
            return False
        if j > i:
            i = j
            while i < n and script[i] in " \t":
                i += 1
            if i < n and script[i] == ",":
                i += 1
                while i < n and script[i] in " \t":
                    i += 1
                if i < n and script[i] in "+~":
                    m = re.compile(r"[+~]\d+").match(script, i)
                    if not m:
                        return False
                    i = m.end()
                else:
                    k = _address(script, i)
                    if k is None or k == i:
                        return False
                    i = k
            while i < n and script[i] in " \t":
                i += 1
        if i < n and script[i] == "!":
            i += 1
            while i < n and script[i] in " \t":
                i += 1
        if i >= n:
            return False
        c = script[i]
        i += 1
        if c in "pd=":
            pass
        elif c == "l":
            i = re.compile(r"\d*").match(script, i).end()
        elif c == "{":
            depth += 1
            seen = True
            continue
        elif c == "}":
            if depth == 0:
                return False
            depth -= 1
        elif c == "q":
            m = re.compile(r"\d*").match(script, i)
            i = m.end()
        elif c in "sy":
            if i >= n or script[i].isalnum() or script[i] in " \t\\\n;":
                return False
            delim = script[i]
            j = _delim_end(script, i + 1, delim)
            if j is None:
                return False
            j = _delim_end(script, j, delim)
            if j is None:
                return False
            i = j
            if c == "s":
                m = re.compile(r"[gpiIMm0-9]*").match(script, i)
                i = m.end()
        else:
            return False
        while i < n and script[i] in " \t":
            i += 1
        if i < n and script[i] not in ";\n}":
            return False
        seen = True
    return seen and depth == 0


GIT_PAGER_ARG = re.compile(r"^(-[A-Za-z]*O.*|--open-files-in-pager.*)$")
RG_PROGRAM_ARG = re.compile(r"^--(pre|pre-glob|hostname-bin)(=.*)?$")
GIT_BAD_ARGS = re.compile(r"^(--output(=.*)?|-o|--ext-diff|--textconv|--exec-path.*|-c|--config.*)$")


def _arg_refusal(word: str, args: list):
    """Per-command argument checks for the commands that can write only with particular arguments."""
    if word == "sed":
        if any(a.startswith("-i") or a == "--in-place" or a.startswith("--in-place") or re.match(r"^-[a-zA-Z]*i", a)
               for a in args if a.startswith("-")):
            return "sed -i edits in place"
        if any(a == "-f" or a.startswith("--file") or re.match(r"^-[a-zA-Z]*f", a) for a in args if a.startswith("-")
               and not a.startswith("--")) or any(a.startswith("--file") for a in args):
            return "sed -f runs a script file the guard cannot see"
        explicit = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-e", "--expression")]
        explicit += [a.split("=", 1)[1] for a in args if a.startswith("--expression=")]
        e_idx = {i + 1 for i, a in enumerate(args[:-1]) if a in ("-e", "--expression")}
        positional = [a for i, a in enumerate(args) if not a.startswith("-") and i not in e_idx]
        has_e = bool(explicit)
        files = positional if has_e else positional[1:]
        script_list = explicit if has_e else positional[:1]
        flags = [a for a in args if a.startswith("-") and a not in ("-e", "--expression")
                 and not a.startswith("--expression=")]
        if files:                    # sed reading NAMED files: read-only scripts only
            if not (all(SED_SAFE_FLAG.match(a) for a in flags) and script_list
                    and all(sed_script_safe(x) for x in script_list)):
                return ("sed on named files is allowed only with a read-only script: addresses (N, $, /re/, N~M, "
                        "first,last) with p, d, = or q, s/re/repl/ with the flags g p i I, or y///; never w, e, r, -i or -f "
                        "(optionally -n -E -r -s)")
        if not files and not all(sed_script_safe(x) for x in script_list):      # sed on a pipe: the same grammar
            return ("sed script that is not read-only (w, W, e, r, a flag w/e, or a command the guard cannot parse); "
                    "sed on a pipe may use addresses with p d = q, s/// with flags g p i I, and y///")
    elif word in ("awk", "gawk", "mawk", "nawk"):
        if any(a == "-i" or a.startswith("-i") or a == "--include" for a in args if a.startswith("-")):
            return f"{word} -i"
        if any(a == "-f" or a.startswith("--file") or a.startswith("--source") for a in args):
            return f"{word} -f runs a program file the guard cannot see"
        if any(re.search(r"system\s*\(|[>|]|getline", a) for a in args if not a.startswith("-")):
            return f"{word} program with system()/redirection/pipe"
    elif word == "find":
        bad = [a for a in args if a in ("-exec", "-execdir", "-ok", "-okdir", "-delete") or a.startswith("-fprint")
               or a == "-fls"]
        if bad:
            return f"find {bad[0]}"
    elif word == "sort":
        if any(a == "-o" or a.startswith("--output") or re.match(r"^-[a-zA-Z]*o", a) for a in args if a.startswith("-")):
            return "sort -o writes a file"
    elif word in ("rg", "ripgrep"):
        if any(RG_PROGRAM_ARG.match(a) for a in args):
            return "rg --pre/--pre-glob/--hostname-bin runs a program"
    elif word == "file":
        if any(a in ("-C", "--compile") for a in args):
            return "file -C compiles a magic file"
    elif word == "git":
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i] in ("-C",):
                i += 1
            elif args[i] in ("-c",) or args[i].startswith("--config") or args[i].startswith("--exec-path"):
                return "git -c / exec-path"
            i += 1
        sub = args[i] if i < len(args) else ""
        if sub not in GIT_READONLY:
            return f"git {sub} is not read-only"
        if any(GIT_BAD_ARGS.match(a) for a in args[i + 1:]):
            return "git option that writes a file or runs a program"
        if sub == "grep" and any(GIT_PAGER_ARG.match(a) for a in args[i + 1:]):
            return "git grep -O / --open-files-in-pager runs a program"
    return None


def bash_refusal(cmd: str):
    """Reason the command is not read-only, or None. (The PostToolUse backstop covers what this cannot see.)"""
    if "$(" in cmd or "`" in cmd:
        return "command substitution"
    if re.search(r"<\(|>\(", cmd):
        return "process substitution"
    if re.search(r"\w\s*\(\s*\)", cmd):
        return "function definition"
    for seg in segments(cmd):
        for m in re.finditer(r"(?:\d*|&)>>?\s*(\S*)", seg):
            if m.group(1) not in ("/dev/null", "&1", "&2", ""):
                return f"redirect to {m.group(1)!r}"
            if m.group(1) == "":
                return "redirect"
        toks = tokens_of(seg)
        if toks and toks[0] == "for":                 # `for f in LIST` runs nothing itself
            continue
        while toks and (toks[0] in SHELL_KEYWORDS):   # `do CMD`, `then CMD`, `if CMD`, `while CMD`: judge CMD
            toks = toks[1:]
        while toks and re.match(r"^\w+=", toks[0]):
            if DANGEROUS_ENV.match(toks[0]):
                return f"environment assignment {toks[0].split('=')[0]} can run a program"
            toks = toks[1:]
        if not toks:
            continue
        word = os.path.basename(toks[0])
        if word not in READONLY:
            return f"{word} is not on the read-only list"
        why = _arg_refusal(word, toks[1:])
        if why:
            return why
    return None


def program_option_refusal(cmd: str):
    """Options that make a read-only command RUN A PROGRAM of the caller's choosing (git grep -O<cmd>, rg --pre): a
    script behind them can write memory without the command text naming it, so they are refused everywhere."""
    for seg in segments(cmd):
        toks = tokens_of(seg)
        while toks and (toks[0] in SHELL_KEYWORDS or re.match(r"^\w+=", toks[0])):
            toks = toks[1:]
        if not toks:
            continue
        word, args = os.path.basename(toks[0]), toks[1:]
        if word in ("rg", "ripgrep") and any(RG_PROGRAM_ARG.match(a) for a in args):
            return "rg --pre/--pre-glob/--hostname-bin runs a program"
        if word == "git" and "grep" in args and any(GIT_PAGER_ARG.match(a) for a in args[args.index("grep") + 1:]):
            return "git grep -O / --open-files-in-pager runs a program"
    return None


def guard_bash(command, cwd):
    if not isinstance(command, str):
        return 0
    why = program_option_refusal(command)
    if why is not None:
        print(BASH_MESSAGE.format(why=why, cmd=LEDGER_CMD), file=sys.stderr)
        return 2
    if not references_memory(command, cwd or os.getcwd()):
        return 0
    why = bash_refusal(command)
    if why is None:
        return 0
    print(BASH_MESSAGE.format(why=why, cmd=LEDGER_CMD), file=sys.stderr)
    return 2


def pre_bash(event, cwd) -> int:
    rc = guard_bash((event.get("tool_input") or {}).get("command"), cwd)
    if rc == 0:
        try:
            warn([take_snapshot(event, cwd)])
        except Exception as exc:     # noqa: BLE001  -- the snapshot is a backstop; never break the call itself
            warn([f"memory snapshot failed ({type(exc).__name__}: {exc}): the shell-write backstop is off for "
                  f"this call"])
    return rc


# ---------------------------------------------------------------- file tools
class CannotRebuild(Exception):
    pass


def read_current(path: str) -> str:
    """Current file text; a missing file is empty, but an UNREADABLE one is an error (no silent context loss)."""
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise CannotRebuild(f"the current file cannot be read as UTF-8 text ({type(exc).__name__}: {exc})")


_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def apply_edit(text, old, new, replace_all=False):
    if not isinstance(old, str) or not isinstance(new, str):
        return None
    if old not in text:
        n_text, n_old = text.translate(_QUOTES), old.translate(_QUOTES)      # the harness normalises curly quotes
        if n_old not in n_text:
            return None
        text, old = n_text, n_old
    return text.replace(old, new) if replace_all else text.replace(old, new, 1)


def resulting(tool, tool_input, before):
    """(after_text or None). None = the edit cannot be applied to the current file."""
    if tool == "Write":
        return tool_input.get("content") or ""
    if tool == "NotebookEdit":
        return (before + "\n" if before else "") + (tool_input.get("new_source") or "")
    edits = tool_input.get("edits")
    if tool != "MultiEdit":
        edits = [{"old_string": tool_input.get("old_string"), "new_string": tool_input.get("new_string"),
                  "replace_all": tool_input.get("replace_all")}]
    text = before
    for e in edits or []:
        if not isinstance(e, dict):
            continue
        nxt = apply_edit(text, e.get("old_string"), e.get("new_string"), bool(e.get("replace_all")))
        if nxt is None:
            return None
        text = nxt
    return text


def block(claims, how):
    print(MESSAGE.format(claims="\n".join(f"  > {c}" for c in claims[:5]), how=how, cmd=LEDGER_CMD), file=sys.stderr)
    return 2


def warn(msgs):
    msgs = [m for m in msgs if m]
    if msgs:
        text = "; ".join(msgs)
        print(f"bug-ledger memory guard WARNING: {text}", file=sys.stderr)
        print(json.dumps({"systemMessage": f"bug-ledger memory guard: {text}"}))


def refuse_unjudgeable(why):
    print(f"BLOCKED by bug-ledger memory guard: this memory write cannot be judged ({why}). The guard will not "
          f"allow a write whose resulting file it cannot rebuild: use Write with the complete new text, and keep "
          f"bug status out of memory (it lives in the ledger: {LEDGER_CMD} status).", file=sys.stderr)
    return 2


def _added_lines(before: str, after: str):
    import difflib
    bl, al = before.splitlines(), after.splitlines()
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, bl, al, autojunk=False).get_opcodes():
        if op in ("insert", "replace"):
            yield from al[j1:j2]


def judge(before: str, after: str, whole: bool):
    """-> (decision, claims, how, warnings); decision in block / allow. Pure function of the two texts + env."""
    claims = find_claims(after) if whole else added_claims(before, after)
    if claims:
        return "block", claims, "pattern match", []
    qlinks = [ln.strip() for ln in _added_lines(before, after) if QUARANTINE in ln]
    if qlinks:       # a memory index must not link into the guard's quarantine: that is how claims get re-read as notes
        return "block", qlinks[:3], "link into the quarantine folder (deterministic rule)", []
    structural = structural_claims(before, after)
    blocks = added_blocks(before, after)
    added = "\n...\n".join("\n".join(b) for _s, b in blocks)
    warnings = []
    avail = classifier.availability()
    verdict, detail = None, ""
    if avail == "missing":
        warnings.append("auto mode but the `claude` CLI is not on the hook's PATH: only the pattern and structure "
                        "checks ran on this memory write (set BUG_LEDGER_CLASSIFIER=off to silence)")
    elif avail == "on" and added.strip():
        verdict, detail = classifier.classify(added, context_text(after, blocks))
        if verdict == "claim":
            warnings.extend(classifier.take_warnings())
            return "block", [ln for ln in added.splitlines() if ln.strip()][:3], "model classifier", warnings
        if verdict == "error":
            warnings.append(f"classifier unavailable ({detail}); only the pattern and structure checks ran on "
                            f"this write")
        elif detail:
            warnings.append(f"classifier {detail}; the write was allowed on the remaining votes")
    warnings.extend(classifier.take_warnings())
    # A structure hit is CONTEXT for the model, never a verdict of its own: it blocks only when no model verdict
    # exists (classifier off, missing, or every vote errored), and then with a warning.
    if structural and verdict not in ("none",):
        warnings.append("regex-only mode: the structure rule decided this write (no classifier verdict)")
        return "block", [f"{line}   [{why}]" for line, why in structural], "structure: the placement is the claim", warnings
    return "allow", [], "", warnings


def guard_memory_write(tool, tool_input, path):
    try:
        before = read_current(path)
        after = resulting(tool, tool_input, before)
        if after is None:
            raise CannotRebuild("the edit's old_string does not match the current file")
    except CannotRebuild as exc:
        return refuse_unjudgeable(str(exc))
    decision, claims, how, warnings = judge(before, after, whole=False)
    if decision == "block":
        warn(warnings)
        return block(claims, how)
    warn(warnings)
    return 0


GIT_TIMEOUT = 5      # seconds for the one `git rev-parse` that finds the project's top level


def _git_toplevel(path: str) -> str:
    """The git top-level of `path`, or "" on ANY error (no git, not a repo, a timeout, an unreadable folder)."""
    try:
        r = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def project_adopted(cwd: str) -> bool:
    """True when the git top-level of the hook's cwd (or of CLAUDE_PROJECT_DIR) holds a `.ledger/` directory. Any error
    means NOT adopted: this fails open toward silence, never toward blocking every tool call."""
    try:
        for d in dict.fromkeys(x for x in (cwd, os.environ.get("CLAUDE_PROJECT_DIR", "")) if x):
            if not os.path.isdir(d):
                continue
            top = _git_toplevel(d)
            if top and os.path.isdir(os.path.join(top, LEDGER_DIR)):
                return True
    except Exception:      # noqa: BLE001
        return False
    return False


def guard_applies(cwd: str) -> bool:
    """The guard acts only in a project that has adopted the ledger, unless BUG_LEDGER_GUARD=all (every project)."""
    if os.environ.get("BUG_LEDGER_GUARD", "").strip().lower() == "all":
        return True
    return project_adopted(cwd)


def dispatch(event) -> int:
    tool = event.get("tool_name")
    tool_input = event.get("tool_input") or {}
    cwd = event.get("cwd") or os.getcwd()
    if not guard_applies(cwd):
        return 0       # not an adopted project: silent allow, no snapshot and no classifier call
    if event.get("hook_event_name") in ("PostToolUse", "PostToolUseFailure"):
        if tool != "Bash":
            return 0
        try:
            return post_bash(event)
        except Exception as exc:      # noqa: BLE001  -- a crashed backstop must be LOUD, never a silent exit 0
            warn([f"the shell-write backstop crashed ({type(exc).__name__}: {exc}); this Bash call's memory writes "
                  f"were NOT checked"])
            return 0
    if tool == "Bash":
        return pre_bash(event, cwd)
    if tool not in FILE_TOOLS:
        return 0
    raw = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not raw:
        return 0
    cands = resolve(raw, cwd)
    if any(QUARANTINE in c.split(os.sep) for c in cands):
        print("BLOCKED by bug-ledger memory guard: the quarantine folder is written only by the bug-ledger guard "
              f"(its copies are evidence, never notes). Write bug status to the ledger ({LEDGER_CMD} new).",
              file=sys.stderr)
        return 2
    if "cwd" not in event and not os.path.isabs(expand(raw)) and "memory" in raw.replace("\\", "/").split("/")[:-1]:
        return guard_memory_write(tool, tool_input, cands[1])   # no cwd to resolve against: assume memory (fail closed)
    if not any(is_memory_path(c) or glob_matches_memory(c) for c in cands):
        return 0
    return guard_memory_write(tool, tool_input, cands[1])


# ---------------------------------------------------------------- Bash backstop (PreToolUse snapshot, PostToolUse restore)
SNAP_MAX_FILES = int(os.environ.get("BUG_LEDGER_SNAP_MAX_FILES", "4000") or 4000)
SNAP_MAX_BYTES = 32 * 1024 * 1024          # copies kept for restoring; beyond this only a hash is recorded
SNAP_MAX_FILE = 2 * 1024 * 1024
_ABANDONED = []      # judge threads still running when the budget ran out: the process must not wait for them
POST_BUDGET = float(os.environ.get("BUG_LEDGER_POST_BUDGET", "60") or 60)   # seconds, under the 90 s hook timeout


def _encode_cwd(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def memory_dirs(cwd: str, command: str = "") -> list:
    """Memory directories this Bash call could touch, scoped to the CURRENT project: the project memory dir for the
    cwd and each parent, `.claude/projects/*/memory` found under the cwd and its parents (never under the user-level `~/.claude/projects`,
    which holds every project's memory), memory paths the command names, and BUG_LEDGER_MEMORY_DIRS (os.pathsep
    separated). Never every project's memory."""
    found = set()
    user_projects = os.path.realpath(os.path.join(HOME, ".claude", "projects"))
    d = os.path.realpath(cwd or ".")
    chain = []
    while True:
        chain.append(d)
        if os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    for c in chain:
        m = os.path.join(HOME, ".claude", "projects", _encode_cwd(c), "memory")
        if os.path.isdir(m):
            found.add(os.path.realpath(m))
        if os.path.realpath(os.path.join(c, ".claude", "projects")) == user_projects:
            continue       # the USER-level projects folder holds EVERY project's memory: only the encoded-cwd lookup above
        for m in glob.glob(os.path.join(c, ".claude", "projects", "*", "memory")):
            if os.path.isdir(m):
                found.add(os.path.realpath(m))
    for m in re.finditer(r"(?:~|\$HOME|%s)?[^\s;|&<>'\"]*\.claude/projects/[^/\s;|&<>'\"]+/memory" % re.escape(HOME), command or ""):
        cand = os.path.expanduser(os.path.expandvars(m.group(0)))
        if not os.path.isabs(cand):
            cand = os.path.join(cwd or ".", cand)
        if os.path.isdir(cand):
            found.add(os.path.realpath(cand))
    for m in filter(None, os.environ.get("BUG_LEDGER_MEMORY_DIRS", "").split(os.pathsep)):
        if os.path.isdir(m):
            found.add(os.path.realpath(m))
    return sorted(found)


SNAP_MAX_AGE = 600           # seconds: a Pre whose Post never ran (a denied permission prompt) is dropped after this


def _private_dir(path: str) -> str:
    """Create `path` (and make sure it stays) mode 0700: snapshots hold copies of memory notes."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def snap_root() -> str:
    return _private_dir(os.path.join(tempfile.gettempdir(), f"bug-ledger-snap-{os.getuid()}"))


SNAP_MAX_AGE_LIVE = 24 * 3600   # a snapshot whose owning process is still alive is kept this long (a long call)


def _proc_start(pid: int):
    """Field 22 of /proc/<pid>/stat (start time in clock ticks): tells a reused pid from the original process."""
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def owner_process() -> dict:
    """The Claude Code process that owns this hook call: the nearest ancestor named like claude, else the parent.
    BUG_LEDGER_OWNER_PID overrides it (tests)."""
    forced = os.environ.get("BUG_LEDGER_OWNER_PID")
    pid = int(forced) if forced and forced.isdigit() else None
    if pid is None:
        cur = os.getppid()
        pid = cur
        for _ in range(8):
            try:
                with open(f"/proc/{cur}/cmdline", "rb") as fh:
                    argv = fh.read().split(b"\0")
                with open(f"/proc/{cur}/stat") as fh:
                    ppid = int(fh.read().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                break
            if any(os.path.basename(a.decode("utf-8", "replace")).lower().startswith("claude") for a in argv[:2]):
                pid = cur
                break
            if ppid <= 1:
                break
            cur = ppid
    return {"pid": pid, "start": _proc_start(pid)}


def owner_alive(owner) -> bool:
    if not isinstance(owner, dict) or not isinstance(owner.get("pid"), int):
        return False
    try:
        os.kill(owner["pid"], 0)
    except PermissionError:
        pass
    except OSError:
        return False
    return owner.get("start") is None or _proc_start(owner["pid"]) == owner.get("start")


def snapshot_live(path: str, now=None) -> bool:
    """A snapshot still belongs to a call that may be running: younger than 10 minutes, or (its owning Claude Code
    process is alive AND it is younger than 24 hours). A pending permission prompt or a long build must not lose it."""
    age = (now or time.time()) - os.path.getmtime(path)
    if age <= SNAP_MAX_AGE:
        return True
    if age > SNAP_MAX_AGE_LIVE:
        return False
    try:
        with open(os.path.join(path, "index.json")) as fh:
            owner = json.load(fh).get("owner")
    except (OSError, ValueError):
        return False
    return owner_alive(owner)


def prune_snapshots(now=None) -> int:
    """Remove every snapshot that is no longer live (see snapshot_live) and every group left empty. -> removed count."""
    now, n, root = now or time.time(), 0, snap_root()
    for gname in os.listdir(root):
        g = os.path.join(root, gname)
        if not os.path.isdir(g):
            continue
        for name in os.listdir(g):
            try:
                if not snapshot_live(os.path.join(g, name), now):
                    shutil.rmtree(os.path.join(g, name), ignore_errors=True)
                    n += 1
            except OSError:
                pass
        try:
            os.rmdir(g)                       # only succeeds when empty
        except OSError:
            pass
    return n


def snap_group(event) -> str:
    """Directory name shared by the Pre and Post of one call: the tool_use_id when present, otherwise a hash of
    session|cwd|command (identical parallel calls then get distinct snapshots inside the group)."""
    raw = event.get("tool_use_id") or "|".join(str(event.get(k) or "") for k in ("session_id", "cwd")) + \
        "|" + str((event.get("tool_input") or {}).get("command"))
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()


def walk_files(dirs):
    """Every file under the memory dirs, the quarantine folder included (it is snapshotted so a shell cannot change
    it unseen; it is never judged as a note)."""
    for d in dirs:
        for dp, dn, fns in os.walk(d):
            for fn in fns:
                yield os.path.join(dp, fn)


def _sha(path: str):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _real(path: str) -> str:
    return os.path.realpath(path)


def take_snapshot(event, cwd):
    """Record every file of this project's memory dirs (content hash + a copy while under the caps), the quarantine
    folder included. Returns a warning string or ''."""
    prune_snapshots()                                     # snapshots of calls whose Post never ran
    group = _private_dir(os.path.join(snap_root(), snap_group(event)))
    base = _private_dir(os.path.join(group, f"{time.time_ns()}-{secrets.token_hex(4)}"))
    _private_dir(os.path.join(base, "blobs"))
    dirs = memory_dirs(cwd, str((event.get("tool_input") or {}).get("command") or ""))
    index, total, n, capped, seen = {}, 0, 0, False, set()
    for path in walk_files(dirs):
        n += 1
        real = _real(path)                       # a symlinked memory file is tracked (and restored) as its target
        if real in seen:
            continue
        seen.add(real)
        try:
            st = os.stat(real)
        except OSError:
            continue
        rec = {"sha": _sha(real), "size": st.st_size, "blob": None, "link": real != path, "name": path}
        over = n > SNAP_MAX_FILES or total + st.st_size > SNAP_MAX_BYTES or st.st_size > SNAP_MAX_FILE
        if over or not os.path.isfile(real):
            capped = capped or over
        else:
            blob = f"{len(index)}.bin"
            try:
                shutil.copyfile(real, os.path.join(base, "blobs", blob))
                rec["blob"], total = blob, total + st.st_size
            except OSError:
                capped = True
        index[real] = rec
    with open(os.path.join(base, "index.json"), "w") as fh:
        json.dump({"dirs": dirs, "files": index, "owner": owner_process(),
                   "session": str(event.get("session_id") or "")}, fh)
    if capped:
        return (f"memory snapshot is capped ({SNAP_MAX_FILES} files / {SNAP_MAX_BYTES // 1048576} MB total / "
                f"{SNAP_MAX_FILE // 1048576} MB per file): files over the cap are change-detected but cannot be "
                f"restored")
    return ""


def claim_snapshot(event):
    """Atomically claim the oldest unclaimed snapshot of this call's group. -> directory or None."""
    group = os.path.join(snap_root(), snap_group(event))
    for name in sorted(os.listdir(group), reverse=True) if os.path.isdir(group) else []:   # newest first: an older one is stale
        if name.endswith(".claimed"):
            continue
        src = os.path.join(group, name)
        try:
            os.rename(src, src + ".claimed")
        except OSError:
            continue
        return src + ".claimed"
    return None


def _quarantine_copy(mem: str, path: str, data: bytes) -> str:
    """Write a never-overwritten copy: full relative path encoded + ns timestamp + random suffix, O_EXCL."""
    qdir = os.path.join(mem, QUARANTINE)
    os.makedirs(qdir, exist_ok=True)
    rel = os.path.relpath(path, mem).replace(os.sep, "__") if path.startswith(mem + os.sep) \
        else path.strip(os.sep).replace(os.sep, "__")
    for _ in range(20):
        q = os.path.join(qdir, f"{rel}.{time.time_ns()}.{secrets.token_hex(3)}")
        try:
            fd = os.open(q, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        with os.fdopen(os.open(os.path.join(qdir, REGISTRY), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as reg:
            reg.write(json.dumps({"path": os.path.realpath(q), "sha": hashlib.sha256(data).hexdigest()}) + "\n")  # sees it
        return q
    raise OSError("could not create a unique quarantine file")


def _read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def judge_regex_only(before: str, after: str, whole: bool):
    claims = find_claims(after) if whole else added_claims(before, after)
    if claims:
        return "block", claims, "pattern match (judge time budget exhausted)", []
    structural = structural_claims(before, after)
    if structural:
        return "block", [f"{l}   [{w}]" for l, w in structural], "structure (judge time budget exhausted)", []
    return "allow", [], "", []


def concurrent_snapshots(base: str, dirs, same_group_counts: bool) -> list:
    """How many OTHER Bash calls were in flight over the same memory dirs: unclaimed, fresh snapshots (their Post
    has not run). A claim that appears while one exists cannot be attributed to THIS call. Other snapshots in this
    call's OWN group are the same call's stale leftovers when a tool_use_id keyed the group; with the fallback key
    (no id) they may be an identical parallel call, so they count. -> the peers' snapshot directories."""
    peers, root = [], snap_root()
    for gname in os.listdir(root):
        g = os.path.join(root, gname)
        if g == os.path.dirname(base) and not same_group_counts:
            continue
        for name in os.listdir(g) if os.path.isdir(g) else []:
            p = os.path.join(g, name)
            if name.endswith(".claimed") or os.path.join(g, name) == base:
                continue
            try:
                if not snapshot_live(p):
                    continue
                with open(os.path.join(p, "index.json")) as fh:
                    other = json.load(fh)
            except (OSError, ValueError):
                continue
            if set(other.get("dirs") or []) & set(dirs):
                peers.append(p)
    return peers


def read_handoffs(base: str) -> list:
    """Claims a concurrent call's Post restored on behalf of this call (it could not attribute them)."""
    out = []
    try:
        with open(os.path.join(base, "handoff.jsonl")) as fh:
            out = [json.loads(ln) for ln in fh if ln.strip()]
    except (OSError, ValueError):
        pass
    return out


def hand_off(peers: list, items: list) -> None:
    """Tell every in-flight peer that a claim was found and restored while it ran: whichever Post comes next is
    the only one left that can say so to its own model. Best effort: a peer that already claimed its snapshot
    has been renamed away, and then nothing is lost but the second message."""
    for p in peers:
        try:
            with open(os.path.join(p, "handoff.jsonl"), "a") as fh:
                for it in items:
                    fh.write(json.dumps(it) + "\n")
        except OSError:
            pass


def post_bash(event) -> int:
    base = claim_snapshot(event)
    if base is None:
        warn(["no memory snapshot matched this Bash call (the PreToolUse hook did not run, failed, or another "
              "parallel call took it): the shell-write backstop could not check it"])
        return 0
    try:
        return _post_bash(base, same_group_counts=not event.get("tool_use_id"))
    finally:
        shutil.rmtree(base, ignore_errors=True)
        try:
            os.rmdir(os.path.dirname(base))
        except OSError:
            pass


def _post_bash(base: str, same_group_counts: bool = False) -> int:
    with open(os.path.join(base, "index.json")) as fh:
        snap = json.load(fh)
    peers = concurrent_snapshots(base, snap["dirs"], same_group_counts)
    handoffs = read_handoffs(base)
    old = snap["files"]
    now_files = {}
    for path in walk_files(snap["dirs"]):
        real = _real(path)
        if real in now_files or not os.path.exists(real):
            continue
        now_files[real] = (_sha(real), path)
    qmarks = os.sep + QUARANTINE + os.sep
    changed = [r for r, (h, _n) in now_files.items() if r not in old or old[r]["sha"] != h]
    removed = [r for r in old if r not in now_files]
    warnings, left, claims_found, restored, stuck = [], [], [], [], []
    # a rename (same content removed and added) is not a new claim: it is reported and left
    gone_hashes = {old[r]["sha"]: r for r in removed}
    renamed = [r for r in changed if r not in old and now_files[r][0] in gone_hashes]
    for r in renamed:
        warnings.append(f"{now_files[r][1]} appears to be {old[gone_hashes[now_files[r][0]]]['name']} renamed or "
                        f"moved during a shell command (same content): not judged, left")
        removed = [x for x in removed if x != gone_hashes[now_files[r][0]]]
    changed = [r for r in changed if r not in renamed]
    # changes inside the quarantine folder that are not the guard's own registered copies: undo them
    own = set()
    seen_q = set()
    for r in list(changed) + list(removed):
        if qmarks not in r:
            continue
        mem_q = r[: r.index(qmarks)]
        if mem_q in seen_q:
            continue
        seen_q.add(mem_q)
        try:
            with open(os.path.join(mem_q, QUARANTINE, REGISTRY)) as reg:
                own |= {(j["path"], j["sha"]) for j in map(json.loads, reg)}
        except (OSError, ValueError, KeyError):
            pass
    changed = [r for r in changed if not r.endswith(os.sep + REGISTRY)]
    removed = [r for r in removed if not r.endswith(os.sep + REGISTRY)]
    changed = [r for r in changed if not (qmarks in r and (r, now_files[r][0]) in own)]
    for r in [r for r in changed if qmarks in r] + [r for r in removed if qmarks in r]:
        rec = old.get(r)
        try:
            if rec is None:
                os.remove(r)
            elif rec["blob"] is not None:
                os.makedirs(os.path.dirname(r), exist_ok=True)
                shutil.copyfile(os.path.join(base, "blobs", rec["blob"]), r)
            else:
                warnings.append(f"{r} (quarantine) changed and was over the snapshot cap: cannot be reverted")
                continue
            warnings.append(f"{r}: a shell command changed the quarantine folder, which only the guard writes; "
                            f"the change was reverted")
        except OSError as exc:
            warnings.append(f"{r}: quarantine change could not be reverted ({exc})")
    changed = [r for r in changed if qmarks not in r]
    removed = [r for r in removed if qmarks not in r]
    jobs = []
    for r in changed:
        rec = old.get(r)
        try:
            after = _read_text(r)
        except (OSError, UnicodeDecodeError):
            left.append(r)
            warnings.append(f"{r} changed during a shell command and cannot be read as UTF-8 text: not judged, left")
            continue
        before, whole = "", True
        if rec is not None and rec["blob"] is not None:
            try:
                before, whole = _read_text(os.path.join(base, "blobs", rec["blob"])), False
            except (OSError, UnicodeDecodeError):
                pass
        elif rec is not None:
            warnings.append(f"{r} changed but was over the snapshot cap: judged as a whole file, cannot be restored")
        jobs.append((r, before, after, whole))
    results = {}
    if jobs:
        from concurrent.futures import ThreadPoolExecutor, wait
        ex = ThreadPoolExecutor(max_workers=min(4, len(jobs)))
        futs = {ex.submit(judge, b, a, w): (r, b, a, w) for r, b, a, w in jobs}
        done, pending = wait(list(futs), timeout=POST_BUDGET)
        ex.shutdown(wait=False, cancel_futures=True)
        for f in done:
            try:
                results[futs[f][0]] = f.result()
            except Exception as exc:      # noqa: BLE001
                r, b, a, w = futs[f]
                warnings.append(f"{r}: judging crashed ({type(exc).__name__}); pattern check used instead")
                results[r] = judge_regex_only(b, a, w)
        for f in pending:
            _ABANDONED.append(f)
            r, b, a, w = futs[f]
            warnings.append(f"{r}: the judge time budget ({POST_BUDGET:.0f} s) was exhausted; only the pattern and "
                            f"structure checks ran on this file")
            results[r] = judge_regex_only(b, a, w)
    for r, before, after, whole in jobs:
        decision, claims, how, jw = results[r]
        warnings.extend(jw)
        if decision == "block":
            claims_found.append((r, claims, how, before, after, whole))
        else:
            left.append(r)
    peer_done = []
    for r, claims, how, before, after, whole in claims_found:
        rec = old.get(r)
        name = now_files[r][1]                      # the path INSIDE the memory dir (r may be a symlink's target)
        mem = next((d for d in snap["dirs"] if name.startswith(d + os.sep)), os.path.dirname(name))
        try:
            try:
                data = open(r, "rb").read()
            except FileNotFoundError:                           # a concurrent call's check already rolled it back
                peer_done.append((name, claims))
                continue
            qpath = _quarantine_copy(mem, name, data)          # a copy FIRST: content is never deleted without one
            if rec is not None and rec["blob"] is None:
                raise OSError("over the snapshot cap")
            if rec is None:
                try:
                    os.remove(r)                                # the file did not exist before the command
                except FileNotFoundError:                       # a concurrent call's check removed it first: restored
                    peer_done.append((name, claims))
                    continue
            else:                                               # back to the exact bytes of the Pre snapshot
                shutil.copyfile(os.path.join(base, "blobs", rec["blob"]), r)
            restored.append((r, qpath, claims, how))
        except OSError as exc:
            warnings.append(f"{r} could not be restored ({exc}); copy kept in {os.path.join(mem, QUARANTINE)}")
            stuck.append(r)
    for r in removed:
        warnings.append(f"{old[r]['name']} was removed during a shell command; not a status claim; left removed")
    for r in left:
        warnings.append(f"memory changed by a shell command; not a status claim; left in place: {now_files[r][1]}")
    caveat = ""
    if restored and peers and not stuck:
        # another Bash call was running over the same memory while this one ran: the claim may be ITS write. This
        # call is still told (a restored claim always exits 2, so the model knows the file was rolled back), the
        # message says it may not be the writer, and the in-flight peers are told too.
        hand_off(peers, [{"file": p, "quarantine": q, "claims": [str(c)[:120] for c in claims[:2]]}
                         for p, q, claims, _h in restored])
        caveat = (f"NOTE: {len(peers)} other Bash call(s) were running over the same memory, so this call may not be "
                  f"the one that wrote it; they are told as well.\n")
    if not (restored or stuck or handoffs):
        t0 = os.path.getmtime(os.path.join(base, "index.json")) if os.path.exists(os.path.join(base, "index.json")) else None
        recent = []
        for d in snap["dirs"]:
            qd = os.path.join(d, QUARANTINE)
            try:
                for f in os.listdir(qd):
                    fp = os.path.join(qd, f)
                    if not f.startswith(".") and t0 is not None and os.path.getmtime(fp) >= t0:        # created while THIS call was in flight (its Pre came first)
                        recent.append(fp)
            except OSError:
                pass
        if peer_done or recent:
            what = ", ".join(f"{n}" for n, _c in peer_done) or "a memory file"
            print("BLOCKED by bug-ledger memory guard: bug status was written into memory while this command ran. A "
                  "concurrent Bash call's check had already found and restored it (" + what + "; quarantine copy "
                  + (recent[0] if recent else "in the memory folder's .bug-ledger-quarantine") + "), so this call is told "
                  f"too: it may be the writer. Bug status belongs in the ledger ({LEDGER_CMD} status).",
                  file=sys.stderr)
            warn(warnings)
            return 2
    if handoffs and not (restored or stuck):
        msg = ("BLOCKED by bug-ledger memory guard: bug status was written into memory while this command ran. A "
               "concurrent Bash call's check found and restored it, and could not tell which of the concurrent calls "
               "wrote it, so this call is told too (it may not be the writer).\n")
        msg += "".join(f"  {h['file']} was restored byte-exact to its content from before; the file as found is in "
                       f"{h['quarantine']}\n    {'; '.join(h.get('claims') or [])}\n" for h in handoffs)
        print(msg + f"Bug status belongs in the ledger ({LEDGER_CMD} status).", file=sys.stderr)
        warn(warnings)
        return 2
    if restored or stuck:
        msg = ("BLOCKED by bug-ledger memory guard: a shell command wrote bug status into memory. Bug status belongs "
               f"in the ledger ({LEDGER_CMD} status); use the Write tool for memory so the text is checked.\n")
        msg += "".join(f"  {p}: the WHOLE file was restored to its content from before the command (byte-exact; a "
                       f"file the command created is deleted).\n    The quarantine copy, the complete file as the command left it, is {q}: any "
                       f"OTHER lines the command added, including another session's, are in that copy.\n    ({how}) "
                       + "; ".join(str(c)[:80] for c in claims[:2]) + "\n"
                       for p, q, claims, how in restored)
        msg += "".join(f"  NOT restored (see warning): {p}\n" for p in stuck)
        print(msg + caveat, file=sys.stderr)
        warn(warnings)
        return 2
    warn(warnings)
    return 0


def main() -> int:
    if os.environ.get("BUG_LEDGER_CLASSIFYING"):
        return 0
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            warn(["the hook input was not a JSON object: nothing was checked (fail-open)"])
            return 0
    except ValueError as exc:
        warn([f"the hook input was not valid JSON ({type(exc).__name__}): nothing was checked (fail-open)"])
        return 0
    try:
        rc = dispatch(event)
        if _ABANDONED:       # a worker thread would make the interpreter wait out its classifier call
            try:
                classifier.abort_all()     # kill every vote's process group and remove its temp folder FIRST
            except Exception:              # noqa: BLE001  -- never let cleanup change the verdict
                pass
            sys.stdout.flush(); sys.stderr.flush()
            os._exit(rc)
        return rc
    except Exception as exc:      # noqa: BLE001  -- fail CLOSED for anything that touches memory
        blob = json.dumps(event.get("tool_input") or {}).lower()
        if event.get("tool_name") in FILE_TOOLS + ("Bash",) and "memory" in blob:
            print(f"BLOCKED by bug-ledger memory guard: the guard crashed while judging this write "
                  f"({type(exc).__name__}: {exc}). Memory writes fail closed; use the ledger for bug status.",
                  file=sys.stderr)
            return 2
        return 0


if __name__ == "__main__":
    sys.exit(main())
