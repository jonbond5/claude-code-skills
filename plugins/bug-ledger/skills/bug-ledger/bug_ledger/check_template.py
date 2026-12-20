"""Bug-ledger consistency check. SELF-CONTAINED: Python standard library + pytest only.

This one file is BOTH the check that the CLI runs (`python -m bug_ledger check`) AND the file that
`python -m bug_ledger install REPO` copies, byte for byte, into a target repo as
`tests/test_bug_ledger.py`. It must therefore never import `bug_ledger`, and must not need git or
anything under ~/.claude, so it runs wherever the target repo's tests run (containers included).

Status is DERIVED from each entry's reproducer, never asserted:
  * reproduced / patched : OPEN while the reproducer FAILS; red if it PASSES (stale open).
  * closed-fixed         : reproducer must PASS; red if it FAILS (regression).
  * candidate / closed-* : reproducer is not run.
A VERDICT exists only when exactly ONE test ran and its CALL phase passed or failed. Setup/teardown
errors, skips, xfail/xpass, 0 or >1 selected, and collection errors are ERRORS ("cannot judge"): the
check goes red loudly and never reads them as stale-open or regression. A failing pytest reproducer is
also pinned to the exception class recorded by `reproduce`; a different class is an ERROR.
Command reproducers must carry `fails_with` (a regex): FAIL = non-zero exit AND output matches.
When git is usable the check also compares each entry with its version at HEAD: history must only be
extended, and a committed entry file may not vanish without a tombstone (.ledger/tombstones/ID.json).
It also fails on: a removed reproducer, a reproducer whose source no longer matches its fingerprint,
reproducer/evidence edited after recording (seal mismatch), and malformed entries.

COST: every reproducer of a reproduced/patched/closed-fixed entry is one subprocess run. The test
prints "N reproducers -> N subprocess runs" so the cost is never hidden.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

GUARD_ENV = "BUG_LEDGER_CHECK_ACTIVE"  # set in every reproducer subprocess: no recursion
LEDGER_DIR = ".ledger"
BUGS_SUBDIR = "bugs"
STATES = (
    "candidate", "reproduced", "patched", "closed-fixed",
    "closed-unconfirmed", "closed-duplicate", "closed-wontfix",
)
RUN_STATES = ("reproduced", "patched", "closed-fixed")  # states whose reproducer is executed
OPEN_STATES = ("reproduced", "patched")
CLASSES = ("defect", "latent", "hardening")
ID_RE = re.compile(r"^B-\d{8}-[0-9a-f]{6}$")
PASS, FAIL, ERROR = "PASS", "FAIL", "ERROR"
CHECK_VERSION = "r14-2"            # bumped whenever the shipped check changes: `check` refuses an installed copy that differs
DEFAULT_TIMEOUT = 300


def ledger_cmd(skill_dir=None) -> str:
    """The ONE place that renders how to run the ledger CLI in a message: `PYTHONPATH=<absolute skill dir> python3 -m
    bug_ledger`, which works from ANY directory (a bare `python -m bug_ledger` fails with ModuleNotFoundError anywhere but
    the skill dir). The dir comes from where this package actually is (its own __file__). The installed copy of this file
    lives in a target repo, not in the package: it then uses the package if it is importable, else $BUG_LEDGER_SKILL_DIR,
    else prints the placeholder `<skill dir>` (honest: a placeholder, never a guessed path)."""
    d = skill_dir
    if d is None:
        here = Path(__file__).resolve().parent
        if here.name == "bug_ledger" and (here / "cli.py").is_file():
            d = str(here.parent)
    if d is None:
        env = os.environ.get("BUG_LEDGER_SKILL_DIR", "")
        if env and (Path(env) / "bug_ledger" / "cli.py").is_file():
            d = str(Path(env).resolve())
    if d is None:
        try:
            import importlib.util
            spec = importlib.util.find_spec("bug_ledger")
            if spec and spec.origin and (Path(spec.origin).parent / "cli.py").is_file():
                d = str(Path(spec.origin).resolve().parent.parent)
        except (ImportError, ValueError):
            pass
    if d is None:
        return "PYTHONPATH=<skill dir> python3 -m bug_ledger"
    return f"PYTHONPATH={shlex.quote(str(d))} python3 -m bug_ledger"


LEDGER_CMD = ledger_cmd()


def _checker_hash() -> str:
    """Hash of THIS file: a cached tombstone verdict is only valid for the checker that produced it."""
    try:
        return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:10]
    except OSError:
        return "unknown"
TOMBSTONES_SUBDIR = "tombstones"
ATTEST_SUBDIR = "attestations"
# Reproducers run in PARALLEL (default min(4, CPUs); knob BUG_LEDGER_WORKERS=N). An entry flagged `serial: true`
# (a reproducer that shares a database or another global resource) runs alone, after the parallel batch.
RUN_ENV = "BUG_LEDGER_RUN"      # "1" in every reproducer run: the guard in a reproducer file skips unless it is set
ENV_WARNINGS = []   # malformed knobs fall back to defaults WITH a warning shown in the report notes


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "")
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        ENV_WARNINGS.append(f"{name}={raw!r} is not an integer; using {default}")
        return default


DEFAULT_WORKERS = _env_int("BUG_LEDGER_WORKERS", max(1, min(4, os.cpu_count() or 1)))
CONFIG_FILE = "config.json"          # .ledger/config.json: {"exclusive_fixtures": ["name", ...]}
EXCLUSIVE_ENV = "BUG_LEDGER_EXCLUSIVE_FIXTURES"          # comma list, added to the config
TOMBSTONES_SINCE_ENV = "BUG_LEDGER_TOMBSTONES_SINCE"     # a git ref: only tombstones added AFTER it are re-validated


# --------------------------------------------------------------------------- fingerprints
def _norm_source(text: str) -> str:
    return "\n".join(line.rstrip() for line in textwrap.dedent(text).strip("\n").splitlines())


def fingerprint_command(command: str) -> str:
    return hashlib.sha256(command.strip().encode()).hexdigest()


def _binders(stmts, name: str) -> int:
    """How many statements at this scope (descending into if/try/with/for/while, not defs) bind `name`."""
    n = 0
    for st in stmts:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            n += st.name == name
            continue
        targets = []
        if isinstance(st, ast.Assign):
            targets = st.targets
        elif isinstance(st, (ast.AnnAssign, ast.AugAssign)):
            targets = [st.target]
        elif isinstance(st, (ast.Import, ast.ImportFrom)):
            n += sum((a.asname or a.name.split(".")[0]) == name for a in st.names)
        elif isinstance(st, (ast.For, ast.AsyncFor)):
            targets = [st.target]
        for t in targets:
            n += sum(isinstance(x, ast.Name) and x.id == name for x in ast.walk(t))
        for field in ("body", "orelse", "finalbody"):
            n += _binders(getattr(st, field, []) or [], name) if not isinstance(
                st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else 0
        for h in getattr(st, "handlers", []) or []:
            n += _binders(h.body, name)
    return n


def fingerprint_pytest(root: Path, nodeid: str):
    """Return (sha256 of the test function's source incl. decorators, None) or (None, reason).
    A name bound more than once at its scope is SHADOWED (pytest would run the last binding): no fingerprint."""
    parts = nodeid.split("::")
    if len(parts) < 2:
        return None, f"node id {nodeid!r} has no '::<test name>' part"
    path = (Path(root) / parts[0])
    if not path.is_file():
        return None, f"test file {parts[0]} does not exist"
    names = [p.split("[", 1)[0] for p in parts[1:]]
    try:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        return None, f"cannot parse {parts[0]}: {exc}"
    scope = tree.body
    node = None
    for name in names:
        count = _binders(scope, name)
        if count > 1:
            return None, f"shadowed: {name} is bound {count} times in {parts[0]} (pytest runs the last binding)"
        node = next((n for n in scope if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.name == name), None)
        if node is None:
            return None, f"{name} not found in {parts[0]} (or not a plain def)"
        scope = getattr(node, "body", [])
    if isinstance(node, ast.ClassDef):
        return None, f"{nodeid} names a class, not a test function"
    blob = json.dumps({"test": ast.dump(node), "module": _module_context(tree)}, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest(), None


def list_test_defs(tree) -> list:
    """Qualified names (`name` or `Class::name`) of every function whose name starts with `test`, at module level
    or in any class body (never nested in a function): everything pytest could collect, and more."""
    out = []

    def walk(stmts, prefix):
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)) and st.name.startswith("test"):
                out.append(prefix + st.name)
            elif isinstance(st, ast.ClassDef):
                walk(st.body, prefix + st.name + "::")
    walk(tree.body, "")
    return out


def dedicated_problem(root: Path, nodeid: str):
    """None when the node's file is a DEDICATED reproducer file (exactly one test function: the target), else the
    reason it is not. Fixtures, helpers and imports may sit beside the target; other tests may not."""
    parts = nodeid.split("::")
    try:
        tree = ast.parse((Path(root) / parts[0]).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        return f"cannot parse {parts[0]}: {exc}"
    names = list_test_defs(tree)
    want = "::".join(p.split("[", 1)[0] for p in parts[1:])
    others = [n for n in names if n != want]
    if want not in names:
        return f"{want} is not a test function (its name must start with `test`) in {parts[0]}"
    if others:
        return (f"{parts[0]} holds {len(others)} other test function(s) ({', '.join(others[:4])}"
                f"{', ...' if len(others) > 4 else ''})")
    return None


def _module_context(tree) -> list:
    """AST dumps of the WHOLE module (comments and whitespace do not exist in an AST). A reproducer lives in a
    DEDICATED file (one test function), so every statement of the file is part of the reproducer: fixtures,
    autouse hooks, helpers, imports, constants. Nothing is excluded, so there is no reach analysis to defeat."""
    return [ast.dump(st) for st in tree.body]


def conftest_hashes(root: Path, nodeid: str) -> dict:
    """sha256 of every conftest.py / __init__.py on the path from the repo root to the reproducer's directory, the
    test-infrastructure modules it imports (transitively) and pytest's configuration: the environment it runs in."""
    out, d = {}, Path(root)
    for part in [None] + list(Path(nodeid.split("::")[0]).parent.parts):
        if part is not None:
            d = d / part
        for fname in ("conftest.py", "__init__.py"):
            f = d / fname
            if f.is_file():
                try:
                    out[f.relative_to(root).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
                except (OSError, ValueError):
                    pass
    out.update(_helper_hashes(root, nodeid))
    out.update(config_hashes(root))
    return out


# A module counts as test support when it lives in a test directory (the reproducer's own directory tree, or one that
# holds a conftest.py on the way to it), is imported by a conftest.py, or sits in a directory that NAMES test support.
# Directory names only: a FILE called harness_x.py in src/ is code under test (reviewer: 11/538 src modules of one large project).
TEST_INFRA_DIRS = frozenset({"tests", "test", "testing", "testsupport", "test_support", "fixtures", "fixture",
                             "helpers", "mocks", "mock", "support", "plugins"})
MAX_MODULES = 300


def _imports_of(path: Path):
    """[(module name, level)] imported by one file (import, from-import with its names, import_module/reload strings)."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return []
    mods = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [(a.name, 0) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if base:
                mods.append((base, n.level))
            mods += [((base + "." if base else "") + a.name, n.level) for a in n.names]
        elif isinstance(n, ast.Call) and (getattr(n.func, "attr", None) or getattr(n.func, "id", None)) in (
                "import_module", "__import__", "reload"):
            mods += [(c.value, 0) for c in ast.walk(n) if c is not n and isinstance(c, ast.Constant)
                     and isinstance(c.value, str)]
    return mods


def _resolve_module(root: Path, here: Path, name: str, level: int):
    parts = name.split(".") if name else []
    bases = [here.parent] if level else [Path(root), here.parent]
    for _ in range(max(0, level - 1)):
        bases = [b.parent for b in bases]
    for b in bases:
        for cand in (b.joinpath(*parts).with_suffix(".py"), b.joinpath(*parts, "__init__.py")):
            try:
                if parts and cand.is_file() and Path(root).resolve() in cand.resolve().parents:
                    return cand
            except OSError:
                pass
    return None


def _helper_hashes(root: Path, nodeid: str) -> dict:
    """sha256 of the test-infrastructure modules the reproducer (and the conftest.py files above it) import,
    TRANSITIVELY through every in-repo module. Classification (see TEST_INFRA_DIRS): inside a test directory, reached
    from a conftest.py, or in a directory named as test support. Never the code under test (a fix edits that on
    purpose). It is a heuristic, documented as one."""
    out, root = {}, Path(root).resolve()
    test = (root / nodeid.split("::")[0]).resolve()
    tdir = test.parent
    conftests, d = [], root
    for part in [None] + list(Path(nodeid.split("::")[0]).parent.parts):
        if part is not None:
            d = d / part
        f = d / "conftest.py"
        if f.is_file():
            conftests.append(f.resolve())
    test_dirs = {tdir} | {c.parent for c in conftests if c.parent != root}
    seen = {test}
    queue = [(test, False)] + [(c, True) for c in conftests]
    while queue and len(seen) < MAX_MODULES:
        here, from_conftest = queue.pop()
        for name, level in _imports_of(here):
            f = _resolve_module(root, here, name, level)
            if f is None or f.resolve() in seen:
                continue
            f = f.resolve()
            seen.add(f)
            queue.append((f, from_conftest))
            try:
                rel = f.relative_to(root).as_posix()
                infra = from_conftest or any(td == f.parent or td in f.parents for td in test_dirs) \
                    or bool(set(rel.split("/")[:-1]) & TEST_INFRA_DIRS)
                if infra:
                    out[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
            except (OSError, ValueError):
                pass
    return out


def config_hashes(root: Path) -> dict:
    """sha256 of pytest's configuration, however it is spelled: pytest.ini, pytest.toml, .pytest.toml, anything under
    `tool.pytest` in pyproject.toml (the pytest-9 native table, `ini_options`, dotted keys: the file is PARSED, so the
    spelling does not matter), [tool:pytest] in setup.cfg, [pytest] in tox.ini. addopts, plugins, markers and
    asyncio mode all change what a reproducer runs under."""
    out, root = {}, Path(root)
    for fname in ("pytest.ini", "pytest.toml", ".pytest.toml"):
        f = root / fname
        if f.is_file():
            out[f"pytest-config:{fname}"] = hashlib.sha256(f.read_bytes()).hexdigest()
    f = root / "pyproject.toml"
    if f.is_file():
        try:
            import tomllib
            data = tomllib.loads(f.read_text(encoding="utf-8")).get("tool", {}).get("pytest")
            if data is not None:
                out["pytest-config:pyproject.toml"] = hashlib.sha256(
                    json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
        except ImportError:                                  # Python < 3.11: hash every line that mentions pytest
            keep = [l.rstrip() for l in f.read_text(encoding="utf-8", errors="replace").splitlines()
                    if "pytest" in l]
            if keep:
                out["pytest-config:pyproject.toml"] = hashlib.sha256("\n".join(keep).encode()).hexdigest()
        except (OSError, ValueError):
            out["pytest-config:pyproject.toml"] = hashlib.sha256(f.read_bytes()).hexdigest()   # unparsable: whole file
    import configparser
    for fname, section in (("setup.cfg", "tool:pytest"), ("tox.ini", "pytest")):
        f = root / fname
        if not f.is_file():
            continue
        cp = configparser.RawConfigParser(strict=False)
        try:
            cp.read_string(f.read_text(encoding="utf-8", errors="replace"))
            if cp.has_section(section):
                out[f"pytest-config:{fname}"] = hashlib.sha256(
                    json.dumps(dict(cp.items(section)), sort_keys=True).encode()).hexdigest()
        except (configparser.Error, OSError):
            out[f"pytest-config:{fname}"] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def _guaranteed_run(parsed) -> int:
    """Length of the longest run of consecutive literal characters that EVERY match of the parsed regex contains
    (alternation: the minimum over branches; optional or repeated-zero parts and character classes guarantee 0)."""
    import re as _re
    sre = getattr(_re, "_parser", None)
    if sre is None:                                                  # Python < 3.11
        import sre_parse as sre
    C = sre.__dict__
    best, run = 0, 0
    for op, av in parsed:
        name = str(op)
        if name == "LITERAL":
            run += 1
            best = max(best, run)
            continue
        run = 0
        if name == "SUBPATTERN":
            best = max(best, _guaranteed_run(av[-1]))
        elif name == "BRANCH":
            best = max(best, min((_guaranteed_run(br) for br in av[1]), default=0))
        elif name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            if av[0] >= 1:
                best = max(best, _guaranteed_run(av[2]))
        elif name == "ATOMIC_GROUP":
            best = max(best, _guaranteed_run(av))
    return best


def literal_chars(pattern: str) -> int:
    """Longest run of literal characters that every match of the regex must contain (0 for an invalid pattern)."""
    import re as _re
    sre = getattr(_re, "_parser", None)
    if sre is None:
        import sre_parse as sre
    try:
        return _guaranteed_run(sre.parse(pattern))
    except Exception:  # noqa: BLE001
        return 0


MIN_LITERALS = 8


def locate_test(root: Path, nodeid: str):
    """(real file path, acceptable first-line numbers) of the test the file's AST says nodeid names."""
    parts = nodeid.split("::")
    path = Path(root) / parts[0]
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None, set()
    scope, node = tree.body, None
    for name in [p.split("[", 1)[0] for p in parts[1:]]:
        node = next((n for n in scope if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.name == name), None)
        if node is None:
            return None, set()
        scope = getattr(node, "body", [])
    return os.path.realpath(path), {node.lineno, min([node.lineno] + [d.lineno for d in node.decorator_list])}


def fingerprint_reproducer(root: Path, kind: str, target: str):
    if kind == "pytest":
        return fingerprint_pytest(root, target)
    if kind == "command":
        return fingerprint_command(target), None
    return None, f"unknown reproducer kind {kind!r}"


def compute_seal(entry: dict) -> str:
    """Tripwire over the parts an agent must never edit: reproducer + evidence (+ id)."""
    blob = json.dumps({"id": entry.get("id"), "reproducer": entry.get("reproducer"),
                       "evidence": entry.get("evidence")}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


# --------------------------------------------------------------------------- processes and temporary worktrees
class WorktreeError(Exception):
    """A temporary git worktree could not be made (no git, no commit)."""


_LIVE_GROUPS = set()     # process groups of reproducer runs in flight
_ABORT = threading.Event()   # set by the session brief when its time budget runs out: no new subprocess is started
_RUNS = [0]              # subprocess runs started by this process (the cost line reports the real number)
_RUNS_LOCK = threading.Lock()
# A reproducer run is started through this tiny wrapper (Linux): PR_SET_PDEATHSIG(SIGKILL), then exec. If the ledger
# process is SIGKILLed (a tool timeout, the OOM killer) the run dies with it instead of outliving it.
_WRAP = ("import ctypes, os, signal, sys\n"
         "try:\n    ctypes.CDLL(None).prctl(1, int(signal.SIGKILL))\nexcept Exception:\n    pass\n"
         "if os.getppid() != int(sys.argv[1]):\n    os._exit(1)\n"
         "os.execvp(sys.argv[2], sys.argv[2:])\n")
_LIVE_TREES = []         # [(repo root, temp dir)] of temporary worktrees in use
_LIVE_TMP = set()        # run temp dirs (pyc prefix, probe) of reproducer runs in flight: removed on SIGTERM too


def _kill_group(pgid) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass


def _drop_tree(root, tmp) -> None:
    subprocess.run(["git", "worktree", "remove", "--force", str(Path(tmp) / "wt")], cwd=str(root), capture_output=True)
    subprocess.run(["git", "worktree", "prune"], cwd=str(root), capture_output=True)
    shutil.rmtree(tmp, ignore_errors=True)


def _cleanup_live() -> None:
    for g in list(_LIVE_GROUPS):
        _kill_group(g)
    for root, tmp in list(_LIVE_TREES):
        _drop_tree(root, tmp)
    for d in list(_LIVE_TMP):
        shutil.rmtree(d, ignore_errors=True)


@contextlib.contextmanager
def cleanup_on_signals():
    """While active, SIGTERM and SIGHUP (a tool timeout, a closed terminal) kill the reproducer process groups still
    running and remove the temporary worktrees, then die of the signal as usual. SIGINT already unwinds through the
    `finally` blocks. Only installed in the main thread, and only over the default disposition."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    old = {}

    def handler(signum, frame):
        _cleanup_live()
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            if signal.getsignal(sig) == signal.SIG_DFL:
                old[sig] = signal.signal(sig, handler)
        except (ValueError, OSError):
            pass
    try:
        yield
    finally:
        for sig, h in old.items():
            try:
                signal.signal(sig, h)
            except (ValueError, OSError):
                pass


def _run_group(cmd, shell: bool, cwd: str, env: dict, timeout: int):
    """subprocess.run in its OWN process group, so a timeout, an interrupt or a signal to this process kills every
    descendant (an orphan pytest keeps running otherwise)."""
    if _ABORT.is_set():
        raise OSError("aborted: the time budget ran out")
    argv = ["/bin/sh", "-c", cmd] if shell else list(cmd)
    if sys.platform.startswith("linux"):
        argv = [sys.executable, "-I", "-S", "-c", _WRAP, str(os.getpid()), *argv]
    with _RUNS_LOCK:
        _RUNS[0] += 1
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True)
    _LIVE_GROUPS.add(p.pid)
    try:
        out, err = p.communicate(timeout=timeout)
    except BaseException:
        _kill_group(p.pid)
        try:
            p.communicate(timeout=5)
        except Exception:
            pass
        raise
    finally:
        _LIVE_GROUPS.discard(p.pid)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (OSError, ValueError):
        return True
    return True


def prune_stale_worktrees(root) -> int:
    """Remove temporary ledger worktrees (and temp dirs) whose owning process is gone (a SIGKILL, a crash): run at the
    start of every ledger command. -> how many were removed."""
    n = 0
    out = _git(root, "worktree", "list", "--porcelain") or ""
    for line in out.splitlines():
        if line.startswith("worktree "):
            tmp = Path(line[9:]).parent
            if tmp.name.startswith("bug-ledger-wt-") and not _owner_alive(tmp):
                _drop_tree(root, tmp)
                n += 1
    for tmp in Path(tempfile.gettempdir()).glob("bug-ledger-wt-*"):
        if tmp.is_dir() and not _owner_alive(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
            n += 1
    if n:
        _git(root, "worktree", "prune")
    return n


def _owner_alive(tmp: Path) -> bool:
    try:
        return _pid_alive((tmp / "owner").read_text().strip())
    except (OSError, ValueError):
        return False


_SKIP_DIRS = frozenset({".git", "__pycache__", ".pytest_cache", ".mypy_cache"})


@contextlib.contextmanager
def snapshot_worktree(root, ref=None):
    """A temporary `git worktree` of HEAD with the user's uncommitted changes (tracked edits, deletions, untracked
    files) copied over, and the git-IGNORED top-level entries (a local settings module or data directory a conftest
    imports) SYMLINKED in, so a reproducer version runs against exactly the code `fix` is judging. Symlinks, not
    copies: no secret is duplicated and there is no size or count cap. Consequence, by design: a reproducer that
    WRITES into an ignored path writes into the user's own tree. `.git`, `__pycache__`, `.pytest_cache` and
    `.mypy_cache` are never linked. The tracked and untracked-but-not-ignored files of the user's tree are never
    written to; the worktree is removed afterwards, also on SIGTERM/SIGHUP (see cleanup_on_signals) and, after a
    SIGKILL, by prune_stale_worktrees. With `ref` the tree is that COMMIT exactly (no uncommitted changes): the
    deterministic way to re-judge something against the code as it was when it was recorded."""
    root = Path(root)
    if _git(root, "rev-parse", "--verify", "-q", "HEAD") is None:
        raise WorktreeError("running an earlier reproducer version needs a git repository with a commit")
    tmp = Path(tempfile.mkdtemp(prefix="bug-ledger-wt-"))
    (tmp / "owner").write_text(str(os.getpid()))
    wt = tmp / "wt"
    _LIVE_TREES.append((root, tmp))
    try:
        r = subprocess.run(["git", "worktree", "add", "--detach", "-q", str(wt), ref or "HEAD"], cwd=str(root),
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise WorktreeError(f"could not create a temporary git worktree ({r.stderr.strip()[:200]})")

        def z(*args):
            return subprocess.run(["git", *args, "-z"], cwd=str(root), capture_output=True, text=True).stdout.split("\0")
        top = (_git(root, "rev-parse", "--show-toplevel") or "").strip()
        sub = os.path.relpath(str(root.resolve()), str(Path(top).resolve())) if top else "."
        for rel in ([] if ref else filter(None, z("diff", "HEAD", "--name-only") + z("ls-files", "-o", "--exclude-standard", "--full-name"))):
            src, dst = Path(top) / rel, wt / rel
            if src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            elif dst.exists():
                dst.unlink()
        for rel in filter(None, z("ls-files", "-o", "-i", "--exclude-standard", "--directory", "--full-name")):
            rel = rel.rstrip("/")
            if set(Path(rel).parts) & _SKIP_DIRS:
                continue
            src, dst = Path(top) / rel, wt / rel
            if os.path.lexists(dst) or not os.path.lexists(src):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(src, dst)
        yield wt / sub if sub != "." else wt
    finally:
        _drop_tree(root, tmp)
        try:
            _LIVE_TREES.remove((root, tmp))
        except ValueError:
            pass


# --------------------------------------------------------------------------- running reproducers
# Tiny pytest plugin, written to a temp dir per run: records per-PHASE outcomes (setup/call/teardown),
# the number of tests selected AFTER marker deselection, and collection errors. A pytest exit code
# cannot tell a failing test from a setup error, so it is never used as the verdict.
PROBE_SOURCE = """\
import json, os, sys, pytest
_S = {"collected": None, "collect_errors": 0, "phases": {}}
def pytest_collection_finish(session):
    import inspect
    _S["collected"] = len(session.items)
    locs = []
    for it in session.items:
        try:
            fn = inspect.unwrap(it.obj)
            fn = getattr(fn, "__func__", fn)
            code = fn.__code__
            locs.append([os.path.realpath(code.co_filename), code.co_firstlineno])
        except Exception:
            locs.append(None)
    _S["locations"] = locs
    _S["markers"] = [sorted({m.name for m in it.iter_markers()}) for it in session.items]
def pytest_collectreport(report):
    if report.failed:
        _S["collect_errors"] += 1
@pytest.hookimpl(hookwrapper=True)
def pytest_pycollect_makeitem(collector, name, obj):
    out = yield
    res = out.get_result()                       # called for EVERY name in the module, selected or not
    for r in ([] if res is None else (res if isinstance(res, list) else [res])):
        _S.setdefault("seen", []).append([getattr(r, "nodeid", ""), hasattr(r, "runtest")])
def _rel(path):
    try:
        r = os.path.relpath(os.path.realpath(path), os.getcwd())
    except Exception:
        return None
    return None if r.startswith("..") else r.replace(os.sep, "/")
def _skip_file(fn):
    low = fn.replace(os.sep, "/")
    if fn.startswith("<") or "importlib" in low or "/site-packages/" in low or "/dist-packages/" in low:
        return True
    import sysconfig
    for k in ("stdlib", "platstdlib"):
        p = sysconfig.get_paths().get(k)
        if p and os.path.realpath(fn).startswith(os.path.realpath(p) + os.sep):
            return True
    return False
def _modfile(name):
    f = getattr(sys.modules.get(name), "__file__", None)
    return _rel(f) if f else None
def _missing(exc):
    import types
    if isinstance(exc, ImportError):
        nm, frm = getattr(exc, "name", None), getattr(exc, "name_from", None)
        if not nm:
            return {"kind": None}
        if frm:
            return {"kind": "name", "name": frm, "owner_module": nm,
                    "candidates": [{"file": _rel(exc.path) if getattr(exc, "path", None) else _modfile(nm), "qualname": frm}]}
        return {"kind": "module", "name": nm, "owner_module": nm, "candidates": []}
    if isinstance(exc, AttributeError):
        nm = getattr(exc, "name", None)
        if not nm or not hasattr(exc, "obj"):
            return {"kind": None}
        obj = exc.obj
        if isinstance(obj, types.ModuleType):
            f = getattr(obj, "__file__", None)
            return {"kind": "attr", "name": nm, "owner_module": obj.__name__,
                    "candidates": [{"file": _rel(f) if f else None, "qualname": nm}]}
        cls = obj if isinstance(obj, type) else type(obj)
        cands = []
        for c in cls.__mro__:
            if c is object or "<locals>" in c.__qualname__:
                continue
            cands.append({"file": _modfile(c.__module__), "qualname": c.__qualname__ + "." + nm})
        return {"kind": "attr", "name": nm, "owner_module": cls.__module__, "candidates": cands}
    if isinstance(exc, NameError):
        return {"kind": "global", "name": getattr(exc, "name", None), "owner_module": None, "candidates": []}
    return {"kind": None}
def _describe(exc, tb, home):
    inner = None
    t = tb
    while t is not None:
        fn = os.path.realpath(t.tb_frame.f_code.co_filename)
        if not _skip_file(fn):
            inner = fn
        t = t.tb_next
    out = {"type": type(exc).__name__, "frame": ("reproducer" if inner and home and inner == home
                                                 else ("deeper" if inner else "unknown")),
           "frame_file": _rel(inner) if inner else None}
    try:
        out.update(_missing(exc))
    except Exception:
        out["kind"] = None
    return out
import _pytest.nodes as _pn
_orig_repr_failure = _pn.Collector.repr_failure
def _repr_failure(self, excinfo):
    try:
        x = excinfo.value
        while isinstance(x, _pn.Collector.CollectError) and (x.__cause__ or x.__context__):
            x = x.__cause__ or x.__context__
        _S.setdefault("collect_failures", []).append(
            _describe(x, x.__traceback__, os.path.realpath(str(getattr(self, "path", "")))))
    except Exception:
        pass
    return _orig_repr_failure(self, excinfo)
_pn.Collector.repr_failure = _repr_failure
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    out = yield
    rep = out.get_result()
    _S["phases"].setdefault(item.nodeid, {})[call.when] = {
        "outcome": rep.outcome, "xfail": hasattr(rep, "wasxfail"),
        "exc": call.excinfo.typename if call.excinfo is not None else None,
        "mro": [c.__name__ for c in call.excinfo.type.__mro__] if call.excinfo is not None else [],
        "errno": getattr(call.excinfo.value, "errno", None) if call.excinfo is not None else None,
        "failure": (_describe(call.excinfo.value, call.excinfo.tb, os.path.realpath(str(item.path)))
                    if call.excinfo is not None and call.when in ("call", "setup") else None)}
def pytest_sessionfinish(session):
    loc = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if f and f.endswith(".py") and not _skip_file(f):
            r = _rel(f)
            if r:
                loc.add(r)
    _S["local_files"] = sorted(loc)
    with open(os.environ["BUG_LEDGER_PROBE_OUT"], "w") as fh:
        json.dump(_S, fh)
"""


class Result:
    """verdict in PASS/FAIL/ERROR; signature = exception class of a failing pytest call phase."""
    def __init__(self, verdict, rc=None, output="", signature=None, why=""):
        self.verdict, self.rc, self.output, self.signature, self.why = verdict, rc, output, signature, why
        self.siblings = []      # other tests/containers pytest itself collected from the reproducer's file
        self.markers = []       # marker names on the collected reproducer
        self.failure = None     # structured description of the raised exception (see probe_failure), pytest only
        self.imported = []      # repo-relative .py files the run imported (pytest only)


# Exceptions that say "the ENVIRONMENT is broken", not "the code under test is wrong". Raised inside a test body
# they are NOT a verdict unless `reproduce --expect-exception CLASS` recorded them on purpose.
ENV_EXC_NAMES = frozenset({
    "gaierror", "herror", "timeout", "TimeoutError", "ConnectionError", "ConnectionRefusedError",
    "ConnectionResetError", "ConnectionAbortedError", "BrokenPipeError",
    # database: connection-level classes ONLY (never DBAPIError, IntegrityError, ProgrammingError, DataError:
    # those are raised by real code bugs)
    "OperationalError", "InterfaceError", "DisconnectionError", "ServerSelectionTimeoutError",
    "CannotConnectNowError", "AutoReconnect", "NetworkTimeout",
    "ConnectTimeout", "ReadTimeout", "ConnectError", "ProtocolError", "ClientConnectorError", "ClientOSError",
    "ServerDisconnectedError", "URLError", "TimeoutExpired", "Timeout", "TimeoutException", "PoolTimeout",
    "WriteTimeout", "NetworkError", "ConnectionClosed", "NewConnectionError", "MaxRetryError", "ProxyError",
    "SSLError", "SSLZeroReturnError", "RemoteDisconnected", "IncompleteRead", "ChunkedEncodingError",
    "ServerTimeoutError"})
ENV_ERRNOS = frozenset({101, 104, 110, 111, 112, 113, 98, 99, -2, -3, -5, -9})   # net unreachable/reset/timeout/refused/EAI_*


def is_env_exception(mro, errno) -> bool:
    if any(n in ENV_EXC_NAMES for n in mro):
        return True
    return "OSError" in mro and errno in ENV_ERRNOS and "FileNotFoundError" not in mro


def pytest_argv(nodeid: str) -> list:
    # The project's own addopts stay (asyncio mode, plugins...). Only marker deselection is overridden:
    # a later `-m ""` beats an addopts `-m "not slow"`, so a marked reproducer still runs.
    return [sys.executable, "-m", "pytest", nodeid, "-x", "-q", "--no-header", "--tb=short",
            "-p", "no:cacheprovider", "-p", "_bug_ledger_probe", "-m", ""]


def judge_probe(probe, reproducer=None, root=None):
    """(verdict, signature, why) from the probe report. Only a call-phase pass/fail is a verdict."""
    reproducer = reproducer or {}
    if not isinstance(probe, dict):
        return ERROR, None, "pytest produced no probe report (crash, usage error or plugin failure)"
    if probe.get("collect_errors"):
        return ERROR, None, f"{probe['collect_errors']} collection error(s)"
    if probe.get("collected") != 1:
        return ERROR, None, f"{probe.get('collected')} tests selected; a reproducer must select exactly 1"
    if reproducer.get("fingerprint") and root is not None:   # the test pytest COLLECTED must be the fingerprinted one
        locs = probe.get("locations") or [None]
        want_file, want_lines = locate_test(root, reproducer["target"])
        if not locs[0] or want_file is None or locs[0][0] != want_file or locs[0][1] not in want_lines:
            return ERROR, None, ("changed: the test pytest collected is not the one that was fingerprinted "
                                 "(shadowed or rebound name, or a wrapper replaced it)")
    phases = list(probe.get("phases", {}).values())
    if len(phases) != 1:
        return ERROR, None, "the selected test did not run"
    ph = phases[0]
    setup, call, down = ph.get("setup"), ph.get("call"), ph.get("teardown")
    if setup and setup["outcome"] == "skipped":
        return ERROR, None, (f"skipped: the reproducer did not run (a skip marker or skipif condition holds; with "
                             f"{RUN_ENV}=1 set by the ledger, its own skipif guard must not skip). A skipped "
                             f"reproducer is never a pass")
    if not setup or setup["outcome"] != "passed":
        return ERROR, None, f"setup phase {setup['outcome'] if setup else 'missing'} (fixture error or skip)"
    if call is None:
        return ERROR, None, "call phase did not run"
    if any(p and p.get("xfail") for p in (setup, call, down)):
        return ERROR, None, "xfail/xpass is not a verdict"
    if call["outcome"] == "skipped":
        return ERROR, None, "skipped: the reproducer skipped itself while running. A skipped reproducer is never a pass"
    if call["outcome"] not in ("passed", "failed"):
        return ERROR, None, f"call phase {call['outcome']} (skipped)"
    if down is None or down["outcome"] != "passed":
        return ERROR, None, "teardown phase did not pass"
    if call["outcome"] == "passed":
        return PASS, None, ""
    if not call.get("exc"):
        return ERROR, None, "call failed without an exception (strict xpass?)"
    expected = reproducer.get("expected_exception")
    mro = call.get("mro") or []
    if is_env_exception(mro, call.get("errno")) \
            and not (reproducer.get("environmental_ok") and expected and (call["exc"] == expected or expected in mro)):
        return ERROR, None, (f"environment-type exception {call['exc']} raised inside the test body "
                             f"(network/DB/timeout): that says the environment is broken, not that the code is wrong")
    return FAIL, call["exc"], ""


def probe_failure(probe):
    """The structured exception description the probe recorded for the reproducer's failing call phase or its
    collection error (type, which frame raised it, and the missing object taken from the exception's attributes), or None."""
    if not isinstance(probe, dict):
        return None
    for ph in (probe.get("phases") or {}).values():
        for when in ("call", "setup"):
            f = (ph.get(when) or {}).get("failure")
            if isinstance(f, dict):
                return f
    cf = probe.get("collect_failures")
    return cf[0] if isinstance(cf, list) and cf and isinstance(cf[0], dict) else None


def _with(res, siblings, markers, failure=None):
    res.siblings, res.markers, res.failure = siblings, markers, failure
    return res


def probe_markers(probe) -> list:
    m = probe.get("markers") if isinstance(probe, dict) else None
    return list(m[0]) if m and isinstance(m[0], list) else []


def probe_siblings(probe, target: str) -> list:
    """Node ids pytest itself collected from the reproducer's FILE that are not the target (or a container of it):
    the dedicated-file rule enforced by pytest's own collection, not by reading the source (an alias, a def under
    `if`, an imported test, `exec`, a generated class all show up here)."""
    if not isinstance(probe, dict):
        return []
    parts = target.split("::")
    base = "::".join([parts[0]] + [p.split("[", 1)[0] for p in parts[1:]])
    out = []
    for nid, _is_item in probe.get("seen") or []:
        nb = "::".join(x.split("[", 1)[0] if i else x for i, x in enumerate(str(nid).split("::")))
        if "::" not in nb or nb.split("::")[0] != parts[0]:
            continue
        if nb == base or base.startswith(nb + "::"):
            continue
        out.append(str(nid))
    return out


def run_reproducer(root: Path, reproducer: dict, timeout: int = DEFAULT_TIMEOUT, guard_on: bool = True) -> Result:
    """Run once in a subprocess. ERROR means NO VERDICT (never read as stale or regression). `guard_on=False` runs it
    WITHOUT the BUG_LEDGER_RUN switch, as the project's default suite would (used to prove the skipif guard)."""
    env = dict(os.environ)
    env[GUARD_ENV] = "1"
    if guard_on:
        env[RUN_ENV] = "1"
    else:
        env.pop(RUN_ENV, None)
    kind, target = reproducer["kind"], reproducer["target"]
    tmp = tempfile.mkdtemp(prefix="bug-ledger-")
    _LIVE_TMP.add(tmp)
    try:
        env["PYTHONPYCACHEPREFIX"] = os.path.join(tmp, "pyc")   # never trust a stale .pyc
        if kind == "pytest":
            Path(tmp, "_bug_ledger_probe.py").write_text(PROBE_SOURCE)
            probe_out = Path(tmp, "probe.json")
            env["BUG_LEDGER_PROBE_OUT"] = str(probe_out)
            env["PYTHONPATH"] = tmp + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            # --rootdir: node ids are relative to the LEDGER root even when a pytest config sits above it (monorepo)
            proc = _run_group(pytest_argv(target) + ["--rootdir", str(root)], False, str(root), env, timeout)
            try:
                probe = json.loads(probe_out.read_text())
            except (OSError, ValueError):
                probe = None
            verdict, sig, why = judge_probe(probe, reproducer, root)
            out = (proc.stdout or "") + (proc.stderr or "")
            sibs, marks, fail = probe_siblings(probe, target), probe_markers(probe), probe_failure(probe)
            if verdict == FAIL and reproducer.get("fails_with"):       # the failure must still be THIS failure
                try:
                    hit = re.search(reproducer["fails_with"], out) is not None
                except re.error as exc:
                    return Result(ERROR, proc.returncode, out, why=f"fails_with is not a valid regex ({exc})")
                if not hit:
                    return _with(Result(ERROR, proc.returncode, out, signature=sig,
                                        why=f"the test fails but its output does not match fails_with "
                                            f"{reproducer['fails_with']!r} (a different failure)"), sibs, marks, fail)
            r_ = _with(Result(verdict, proc.returncode, out, sig, why), sibs, marks, fail)
            r_.imported = list((probe or {}).get("local_files") or []) if isinstance(probe, dict) else []
            return r_
        proc = _run_group(target, True, str(root), env, timeout)
        out = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode == 0:
            return Result(PASS, 0, out)
        if proc.returncode in (126, 127):
            return Result(ERROR, proc.returncode, out, why="command could not be executed")
        pattern = reproducer.get("fails_with")
        try:
            matched = bool(pattern) and re.search(pattern, out) is not None
        except re.error as exc:
            return Result(ERROR, proc.returncode, out, why=f"fails_with is not a valid regex ({exc})")
        if not matched:
            return Result(ERROR, proc.returncode, out,
                          why=f"command exited {proc.returncode} but its output does not match fails_with "
                              f"{pattern!r} (a different failure)")
        return Result(FAIL, proc.returncode, out)
    except subprocess.TimeoutExpired:
        return Result(ERROR, None, "", why=f"timed out after {timeout}s")
    except OSError as exc:
        return Result(ERROR, None, "", why=f"could not run: {exc}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        _LIVE_TMP.discard(tmp)


def excerpt(output: str, max_lines: int = 25, max_chars: int = 2000) -> str:
    text = "\n".join(output.strip().splitlines()[-max_lines:])
    return text[-max_chars:]


# --------------------------------------------------------------------------- loading + validation
TARGET_GONE_EXC = frozenset({"ImportError", "ModuleNotFoundError", "AttributeError", "NameError"})


def failure_object(f: dict) -> dict:
    """What `reproduce` records about a target-gone class failure: which frame raised it and what exactly was missing."""
    return {k: f.get(k) for k in ("frame", "kind", "name", "candidates")}


def _own_failure(res, rep) -> bool:
    """True when the failure IS the bug's own recorded failure: the same exception class AND, when the recording kept
    what was missing (`failure_object`), the same missing object raised from the same kind of frame. Never evidence
    of removed code. (A bug recorded as `None has no attribute strip` is not 'the same' as `module has no attribute
    normalise`: the second is a removal the first never was.)"""
    if not (rep is not None and res.verdict == FAIL and res.signature and res.signature == rep.get("failure_signature")):
        return False
    rec = rep.get("failure_object")
    if isinstance(rec, dict) and isinstance(res.failure, dict) and res.signature in TARGET_GONE_EXC:
        return failure_object(res.failure) == rec
    return True


def _gone_class(res):
    """The structured failure when the run died with ImportError, ModuleNotFoundError, AttributeError or NameError,
    else None (a collection error counts: the reproducer file could not be imported)."""
    f = res.failure
    if not isinstance(f, dict) or f.get("type") not in TARGET_GONE_EXC:
        return None
    if res.verdict == FAIL and res.signature in TARGET_GONE_EXC:
        return f
    if res.verdict == ERROR and re.match(r"(\d+ collection error|setup phase failed)", res.why or ""):
        return f
    return None


def target_gone(res, rep=None) -> tuple:
    """(True, error text) when a failing reproducer run says the CODE IT TESTS IS GONE: the run raised ImportError,
    ModuleNotFoundError, AttributeError or NameError (at collection or in the test) and that error was RAISED IN THE
    REPRODUCER'S OWN FRAME: the innermost traceback frame outside importlib, the standard library and site-packages is
    the reproducer file, and the exception's own attributes name what is missing. An error raised deeper (a helper
    removed INSIDE code that still exists) is never removed code, whatever names the reproducer contains. With `rep`,
    the bug's OWN recorded failure signature is never evidence of removed code, in EVERY state."""
    def line(sig):          # the error line pytest prints (`E   AttributeError: ...`), not the traceback furniture
        for l in (res.output or "").splitlines():
            m = re.match(r"^E\s+(\S.*)$", l)
            if m and (not sig or sig in m.group(1)):
                return m.group(1)[:300]
        return excerpt(res.output, 3, 300)
    if _own_failure(res, rep):
        return False, ""
    f = _gone_class(res)
    if f is None or f.get("frame") != "reproducer" or not f.get("kind"):
        return False, ""
    if res.verdict == ERROR:
        return True, f"collection error: {line(None)}"
    return True, line(res.signature)


def deeper_failure(res, rep=None):
    """The structured failure when a target-gone class error was raised INSIDE code that still exists (a frame other
    than the reproducer's own), else None. Such a failure cannot be judged as removal or as the bug."""
    if _own_failure(res, rep):
        return None
    f = _gone_class(res)
    return f if f is not None and f.get("frame") != "reproducer" else None


def run_source(root: Path, rep: dict, timeout: int = DEFAULT_TIMEOUT, ref=None) -> Result:
    """Run a recorded reproducer from its RECORDED source in a temporary worktree (HEAD plus uncommitted changes),
    whatever the file in the tree says: the file may be edited, removed or never committed."""
    if rep.get("kind") == "command":
        return run_reproducer(root, rep, timeout)
    if not isinstance(rep.get("source"), str):
        return Result(ERROR, why="the reproducer has no recorded source to run")
    try:
        with snapshot_worktree(root, ref) as wt:
            dest = Path(wt) / rep["target"].split("::")[0]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(rep["source"], encoding="utf-8")
            return run_reproducer(Path(wt), rep, timeout)
    except WorktreeError as exc:
        return Result(ERROR, why=str(exc))


GUARD_LINES = ('import os\nimport pytest\n\n'
               'pytestmark = [pytest.mark.skipif(os.environ.get("BUG_LEDGER_RUN") != "1", '
               'reason="bug-ledger reproducer: run via python -m bug_ledger check")]')


def default_run_skips(root: Path, reproducer: dict) -> bool:
    """True when the reproducer SKIPS itself in a plain run (no BUG_LEDGER_RUN): the default suite stays green while the
    bug is open. Asserted by running it that way, never by reading the source."""
    res = run_reproducer(root, reproducer, guard_on=False)
    return res.verdict == ERROR and (res.why or "").startswith("skipped")


def find_root(start: Path):
    start = Path(start).resolve()
    for cand in [start, *start.parents]:
        if (cand / LEDGER_DIR).is_dir():
            return cand
    return None


def bugs_dir(root: Path) -> Path:
    return Path(root) / LEDGER_DIR / BUGS_SUBDIR


def _nonempty_str(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def validate_entry(entry, filename: str) -> list:
    """Structural problems of one entry (no reproducer execution)."""
    if not isinstance(entry, dict):
        return ["not a JSON object"]
    p = []
    for key in ("id", "title", "mechanism", "class", "state", "history", "fix_commit"):
        if key not in entry:
            p.append(f"missing field {key!r}")
    if p:
        return p
    if not (isinstance(entry["id"], str) and ID_RE.match(entry["id"])):
        p.append(f"id {entry['id']!r} is not B-YYYYMMDD-xxxxxx")
    elif filename != entry["id"] + ".json":
        p.append(f"file name {filename} does not match id {entry['id']}")
    for key in ("title", "mechanism"):
        if not _nonempty_str(entry[key]):
            p.append(f"{key} must be a non-empty string")
    if entry["class"] not in CLASSES:
        p.append(f"class {entry['class']!r} not in {CLASSES}")
    state = entry["state"]
    if state not in STATES:
        p.append(f"state {state!r} not in {STATES}")
        return p
    if not isinstance(entry["history"], list) or not all(isinstance(h, dict) for h in entry["history"]):
        p.append("history must be a list of objects")
    if state in RUN_STATES:
        rep = entry.get("reproducer")
        if not (isinstance(rep, dict) and rep.get("kind") in ("pytest", "command")
                and _nonempty_str(rep.get("target")) and _nonempty_str(rep.get("fingerprint"))):
            p.append(f"state {state} requires reproducer {{kind: pytest|command, target, fingerprint}}")
        elif rep["kind"] == "pytest" and not _nonempty_str(rep.get("failure_signature")):
            p.append("pytest reproducer requires failure_signature (exception class seen at reproduce time)")
        elif rep["kind"] == "command" or (rep["kind"] == "pytest" and rep.get("fails_with") is not None):
            try:
                rx = re.compile(rep.get("fails_with") or "")
                if not _nonempty_str(rep.get("fails_with")) or rx.search("") \
                        or literal_chars(rep["fails_with"]) < MIN_LITERALS:
                    raise re.error("empty, matches everything, or too short")
            except re.error:
                p.append(f"command reproducer requires fails_with (a valid regex with at least {MIN_LITERALS} "
                         f"literal characters that does not match the empty string)")
        if isinstance(rep, dict) and rep.get("expected_exception") is not None \
                and not _nonempty_str(rep.get("expected_exception")):
            p.append("expected_exception must be a non-empty class name")
        ev = entry.get("evidence")
        if not (isinstance(ev, dict) and all(k in ev for k in ("command", "output", "recorded_at", "commit"))):
            p.append(f"state {state} requires evidence {{command, output, recorded_at, commit}}")
        if not _nonempty_str(entry.get("seal")):
            p.append("missing seal (entry was not recorded through `reproduce`)")
        elif not p and entry["seal"] != compute_seal(entry):
            p.append("seal mismatch: reproducer or evidence was edited after `reproduce` recorded it "
                     "(agents may change only the state)")
    elif (entry.get("reproducer") is not None or entry.get("evidence") is not None) and not p:
        if not _nonempty_str(entry.get("seal")) or entry["seal"] != compute_seal(entry):
            p.append("seal mismatch: reproducer or evidence was edited after `reproduce` recorded it "
                     "(agents may change only the state)")
    if state == "closed-fixed" and not _nonempty_str(entry.get("fix_commit")):
        p.append("closed-fixed requires fix_commit (run `fix`, which records it)")
    fixed_ev = _events(entry, "fixed")
    if state == "closed-fixed" and fixed_ev and fixed_ev[-1].get("commit") != entry.get("fix_commit"):
        p.append("fix_commit does not equal the commit its `fixed` event recorded (`fix` writes both)")
    if state != "closed-fixed" and entry.get("fix_commit"):
        p.append(f"fix_commit is set on a '{state}' entry: only `fix` writes it")
    if state in ("closed-unconfirmed", "closed-duplicate", "closed-wontfix") \
            and not _nonempty_str(entry.get("close_reason")):
        p.append(f"{state} requires close_reason")
    closed_ev = _events(entry, "closed")
    if state in ("closed-unconfirmed", "closed-duplicate", "closed-wontfix") and closed_ev:
        if closed_ev[-1].get("reason") != entry.get("close_reason"):
            p.append("close_reason does not equal the reason its `closed` event recorded (`close` writes both)")
        if "duplicate_of" in closed_ev[-1] and closed_ev[-1]["duplicate_of"] != entry.get("duplicate_of"):
            p.append("duplicate_of does not equal the one its `closed` event recorded (`close` writes both)")
    elif state not in ("closed-unconfirmed", "closed-duplicate", "closed-wontfix") and \
            (entry.get("close_reason") is not None or entry.get("duplicate_of") is not None):
        p.append(f"close_reason / duplicate_of is set on a '{state}' entry: only `close` writes them")
    if state == "closed-duplicate":
        dup = entry.get("duplicate_of")
        if not (isinstance(dup, str) and ID_RE.match(dup)) or dup == entry["id"]:
            p.append("closed-duplicate requires duplicate_of = another entry id")
    p.extend(history_state_problems(entry))
    return p


LEGAL = {  # (from, to) pairs a command can produce
    (None, "candidate"), ("candidate", "reproduced"), ("reproduced", "patched"),
    ("reproduced", "closed-fixed"), ("patched", "closed-fixed"),
    ("candidate", "closed-unconfirmed"), ("candidate", "closed-duplicate"), ("candidate", "closed-wontfix"),
    ("reproduced", "closed-duplicate"), ("reproduced", "closed-wontfix"),
    ("patched", "closed-duplicate"), ("patched", "closed-wontfix"),
    ("closed-fixed", "reproduced"),            # `reopen`
}
SELF_EVENTS = ("rerecorded", "env_acked", "restored", "expectation_updated")   # `rerecord` / `ack-env`: the state does not change
REOPEN_TARGETS = ("reproduced", "candidate")


HIST_ROOT = [None]          # (kept for callers; no legacy event format is accepted any more)


def history_state_problems(entry) -> list:
    """The stored state must be what the history events derive, through LEGAL transitions only."""
    h = entry.get("history")
    if not isinstance(h, list) or not h or not all(isinstance(e, dict) for e in h):
        return ["history is empty or malformed: the state cannot be derived from it"]
    if h[0].get("event") != "created" or h[0].get("to") != "candidate" or "from" not in h[0] or h[0]["from"] is not None:
        return ["history does not start with a `created` event into candidate"]
    prev = "candidate"
    for i, e in enumerate(h[1:], 1):
        if e.get("from") != prev:
            return [f"history event {i} goes from {e.get('from')!r} but the previous event ended in {prev!r}"]
        reopen_ok = e.get("event") == "reopened" and str(e.get("from")).startswith("closed-") \
            and e.get("to") in REOPEN_TARGETS
        self_ok = e.get("event") in SELF_EVENTS and e.get("from") == e.get("to") and (
            e.get("from") in RUN_STATES or (e.get("event") == "restored" and str(e.get("from")).startswith("closed-")))
        if "removed_in" in e or "removed" in e:
            return [f"history event {i} carries removed_in/removed: no command writes that (the one removal exit is "
                    f"`tombstone ID --target-removed --removed-in COMMIT`); a hand-edited event. The removal claim lives only "
                    f"in a tombstone, never in an entry's own history"]
        if (e.get("from"), e.get("to")) not in LEGAL and not reopen_ok and not self_ok:
            return [f"history event {i} is an illegal transition {e.get('from')!r} -> {e.get('to')!r}"]
        prev = e.get("to")
    if prev != entry["state"]:
        return [f"state {entry['state']!r} does not match its history (the events derive {prev!r}); "
                f"state changes only through the commands"]
    return []


def load_entries(root: Path):
    """Return ({id: entry}, [problem strings]) from .ledger/bugs/*.json."""
    d = bugs_dir(root)
    problems, entries = [], {}
    if not d.is_dir():
        return entries, [f"{LEDGER_DIR}/{BUGS_SUBDIR}/ missing under {root} (wrong root, or the ledger "
                         f"directory was not copied into this environment)"]
    for f in sorted(d.glob("*.json")):
        try:
            entry = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"{f.name}: unreadable JSON ({exc})")
            continue
        errs = validate_entry(entry, f.name)
        if errs:
            problems.extend(f"{f.name}: malformed: {e}" for e in errs)
            continue
        entries[entry["id"]] = entry
    for e in entries.values():
        dup = e.get("duplicate_of")
        if e["state"] == "closed-duplicate" and dup not in entries:
            problems.append(f"{e['id']}.json: duplicate_of {dup} is not an entry in this ledger")
    return entries, problems


# --------------------------------------------------------------------------- evaluation
class Evaluation:
    def __init__(self, entry, derived, problem=None, ran=False, verdict=None, note=None):
        self.entry, self.derived, self.problem, self.ran, self.verdict = entry, derived, problem, ran, verdict
        self.note = note
        self.label = None       # the session brief: says an evaluation was NOT derived just now (cached / not re-derived)
        self.last = None
        self.cached = False     # the brief: taken from the local cache, not run this session
        self.exclusive = []     # the brief: exclusive fixtures that keep it from being run at session start
        self.info = []          # rerecord / supersede lines: always shown by status, check and the brief
        self.warnings = []      # extra WARNING lines (never red)


def file_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _events(entry: dict, name: str) -> list:
    h = entry.get("history")
    return [e for e in h if isinstance(e, dict) and e.get("event") == name] if isinstance(h, list) else []


def all_versions(entry: dict) -> list:
    """Every recorded version of the reproducer, oldest first, numbered from 1; the last one is the CURRENT one.
    Each: {n, fingerprint, file_sha256, source, commit, current}. Version n < current is the `previous` of the n-th
    re-recorded edit (an event that only supersedes has no `previous`)."""
    out = []
    for e in _events(entry, "rerecorded"):
        v = e.get("previous")
        if isinstance(v, dict):
            out.append(dict(v, n=len(out) + 1, current=False))
    rep = entry.get("reproducer") if isinstance(entry.get("reproducer"), dict) else {}
    out.append({"n": len(out) + 1, "fingerprint": rep.get("fingerprint"), "file_sha256": rep.get("file_sha256"),
                "source": rep.get("source"), "commit": rep.get("recorded_commit"), "current": True})
    return out


def superseded_versions(entry: dict) -> dict:
    """{version number: the `rerecorded` event that retired it}, from the history (append-only against git)."""
    vs, out = all_versions(entry), {}
    for e in _events(entry, "rerecorded"):
        nums = e.get("supersedes_versions")
        if not isinstance(nums, list):                     # an event written before versions were numbered
            nums = [v["n"] for v in vs if v.get("file_sha256") in (e.get("supersedes") or [])]
        for n in nums:
            if isinstance(n, int):
                out[n] = e
    return out


def older_versions(entry: dict) -> list:
    """The reproducer versions recorded before the current one that are NOT superseded (each as in all_versions, with
    its number `n`). `fix` and the check run every one of them and each must PASS. Identical contents run once."""
    gone, seen, out = superseded_versions(entry), set(), []
    for v in all_versions(entry):
        if v["current"] or v["n"] in gone or not isinstance(v.get("source"), str) or v.get("file_sha256") in seen:
            continue
        seen.add(v.get("file_sha256"))
        out.append(v)
    return out


def version_label(v: dict) -> str:
    c = (v.get("commit") or "")[:10]
    return f"version {v.get('n')}" + (f" (recorded at {c})" if c else "")


def run_versions(root: Path, rep: dict, versions: list) -> list:
    """[(version, Result)]: each earlier reproducer version written at its original path inside a temporary worktree
    (HEAD plus the user's uncommitted changes) and run there. The user's working tree is never written to."""
    out = []
    rel = rep["target"].split("::")[0]
    with snapshot_worktree(root) as wt:
        for v in versions:
            dest = Path(wt) / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(v["source"], encoding="utf-8")
            vrep = {k: x for k, x in rep.items() if k not in ("source",)}
            vrep["fingerprint"] = v.get("fingerprint") or rep["fingerprint"]
            out.append((v, run_reproducer(Path(wt), vrep)))
    return out


_MISSING = re.compile(r"(?:No module named ['\"]([^'\"]+)['\"]|No such file or directory: ['\"]([^'\"]+)['\"])")
_NO_NAME = re.compile(r"cannot import name ['\"]([^'\"]+)['\"]")


def _in_user_tree(root, what: str, module: bool) -> bool:
    """Does the thing the temporary worktree could not find EXIST in the user's own tree (so only the worktree lacks it)?"""
    if root is None:
        return True
    base = Path(root)
    if module:
        rel = Path(*what.split("."))
        return any((base / pre / rel).with_suffix(".py").is_file() or (base / pre / rel).is_dir()
                   for pre in ("", "src"))
    p = Path(what)
    return p.exists() if p.is_absolute() else (base / p).exists()


def version_outcome(v: dict, r, root=None) -> tuple:
    """('ok'|'fails'|'env'|'error', text) for one earlier version's run. A file or module that EXISTS in the user's tree
    but not in the temporary worktree (an out-of-repo file the reproducer's environment imports) is an ENVIRONMENT
    failure: it says nothing about the version. A missing module that is not in the tree either, or a name that can no
    longer be imported (an API rename), means the old version can never pass again: it FAILS, with that said."""
    if r.verdict == PASS:
        return "ok", ""
    if r.verdict == FAIL:
        return "fails", f"{version_label(v)} still fails"
    m = _MISSING.search(r.output or "")
    if m:
        what, is_mod = (m.group(1), True) if m.group(1) else (m.group(2), False)
        if _in_user_tree(root, what, is_mod):
            return "env", (f"cannot judge {version_label(v)}: the temporary worktree lacks {what!r} (a file or module "
                           f"that exists in your tree but is not in the repository, e.g. git-ignored or out-of-repo); "
                           f"this is an environment limit, not a verdict on that version")
        return "fails", (f"{version_label(v)} still fails: it imports {what!r}, which no longer exists. If an API was "
                         f"renamed or moved, the old version can never pass again")
    n = _NO_NAME.search(r.output or "")
    if n and (r.why or "").endswith("collection error(s)"):
        return "fails", (f"{version_label(v)} still fails: it imports {n.group(1)!r}, which no longer exists. If an API "
                         f"was renamed or moved, the old version can never pass again")
    return "error", f"cannot judge {version_label(v)}: {r.why}"


def _fp_of_source(source: str, nodeid: str):
    """The fingerprint a reproducer file's TEXT has (same function the check uses on the file itself)."""
    with tempfile.TemporaryDirectory(prefix="bug-ledger-fp-") as d:
        f = Path(d) / nodeid.split("::")[0]
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(source, encoding="utf-8")
        return fingerprint_pytest(Path(d), nodeid)[0]


def chain_problems(entry: dict) -> list:
    """The recorded reproducer versions must be self-consistent and chain to the current reproducer: each source
    hashes to its recorded sha256 and has the recorded fingerprint, each re-recorded edit starts from the
    fingerprint the previous one produced, and the last ends at the current fingerprint. A hand edit of one field
    of an earlier version (L1, L2, L2b) breaks one of these links."""
    rep = entry.get("reproducer")
    if not isinstance(rep, dict) or rep.get("kind") != "pytest":
        return []
    eid, out = entry.get("id"), []
    evs = [e for e in _events(entry, "rerecorded") if isinstance(e.get("previous"), dict)]
    vs = all_versions(entry)
    for v in vs:
        label = version_label(v)
        if not isinstance(v.get("source"), str):
            out.append(f"{eid}: {label} of the reproducer has no recorded source (the version chain is incomplete)")
            continue
        if file_sha(v["source"]) != v.get("file_sha256"):
            out.append(f"{eid}: {label}: the recorded source does not hash to its recorded file_sha256 (the version "
                       f"chain was edited by hand)")
            continue
        fp = _fp_of_source(v["source"], rep["target"])
        if fp != v.get("fingerprint"):
            out.append(f"{eid}: {label}: the recorded source does not have its recorded fingerprint (the version "
                       f"chain was edited by hand)")
    for i, e in enumerate(evs):
        want = vs[i + 1].get("fingerprint")                    # the fingerprint the edit produced = the next version's
        if e.get("new_fingerprint") != want:
            out.append(f"{eid}: re-record {i + 1} produced fingerprint {str(e.get('new_fingerprint'))[:10]} but the "
                       f"next recorded version has {str(want)[:10]} (the version chain was edited by hand)")
    return out


def entry_info(entry: dict) -> list:
    """Visible record of every rerecord, supersede and environment acknowledgement of one entry (status, check and the
    session brief). Names WHICH versions are superseded, each with its reason."""
    out, eid = [], entry.get("id")
    n_edit = 0
    for e in entry.get("history") if isinstance(entry.get("history"), list) else []:
        if not isinstance(e, dict):
            continue
        at, why = str(e.get("at"))[:10], e.get("reason")
        if e.get("event") == "env_acked":
            out.append(f"{eid}: environment acknowledged at {at} (reason: {why}; changed: "
                       f"{', '.join(map(str, (e.get('changed') or [])[:4])) or '-'})")
        elif e.get("event") == "rerecorded":
            if isinstance(e.get("previous"), dict):
                n_edit += 1
                out.append(f"{eid}: reproducer re-recorded at {at} as version {n_edit + 1} (reason: {why})")
            nums = e.get("supersedes_versions")
            if isinstance(nums, list) and nums:
                out.append(f"{eid}: superseded reproducer version(s) {', '.join(map(str, nums))} at {at} "
                           f"(reason: {why})" + ("; this retired the ORIGINAL reproducer (version 1)" if 1 in nums else ""))
            elif e.get("supersedes"):
                out.append(f"{eid}: superseded earlier reproducer version(s) at {at} (reason: {why})")
    gone = superseded_versions(entry)
    if gone:
        last = gone[max(gone)]
        which = ", ".join(map(str, sorted(gone)))
        orig = "; the ORIGINAL reproducer (version 1) was superseded" if 1 in gone else ""
        if entry.get("state") == "closed-fixed":
            out.append(f"{eid}: fixed against a superseded reproducer (reason: {last.get('reason')}); superseded "
                       f"version(s): {which}{orig}")
        else:
            out.append(f"{eid}: open with a superseded reproducer version (reason: {last.get('reason')}); "
                       f"superseded version(s): {which}{orig}")
    return out


def evaluate_entry(root: Path, entry: dict, timeout: int = DEFAULT_TIMEOUT) -> Evaluation:
    box = {}
    ev = _evaluate(root, entry, timeout, box)
    ev.info = entry_info(entry)
    if box.get("res") is not None and box["res"].siblings:
        sib = box["res"].siblings
        ev.warnings.append(f"WARNING: {entry['id']}: pytest collects {len(sib)} other test node(s) from the reproducer's "
                           f"file ({', '.join(sib[:3])}): a reproducer file holds exactly one test")
    rep = entry.get("reproducer")
    pyt = isinstance(rep, dict) and rep.get("kind") == "pytest"
    if entry.get("state") in RUN_STATES and pyt:
        bad = chain_problems(entry)
        if bad and not ev.problem:
            ev.problem, ev.derived = bad[0] + (f" (+{len(bad) - 1} more)" if len(bad) > 1 else ""), "VERSION-CHAIN"
        elif ev.derived == "fixed" and older_versions(entry):
            ev = _closed_fixed_versions(root, entry, ev)
    if ev.ran and pyt and isinstance(rep.get("conftests"), dict):
        now_c = conftest_hashes(root, rep["target"])
        n = sum(1 for k in set(now_c) | set(rep["conftests"]) if now_c.get(k) != rep["conftests"].get(k))
        if n:
            ev.note = (f"WARNING: {entry['id']}: reproducer environment changed since it was recorded: {n} file(s) "
                       f"(conftest.py, test-support modules it imports, or pytest configuration). Review the change, "
                       f"then `{LEDGER_CMD} ack-env {entry['id']} --reason ...`")
    return ev


def _closed_fixed_versions(root: Path, entry: dict, ev: Evaluation) -> Evaluation:
    """A closed-fixed entry with re-recorded reproducers: every non-superseded earlier version must PASS now. A
    `fixed` event the check cannot explain (no passing run of all of them) is red, whoever wrote it."""
    eid = entry["id"]
    try:
        runs = run_versions(root, entry["reproducer"], older_versions(entry))
    except WorktreeError as exc:
        ev.problem, ev.derived = f"{eid}: cannot judge the earlier reproducer versions: {exc}", "CANNOT-JUDGE"
        return ev
    for v, r in runs:
        kind, text = version_outcome(v, r, root)
        if kind == "ok":
            continue
        ev.derived = "REGRESSED" if kind == "fails" else "CANNOT-JUDGE"
        remedy = (f"; a fixed bug stays fixed against every recorded version: fix the code, or, if that version was "
                  f"a mistake that can never pass, `{LEDGER_CMD} rerecord {eid} --supersede-version "
                  f"{v.get('n')} --reason ...`" if kind == "fails" else "")
        ev.problem = f"{eid}: state is 'closed-fixed' but {text}{remedy}"
        return ev
    return ev


def _changed_remedy(state, eid, rep) -> str:
    rel = str(rep.get("target", "")).split("::")[0]
    if rep.get("kind") == "pytest" and state in RUN_STATES:
        how = ("it is accepted only while the edited test still FAILS the way it was recorded failing"
               if state in OPEN_STATES else
               "it is accepted only while the edited test AND every recorded earlier version PASS")
        return (f"Remedy: if the edit is legitimate, run `{LEDGER_CMD} rerecord {eid} --reason \"<why>\"` "
                f"({how}; the reason, and the old version, stay in the entry's history); otherwise restore the "
                f"file with `git checkout -- {rel}`")
    return f"Remedy: restore it with `git checkout -- {rel}`"


def _evaluate(root: Path, entry: dict, timeout: int, box=None):
    state, eid = entry["state"], entry["id"]
    if state == "candidate":
        return Evaluation(entry, "unreproduced")
    if state not in RUN_STATES:
        return Evaluation(entry, "closed")
    rep = entry["reproducer"]
    fp, why = fingerprint_reproducer(root, rep["kind"], rep["target"])
    if fp is None and (why or "").startswith("shadowed"):
        return Evaluation(entry, "REPRODUCER-CHANGED",
                          f"{eid}: reproducer changed: {why}; a test name may not be rebound after recording")
    if fp is None:
        return Evaluation(entry, "REPRODUCER-MISSING",
                          f"{eid}: reproducer removed or unreadable ({why}); a reproducer may never be deleted: "
                          f"restore it (`git checkout -- <file>`)"
                          + (f". {removal_advice(eid)} (retire the bug in the same change that removes the feature)"
                             if state == "closed-fixed" else ""))
    if fp != rep["fingerprint"]:
        return Evaluation(entry, "REPRODUCER-CHANGED",
                          f"{eid}: reproducer changed: {rep['target']} no longer matches its recorded "
                          f"fingerprint (the test, or code of its file, was edited after recording; a reproducer "
                          f"file is part of the reproducer). {_changed_remedy(state, eid, rep)}")
    res = run_reproducer(root, rep, timeout)
    if box is not None:
        box["res"] = res
    verdict = res.verdict
    if verdict == ERROR:
        gone, _txt = target_gone(res, rep)
        if gone:
            return Evaluation(entry, "CANNOT-JUDGE",
                              f"{eid}: cannot judge: reproducer {rep['target']} cannot run: "
                              + _gone_summary(res, root, rep, eid), True, verdict)
        return Evaluation(entry, "CANNOT-JUDGE",
                          f"{eid}: cannot judge: reproducer {rep['target']} produced no verdict: {res.why} "
                          f"(exit {res.rc}): {excerpt(res.output, 4, 300)!r}"
                          + (f". If a dependency only reworded its message and the failure is still this bug: `{LEDGER_CMD} "
                             f"rerecord {eid} --reason ... --fails-with '<regex of the new message>'`"
                             if "does not match fails_with" in str(res.why) and state in OPEN_STATES else "")
                          + _deeper_sentence(res, rep, eid, state), True, verdict)
    if verdict == FAIL and rep["kind"] == "pytest" and res.signature != rep.get("failure_signature"):
        gone, _txt = target_gone(res, rep)
        f = res.failure
        return Evaluation(entry, "CANNOT-JUDGE",
                          f"{eid}: cannot judge: reproducer {rep['target']} now fails with {res.signature} "
                          f"but was recorded failing with {rep['failure_signature']} (the environment or "
                          f"the code changed; this is not 'still open')"
                          + (f". The error was raised in the reproducer's own frame: "
                             + _gone_summary(res, root, rep, eid)
                             if gone else
                             _deeper_sentence(res, rep, eid, state) +
                             (f". If it regressed, record that with `{LEDGER_CMD} reopen {eid}`; if the API changed "
                              f"on purpose, update the reproducer and `{LEDGER_CMD} rerecord {eid} --reason ...`"
                              if state == "closed-fixed" and not deeper_failure(res, rep) else "")),
                          True, ERROR)
    if state in OPEN_STATES:
        if verdict == FAIL:
            return Evaluation(entry, "open", None, True, verdict)
        return Evaluation(entry, "STALE-OPEN",
                          f"{eid}: state is '{state}' but reproducer {rep['target']} PASSES now "
                          f"(stale open): run `{LEDGER_CMD} fix {eid}`", True, verdict)
    # closed-fixed
    if verdict == PASS:
        return Evaluation(entry, "fixed", None, True, verdict)
    gone, _txt = target_gone(res, rep)
    return Evaluation(entry, "REGRESSED",
                      f"{eid}: state is 'closed-fixed' but reproducer {rep['target']} FAILS now (regression). "
                      f"Remedy: fix the code so it passes again; to track the regression as an open bug run "
                      f"`{LEDGER_CMD} reopen {eid}`; if the API changed on purpose, update the reproducer and "
                      f"`{LEDGER_CMD} rerecord {eid} --reason ...`"
                      + (f". Its error ({res.signature}) was raised in the reproducer's own frame, so it may be removed "
                         f"or renamed code: {removal_advice(eid)}" if gone else
                         _deeper_sentence(res, rep, eid, "closed-fixed")), True, verdict)


class Report:
    def __init__(self, evaluations, problems, seconds, notes=(), runs=None, workers=1):
        self.evaluations, self.problems, self.seconds = evaluations, problems, seconds
        self.notes = list(notes)
        self.n_repro = sum(1 for e in evaluations if e.ran)
        self.n_runs = self.n_repro if runs is None else runs      # subprocess runs ACTUALLY started
        self.workers = workers

    @property
    def cost_line(self) -> str:
        return (f"bug-ledger: {len(self.evaluations)} entries, {self.n_repro} reproducers -> "
                f"{self.n_runs} subprocess runs (workers {self.workers}), {self.seconds:.1f}s")


def _git(root: Path, *args):
    try:
        r = subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _event_key(e):
    """An event as compared across versions: everything except `from` (a union merge re-chains `from`)."""
    return json.dumps({k: v for k, v in e.items() if k != "from"}, sort_keys=True) if isinstance(e, dict) else repr(e)


def is_subsequence(old, new) -> bool:
    """Every event of `old` appears in `new`, in order. Events may be ADDED anywhere, never lost or altered."""
    it = iter(_event_key(e) for e in new)
    return all(any(k == _event_key(e) for k in it) for e in old)


def committed_versions(root: Path):
    """[(commit, file name, parsed entry)] newest first, for every committed version of every entry file;
    plus notes. (None, notes) when git cannot be used."""
    if _git(root, "rev-parse", "--verify", "-q", "HEAD") is None:
        return None, ["history/deletion check not checked: no git (or no commit) here"]
    log = _git(root, "log", "--relative", "--format=%x01%H", "--name-only", "HEAD", "--",
               f"{LEDGER_DIR}/{BUGS_SUBDIR}/")
    if log is None:
        return None, ["history/deletion check not checked: git could not read the log"]
    notes = []
    if (_git(root, "rev-parse", "--is-shallow-repository") or "").strip() == "true":
        depth = (_git(root, "rev-list", "--count", "HEAD") or "?").strip()
        notes.append(f"history checked only to depth {depth} (shallow clone): older commits are not compared")
    out = []
    for chunk in log.split("\x01")[1:]:
        lines = [l for l in chunk.splitlines() if l.strip()]
        for n in lines[1:]:
            if not n.endswith(".json"):
                continue
            name = Path(n).name
            blob = _git(root, "show", f"{lines[0]}:./{LEDGER_DIR}/{BUGS_SUBDIR}/{name}")
            if blob is None:
                continue   # the file did not exist in that commit (deleted there)
            try:
                out.append((lines[0], name, json.loads(blob)))
            except ValueError:
                continue
    return out, notes


def history_problems(root: Path):
    """Compare every COMMITTED version of every entry with the working file. Returns (problems, notes)."""
    versions, notes = committed_versions(root)
    if versions is None:
        return [], notes
    names = set(n for _c, n, _e in versions)
    # entries committed and later deleted (the deleting commit has no blob): need a tombstone
    log = _git(root, "log", "--relative", "--format=%x01%H", "--name-only", "HEAD", "--",
               f"{LEDGER_DIR}/{BUGS_SUBDIR}/") or ""
    for chunk in log.split("\x01")[1:]:
        for n in [l for l in chunk.splitlines()[1:] if l.strip().endswith(".json")]:
            names.add(Path(n).name)
    problems, cur_hist, cur_ent = [], {}, {}
    for name in sorted(names):
        eid = name[:-5]
        cur = bugs_dir(root) / name
        if not cur.is_file():
            if not (Path(root) / LEDGER_DIR / TOMBSTONES_SUBDIR / f"{eid}.json").is_file():
                nc = newest_committed(root, eid)
                open_ = nc is not None and (derived_from_events(nc[2]) in OPEN_STATES or nc[2].get("state") in OPEN_STATES)
                remedy = (f"a revert or merge removed it: restore it with `{LEDGER_CMD} reopen {eid}`"
                          + ("" if open_ else f"; if it was removed on purpose, `{LEDGER_CMD} tombstone "
                                              f"{eid} --reason ...` (refused for an open bug)"))
                problems.append(f"{name}: an entry that was committed is gone without a tombstone ({remedy})")
            continue
        try:
            ent = json.loads(cur.read_text(encoding="utf-8"))
            cur_hist[name] = ent.get("history")
            cur_ent[name] = ent
        except (ValueError, AttributeError, OSError):
            cur_hist[name] = None   # unreadable files are reported by load_entries
    bad = set()
    for commit, name, old in versions:
        if name in bad or cur_hist.get(name) is None:
            continue
        old_hist, new_hist = old.get("history") if isinstance(old, dict) else None, cur_hist[name]
        if not isinstance(old_hist, list) or not isinstance(new_hist, list) or not is_subsequence(old_hist, new_hist):
            bad.add(name)
            problems.append(f"{name}: events committed in {commit[:10]} are missing or altered in the current "
                            f"history (history is append-only: events may be added, never lost). If a git revert "
                            f"or a merge removed them, run `{LEDGER_CMD} reopen {name[:-5]}`")
    by_name = {}
    for commit, name, old in versions:                      # newest first
        if isinstance(old, dict):
            by_name.setdefault(name, []).append((commit, old))
    for name, vs in sorted(by_name.items()):                # a swap committed together with the fix is still a swap
        if name in bad:
            continue
        for (c_new, new), (c_old, old) in zip(vs, vs[1:]):
            if isinstance(new.get("history"), list) and isinstance(old.get("history"), list) \
                    and is_subsequence(old["history"], new["history"]):
                why = field_continuity(old, new, [o for _c, o in vs])
                if why:
                    problems.append(f"{name}: committed in {c_new[:10]} (after {c_old[:10]}): {why}")
                    bad.add(name)
                    break
    for name in sorted(cur_ent):
        if name in bad:
            continue
        nc = newest_committed(root, name[:-5])
        why = field_continuity(nc[2], cur_ent[name], [o for _c, n, o in versions if n == name and isinstance(o, dict)]) if nc else None
        if why:
            problems.append(f"{name}: {why}")
    return problems, notes


def committed_texts(root: Path, eid: str) -> list:
    """[(commit, file text)] newest first, for every committed version of one entry (empty without git/history)."""
    if _git(root, "rev-parse", "--verify", "-q", "HEAD") is None:
        return []
    rel = f"{LEDGER_DIR}/{BUGS_SUBDIR}/{eid}.json"
    log = _git(root, "log", "--format=%H", "HEAD", "--", rel) or ""
    out = []
    for c in log.split():
        blob = _git(root, "show", f"{c}:./{rel}")
        if blob is not None:
            out.append((c, blob))
    return out


def committed_blob_hashes(root: Path, eid: str) -> set:
    """sha256 of every committed version's file text for one entry (empty set without git/history)."""
    return {hashlib.sha256(t.encode()).hexdigest() for _c, t in committed_texts(root, eid)}


def derived_from_events(entry: dict):
    """The state an entry's own history events end in (None when there are none)."""
    h = entry.get("history") if isinstance(entry, dict) else None
    last = h[-1] if isinstance(h, list) and h and isinstance(h[-1], dict) else {}
    return last.get("to")


def newest_committed(root: Path, eid: str):
    """(commit, text, parsed entry) of the committed version whose history contains every other committed
    version's events (the newest such one), or None. Versions that do not parse are ignored."""
    parsed = []
    for c, t in committed_texts(root, eid):
        try:
            e = json.loads(t)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("history"), list):
            parsed.append((c, t, e))
    for c, t, e in parsed:
        if all(is_subsequence(o["history"], e["history"]) for _c, _t, o in parsed):
            return c, t, e
    return None


def field_continuity(old: dict, new: dict, older=()):
    """None, or why `new` is not a legal successor of the committed version `old`. The identity fields never change; the
    reproducer changes only with a `reproduced`/`rerecorded`/`env_acked` event added since (or by coming back from an
    older committed version, which is what `reopen` does); the evidence only with a `reproduced` event."""
    for k in ("id", "title", "mechanism", "class"):
        if old.get(k) != new.get(k):
            return f"{k} changed after it was committed ({old.get(k)!r} -> {new.get(k)!r}): no command edits it"
    why = reproducer_continuity(old, new)
    if why:
        return why
    old_keys = {_event_key(e) for e in (old.get("history") if isinstance(old.get("history"), list) else [])}
    added = {e.get("event") for e in (new.get("history") if isinstance(new.get("history"), list) else [])
             if isinstance(e, dict) and _event_key(e) not in old_keys}
    for k, allowed in (("reproducer", {"reproduced", "rerecorded", "env_acked", "expectation_updated"}), ("evidence", {"reproduced"})):
        if old.get(k) != new.get(k) and not (added & allowed) and not any(o.get(k) == new.get(k) for o in older):
            return (f"its {k} differs from the committed version and no {'/'.join(sorted(allowed))} event (added since) "
                    f"records the change: it changes only through the commands")
    return None


def reproducer_continuity(old: dict, new: dict):
    """None, or why `new`'s reproducer is not `old`'s (a committed version) nor a RE-RECORD of it: a changed reproducer
    needs a `rerecorded` event, added since, whose `previous` is the committed reproducer. Closes the hand swap of
    fingerprint + source + seal with no event (L3) for every entry that was ever committed."""
    o, n = old.get("reproducer"), new.get("reproducer")
    if not isinstance(o, dict) or not isinstance(n, dict):
        return None
    if o.get("fingerprint") == n.get("fingerprint") and o.get("file_sha256") == n.get("file_sha256"):
        return None
    old_keys = {_event_key(e) for e in (old.get("history") if isinstance(old.get("history"), list) else [])}
    for e in _events(new, "rerecorded"):
        v = e.get("previous")
        if _event_key(e) not in old_keys and isinstance(v, dict) and v.get("fingerprint") == o.get("fingerprint") \
                and v.get("file_sha256") == o.get("file_sha256"):
            return None
    return ("its reproducer differs from the committed version and no `rerecorded` event (added since) records the "
            f"change: a reproducer changes only through `{LEDGER_CMD} rerecord ID --reason ...`")


# --------------------------------------------------------------------------- tombstones
def _deeper_sentence(res, rep, eid: str, state: str = "") -> str:
    """R4: a target-gone class error raised inside code that STILL EXISTS cannot be judged. Name the exits; never
    suggest --target-removed for it."""
    f = deeper_failure(res, rep)
    if not f:
        return ""
    where = f" ({f['frame_file']})" if f.get("frame_file") else ""
    missing = f" It reports {f['name']!r} missing." if f.get("name") else ""
    exits = []
    if state == "closed-fixed":
        exits.append(f"if it is a regression (or a new crash), `{LEDGER_CMD} reopen {eid}`")
    exits.append(f"if the test itself is wrong, edit it and `{LEDGER_CMD} rerecord {eid} --reason ...` (judged "
                 f"exactly as at `reproduce`: it must {'pass' if state == 'closed-fixed' else 'still fail the recorded way'})")
    if state != "closed-fixed":
        exits.append(f"if the owner no longer wants this bug (its feature was dropped), `{LEDGER_CMD} close {eid} "
                     f"--as wontfix --reason ...` (it stays visible in `{LEDGER_CMD} retirements`)")
    return (f". Cannot judge: the failure is inside code that still exists{where}, not in the reproducer's own "
            f"import or call.{missing} Fix that code, or: " + "; ".join(exits))


def removal_advice(eid: str, commit=None) -> str:
    """The order matters: an honest RENAME looks exactly like a removal, so the rename path is named first. With a
    `commit` (found by `find_removal_commit`) the exit is spelled out."""
    c = commit[:10] if commit else "<the commit that removed it>"
    return (f"If the code was renamed or moved, update the reproducer's import/name and run `{LEDGER_CMD} "
            f"rerecord {eid} --reason ...`. Only if the feature was removed on purpose: `{LEDGER_CMD} "
            f"tombstone {eid} --reason ... --target-removed --removed-in {c}`")


def _gone_summary(res, root, rep, eid: str) -> str:
    f = res.failure or {}
    found = find_removal_commit(root, removal_of(res), rep["target"].split("::")[0], rep.get("source"))
    what = f"{f.get('type')}: {f.get('name')!r} is missing" if f.get("name") else f"{f.get('type')}"
    return (f"the reproducer's own frame fails on a missing name ({what}), so the code it names is gone or was renamed"
            + (f" (the last commit that deleted it: {found[:10]})" if found else "") + f". {removal_advice(eid, found)}")


def _cache_dir(root: Path):
    """.git/bug-ledger/ of this clone (local, never committed), or None without git."""
    out = _git(root, "rev-parse", "--git-common-dir")
    if not out or not out.strip():
        return None
    p = Path(out.strip())
    return (p if p.is_absolute() else Path(root) / p) / "bug-ledger"


def cache_read(root: Path, kind: str, key: str):
    d = _cache_dir(root)
    try:
        return json.loads((d / kind / f"{key}.json").read_text(encoding="utf-8")) if d else None
    except (OSError, ValueError):
        return None


def cache_write(root: Path, kind: str, key: str, data: dict) -> None:
    d = _cache_dir(root)
    if d is None:
        return
    try:
        (d / kind).mkdir(parents=True, exist_ok=True)
        tmp = d / kind / f".{key}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, d / kind / f"{key}.json")
    except OSError:
        pass


def _defs_of(tree) -> dict:
    """{name: [nodes]} for the definitions a module or class body makes: def, class and plain assignments."""
    import ast
    out = {}

    def add(n, node):
        out.setdefault(n, []).append(node)
    def walk(body):
        for st in body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                add(st.name, st)
                if isinstance(st, ast.ClassDef):
                    walk(st.body)
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    for x in ast.walk(t):
                        if isinstance(x, ast.Name):
                            add(x.id, st)
            elif isinstance(st, (ast.AnnAssign, ast.AugAssign)) and isinstance(st.target, ast.Name):
                add(st.target.id, st)
            elif isinstance(st, (ast.If, ast.Try, ast.With)):
                walk(st.body)
                for extra in (getattr(st, "orelse", []), getattr(st, "finalbody", [])):
                    walk(extra)
    walk(tree.body)
    return out


def _qual_defs(tree) -> dict:
    """{qualified name: [nodes]} of what a module defines: `f`, `C`, `C.m`, `C.Inner.x`, module and class level
    assignments, and instance attributes assigned in a method (`self.rate = ...` defines `C.rate`)."""
    import ast
    out = {}

    def add(q, node):
        out.setdefault(q, []).append(node)

    def walk(body, prefix, in_class):
        for st in body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(prefix + st.name, st)
                first = st.args.args[0].arg if in_class and st.args.args else None
                for stmt in (ast.walk(st) if first else ()):
                    if not isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                        continue
                    for tgt in (stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]):
                        for x in ast.walk(tgt):
                            if isinstance(x, ast.Attribute) and isinstance(x.ctx, ast.Store) \
                                    and isinstance(x.value, ast.Name) and x.value.id == first:
                                add(prefix + x.attr, stmt)
            elif isinstance(st, ast.ClassDef):
                add(prefix + st.name, st)
                walk(st.body, prefix + st.name + ".", True)
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    for x in ast.walk(t):
                        if isinstance(x, ast.Name):
                            add(prefix + x.id, st)
            elif isinstance(st, (ast.AnnAssign, ast.AugAssign)) and isinstance(st.target, ast.Name):
                add(prefix + st.target.id, st)
            elif isinstance(st, (ast.If, ast.Try, ast.With)):
                for part in (st.body, getattr(st, "orelse", []), getattr(st, "finalbody", [])):
                    walk(part, prefix, in_class)
    walk(tree.body, "", False)
    return out


def _shape(node) -> str:
    """A definition with its NAME blanked: the same body under another name has the same shape (a rename)."""
    import ast
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    head = ast.dump(node.args) if hasattr(node, "args") else ast.dump(ast.Tuple(elts=list(getattr(node, "bases", [])), ctx=ast.Load()))
    return head + "|" + "|".join(ast.dump(b) for b in body)


def _tracked_py(root: Path, ref=None) -> list:
    out = _git(root, "ls-tree", "-r", "--name-only", ref) if ref else _git(root, "ls-files")
    return [l for l in (out or "").splitlines() if l.endswith(".py")]


def _blob(root: Path, ref: str, path: str):
    return _git(root, "show", f"{ref}:{path}")


def _module_names(path: str) -> set:
    """The dotted names a .py path can be imported as (with or without leading source directories)."""
    parts = path[:-3].split("/")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return {".".join(parts[i:]) for i in range(len(parts))} if parts else set()


def _module_prefixes(path: str) -> set:
    """_module_names plus every package prefix (`import pkg` can reach pkg/sub.py)."""
    parts = path[:-3].split("/")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    names = set(_module_names(path))
    for i in range(len(parts)):
        for j in range(i + 1, len(parts) + 1):
            names.add(".".join(parts[i:j]))
    return names


def _imported_modules(source):
    """The module names a reproducer source imports (`import a.b`, `from a import b` -> a, a.b), or None when it cannot
    be read or imports nothing (then nothing can be said about importability)."""
    import ast
    if not isinstance(source, str):
        return None
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            out.add(n.module)
            out |= {f"{n.module}.{a.name}" for a in n.names}
    return out or None


def defined_at_head(root: Path, kind: str, name: str, exclude: str = "", ref: str = "HEAD", source=None):
    """'path:line' of a definition with the qualified name `name` (or a module called `name`) in the files tracked at
    `ref`, else None. With the reproducer's `source`, a same-named definition counts only when its file is IMPORTABLE
    under a path the reproducer uses (an unrelated class that happens to have a method `add` does not turn a removal
    into a rename)."""
    import ast
    imports = _imported_modules(source) if kind != "module" else None
    for path in _tracked_py(root, ref):
        if path == exclude:
            continue
        if kind == "module":
            if name in _module_names(path):
                return path
            continue
        if imports is not None and not (_module_prefixes(path) & imports):
            continue
        blob = _blob(root, ref, path)
        try:
            tree = ast.parse(blob or "")
        except SyntaxError:
            continue
        nodes = _qual_defs(tree).get(name)
        if nodes:
            return f"{path}:{nodes[0].lineno}"
    return None


def _trivial_body(node) -> bool:
    """A body that is only raise / pass / a docstring / `...` / a constant return: two of them are the same by chance,
    so a matching trivial body is no evidence of a rename."""
    import ast
    body = getattr(node, "body", None)
    if not isinstance(body, list):
        return True
    for st in body:
        if isinstance(st, (ast.Pass, ast.Raise)):
            continue
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant):
            continue
        if isinstance(st, ast.Return) and (st.value is None or isinstance(st.value, ast.Constant)):
            continue
        return False
    return True


def _rename_shape(node):
    """What a definition looks like with its NAME blanked, or None when it says too little to call a match a rename
    (a trivial body, a constant). A def/class: its signature and body; an assignment: its right-hand side."""
    import ast
    if hasattr(node, "body") and isinstance(node.body, list):
        return None if _trivial_body(node) else _shape(node)
    value = getattr(node, "value", None)
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and value is not None \
            and not isinstance(value, ast.Constant):
        return "value|" + ast.dump(value)
    return None


def _norm_stmts(node) -> list:
    """The body of a def/class as a list of normalised statement dumps: annotations, docstrings, type comments and the
    definition's own name are ignored (comments never reach the AST), so a rename with type hints added, or a
    docstring written, still compares equal."""
    import ast

    class Strip(ast.NodeTransformer):
        def visit_arg(self, n):
            n.annotation = None
            return n

        def visit_FunctionDef(self, n):
            n.returns = None
            self.generic_visit(n)
            return n
        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_AnnAssign(self, n):
            self.generic_visit(n)
            return ast.Assign(targets=[n.target], value=n.value or ast.Constant(value=None), lineno=n.lineno) if n.value else None

    body = list(getattr(node, "body", []) or [])
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    out = []
    for st in body:
        st = Strip().visit(st)
        if st is not None:
            out.append(ast.dump(st, annotate_fields=False))
    return out


_TRIVIAL_CONSTS = (None, True, False, 0, 1, -1, "", 0.0, 1.0)


def _near_identical(removed: list, added: list) -> bool:
    """Two non-trivial normalised bodies are near-identical when they match entirely or share at least 60% of the
    removed statements (and at least two)."""
    if not removed or not added:
        return False
    if removed == added:
        return True
    common = len([x for x in removed if x in added])
    return len(removed) >= 2 and common / len(removed) >= 0.6


def _const_value(node):
    import ast
    value = getattr(node, "value", None)
    if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(value, ast.Constant) \
            and not any(value.value is t or (type(value.value) is type(t) and value.value == t) for t in _TRIVIAL_CONSTS):
        return repr(value.value)
    return None


def _follow_reexports(root: Path, ref: str, path: str, q: str, depth: int = 0) -> list:
    """[(file, qualname)] a name re-exported by `from .mod import name [as q]` leads to, resolved deterministically at
    `ref` (package-relative and absolute imports of files tracked in the repository), following chains."""
    import ast
    if depth > 4 or "." in q:
        return []
    try:
        tree = ast.parse(_blob(root, ref, path) or "")
    except SyntaxError:
        return []
    tracked = set(_tracked_py(root, ref))
    pkg = path.rsplit("/", 1)[0] if "/" in path else ""
    out = []
    for n in tree.body:
        if not isinstance(n, ast.ImportFrom):
            continue
        for a in n.names:
            if (a.asname or a.name) != q:
                continue
            if n.level:
                base = pkg.split("/") if pkg else []
                if path.rsplit("/", 1)[-1] != "__init__.py":
                    pass
                base = base[: len(base) - (n.level - 1)] if n.level > 1 else base
                mod = "/".join(base + (n.module.split(".") if n.module else []))
            else:
                mod = (n.module or "").replace(".", "/")
            for cand in (f"{mod}.py", f"{mod}/__init__.py"):
                if cand in tracked and cand != path:
                    out.append((cand, a.name))
                    out += _follow_reexports(root, ref, cand, a.name, depth + 1)
    return out


def find_removal_commit(root: Path, removal, exclude: str = "", source=None, limit: int = 80):
    """The newest commit (first-parent history, at most `limit` commits touching the missing definition's file) whose
    diff deletes exactly the definition `removal` names (R3 verified), else None. Deterministic: it only ever returns
    a commit `removal_problem` itself accepts."""
    if not isinstance(removal, dict) or not removal.get("kind"):
        return None
    files = [c["file"] for c in removal.get("candidates") or [] if isinstance(c, dict) and c.get("file")]
    head = (_git(root, "rev-parse", "--verify", "-q", "HEAD") or "").strip()
    if removal.get("kind") == "module":
        files = [f for f in _git(root, "log", "--first-parent", "--diff-filter=D", "--name-only", "--format=", "-n",
                                 str(limit), "--", "*.py").splitlines() if removal.get("name") in _module_names(f)] \
            if _git(root, "log", "-1", "--format=%H") else []
    if not files or not head:
        return None
    extra = []
    for f in files:                                      # a re-exported name is deleted in the DEFINING module
        extra += [w[0] for w in _follow_reexports(root, f"{head}", f, removal.get("name") or "") if w]
    paths = sorted(set(files + extra))
    log = _git(root, "log", "--first-parent", "--format=%H", "-n", str(limit), "--", *paths) or ""
    for c in log.split():
        if removal_problem(root, c, removal, exclude, source) is None:
            return c
    return None


def removal_exit(eid: str, commit=None) -> str:
    """THE removal exit, the only one: the feature was deliberately removed and the reproducer's own frame fails on it."""
    c = (commit or "<commit>")[:10] if commit else "<commit>"
    return (f"If the feature really was removed: `{LEDGER_CMD} tombstone {eid} --reason ... --target-removed "
            f"--removed-in {c}` (valid for an open or a closed-fixed entry; the commit must delete that exact definition)")


SAME_NAME_NOTES = []        # same-name definitions added by an accepted removal commit (shown on the retirement line)


def removal_problem(root: Path, commit: str, removal: dict, exclude: str = "", source=None, ref: str = "HEAD"):
    """None when `commit` DELETED the exact definition the run reported missing (an AST diff of the defining module at
    `commit^` against `commit` shows its qualified name, or the module file, gone), nothing at `ref` defines it
    (importably, for the reproducer `source`) and the commit did not merely MOVE the body: a non-trivial body ADDED in
    the same commit under another name is a rename. Else why it is not accepted as a removal."""
    import ast
    full = (_git(root, "rev-parse", "--verify", "-q", f"{commit}^{{commit}}") or "").strip()
    if not full:
        return f"{commit!r} is not a commit of this repository"
    if not isinstance(removal, dict) or not removal.get("kind"):
        return "the run recorded no exactly checkable missing definition"
    kind, name = removal["kind"], removal.get("name")
    st = _git(root, "diff-tree", "--root", "-r", "--no-renames", "--name-status", "-m", "--first-parent", full) or ""
    changes = []
    for line in st.splitlines():
        bits = line.split("\t")
        if len(bits) == 2 and bits[1].endswith(".py"):
            changes.append((bits[0][0], bits[1]))
    parent = f"{full}^" if _git(root, "rev-parse", "--verify", "-q", f"{full}^") else None
    removed_shapes, removed_nodes, gone_here = [], [], False
    if kind == "module":
        wanted = [(None, name)]
    elif kind in ("name", "attr"):
        wanted = [(c["file"], c["qualname"]) for c in removal.get("candidates") or []
                  if isinstance(c, dict) and c.get("file") and c.get("qualname")]
        if not wanted:
            return (f"the error does not say where {name!r} was defined (the owner is not a file of this repository): "
                    f"nothing exact to check")
    elif kind == "global" and name and source:
        # a NameError for a name the reproducer got from `from M import *`: the modules it star-imports are the candidates
        try:
            stars = [n.module for n in ast.walk(ast.parse(source))
                     if isinstance(n, ast.ImportFrom) and n.module and not n.level and any(a.name == "*" for a in n.names)]
        except SyntaxError:
            stars = []
        wanted = [(pth, name) for pth in _tracked_py(root, parent or full) if any(m in _module_names(pth) for m in stars)]
        if not wanted:
            return (f"the NameError for {name!r} cannot be tied to a module the reproducer star-imports: nothing exact "
                    f"to diff")
    else:
        return f"a {kind!r} error names no definition that can be checked: nothing exact to diff"
    if kind in ("name", "attr") and parent:
        for pw, q in list(wanted):
            wanted += [w for w in _follow_reexports(root, parent, pw, q) if w not in wanted]
    for path_want, q in wanted:
        where = defined_at_head(root, "module" if kind == "module" else "def", q, exclude, ref, source)
        if where:
            return (f"a definition named {q!r} still exists ({where}), so this looks like a rename or a move, "
                    f"not a removal")
    if kind == "module":
        for status, path in changes:
            if status == "D" and name in _module_names(path):
                gone_here = True
                try:
                    removed_shapes.append(ast.dump(ast.parse(_blob(root, parent, path) or "")) if parent else "")
                except SyntaxError:
                    pass
        if not gone_here:
            return (f"commit {commit[:10]} does not delete the module {name!r} (its diff deletes no such file): name "
                    f"the commit whose diff removed it")
        for status, path in changes:
            if status == "A":
                try:
                    if ast.dump(ast.parse(_blob(root, full, path) or "")) in removed_shapes:
                        return f"commit {commit[:10]} adds {path} with the same content as the removed module: a rename or move"
                except SyntaxError:
                    pass
        return None
    for path_want, q in wanted:
        before = _blob(root, parent, path_want) if parent else None
        after = _blob(root, full, path_want)
        try:
            b_defs = _qual_defs(ast.parse(before)) if before else {}
            a_defs = _qual_defs(ast.parse(after)) if after else {}
        except SyntaxError:
            continue
        if q in b_defs and q not in a_defs:
            gone_here = True
            removed_shapes += [h for h in (_rename_shape(n) for n in b_defs[q]) if h]
            removed_nodes += list(b_defs[q])
    if not gone_here:
        return (f"commit {commit[:10]} does not delete {', '.join(repr(q) for _p, q in wanted)} from "
                f"{', '.join(p for p, _q in wanted)} (an AST diff of that module at {commit[:10]}^ against "
                f"{commit[:10]} shows it still defined, or never defined): name the commit whose diff removed it")
    removed_names = {q.rsplit(".", 1)[-1] for _p, q in wanted}
    removed_norm = [(_norm_stmts(n) if hasattr(n, "body") and isinstance(n.body, list) else None, _const_value(n),
                     _rename_shape(n) if not hasattr(n, "body") else None) for n in removed_nodes]
    for status, path in changes:                         # anything ADDED here that is the removed definition moved or renamed
        if status not in "AM":
            continue
        before = _blob(root, parent, path) if parent and status == "M" else None
        try:
            b_defs = _qual_defs(ast.parse(before)) if before else {}
            a_defs = _qual_defs(ast.parse(_blob(root, full, path) or ""))
        except SyntaxError:
            continue
        for nm, nodes in a_defs.items():
            if nm in b_defs:
                continue
            same_name = nm.rsplit(".", 1)[-1] in removed_names and nm not in b_defs
            importable = source is None or bool(_module_prefixes(path) & _imported_modules(source))
            for n in nodes:
                why = None
                if hasattr(n, "body") and isinstance(n.body, list) and not _trivial_body(n):
                    added = _norm_stmts(n)
                    if any(rn is not None and _near_identical(rn, added) for rn, _c, _v in removed_norm):
                        why = f"adds {nm!r} with a near-identical body"
                else:
                    cv = _const_value(n)
                    if cv is not None and any(c == cv for _r, c, _v in removed_norm):
                        why = f"adds {nm!r} with the same constant value {cv}"
                    elif _rename_shape(n) and any(v == _rename_shape(n) for _r, _c, v in removed_norm):
                        why = f"adds {nm!r} assigned the same value"
                if why is None and same_name:
                    if importable:
                        why = f"adds a definition with the same name {nm!r}"
                    else:                      # an unrelated same-name definition the reproducer cannot reach: not a move
                        SAME_NAME_NOTES.append(f"{nm} ({path}:{n.lineno})")
                if why:
                    return (f"commit {commit[:10]} {why} ({path}:{n.lineno}) as the removed definition: a move or a rename "
                            f"(rerecord the test against the new location instead)")
    return None


def removal_of(res):
    """The recorded removal evidence of a reproducer-frame target-gone run: what the exception's own attributes named."""
    f = res.failure
    if not isinstance(f, dict) or not f.get("kind"):
        return None
    return {k: f.get(k) for k in ("type", "kind", "name", "owner_module", "candidates")}


def removal_key(removal):
    return json.dumps({k: (removal or {}).get(k) for k in ("kind", "name", "candidates")}, sort_keys=True)


def _commit_exists(root: Path, commit) -> bool:
    return bool(commit) and _git(root, "cat-file", "-e", f"{commit}^{{commit}}") is not None


TOMB_DEADLINE = [None]     # the session brief sets a wall-clock deadline: unverified tombstones are then SKIPPED, labelled


def attested_at(root: Path, eid: str, raw: str):
    """The commit of a valid ATTESTATION of this tombstone (`reattest`): `.ledger/attestations/<id>.json` whose
    `tombstone_sha256` is the sha of the tombstone file as it is now. 'worktree' while the attestation is uncommitted,
    a commit hash once committed, None when there is none (or it does not match: it attests another tombstone)."""
    rel = f"{LEDGER_DIR}/{ATTEST_SUBDIR}/{eid}.json"
    f = Path(root) / rel
    try:
        a = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(a, dict) and a.get("id") == eid and a.get("tombstone_sha256") == hashlib.sha256(raw.encode()).hexdigest()):
        return None
    st = _git(root, "status", "--porcelain", "--", rel)
    commits = (_git(root, "log", "-m", "--first-parent", "--diff-filter=A", "--format=%H", "--", rel) or "").split()
    if st is None or st.strip() or not commits:
        return "worktree"
    return commits[0]


def tomb_origin(root: Path, eid: str, raw=None, at_head=False):
    """Where to judge a tombstone: ('worktree', None) while it is new (uncommitted: the working tree), ('commit', hash)
    = the commit that ADDED it, or the commit that added its newest valid attestation (deterministic: the same in every
    clone, whatever lands later), or ('unknown', depth) when that commit is not in this (shallow) clone."""
    rel = f"{LEDGER_DIR}/{TOMBSTONES_SUBDIR}/{eid}.json"
    if at_head:
        return "worktree", None
    st = _git(root, "status", "--porcelain", "--", rel)
    if st is None or st.strip():
        return "worktree", None
    commits = (_git(root, "log", "-m", "--first-parent", "--diff-filter=A", "--format=%H", "--", rel) or "").split()
    if not commits:
        return "worktree", None
    c = commits[0]
    if raw is not None:
        att = attested_at(root, eid, raw)
        if att == "worktree":
            return "worktree", None
        if att:
            c = att
    gd = (_git(root, "rev-parse", "--git-common-dir") or ".git").strip()
    sh = (Path(root) / gd / "shallow")
    try:
        boundary = set(sh.read_text().split()) if sh.is_file() else set()
    except OSError:
        boundary = set()
    if c in boundary:
        return "unknown", (_git(root, "rev-list", "--count", "HEAD") or "?").strip()
    return "commit", c


def missing_import(res):
    """The top-level name of the module a failed run could not import (ImportError / ModuleNotFoundError), else None."""
    f = getattr(res, "failure", None)
    if not isinstance(f, dict) or f.get("type") not in ("ImportError", "ModuleNotFoundError"):
        return None
    mod = f.get("name") if f.get("kind") == "module" else f.get("owner_module")
    return str(mod).split(".")[0] if mod else None


def untracked_imports(root: Path, res, exclude=()) -> list:
    """Repo files the (passing) run imported that git does not TRACK (untracked or git-ignored: neither is in a clone), so
    a fix that depends on them passes only here."""
    imported = [p for p in (getattr(res, "imported", None) or []) if p not in exclude and not p.startswith(LEDGER_DIR + "/")]
    if not imported:
        return []
    tracked = set((_git(root, "ls-files", "--", *imported) or "").split("\n"))
    return [p for p in imported if p not in tracked]


def _back_with_its_bug(root: Path, name: str, eid: str, rep: dict, recorded) -> list:
    """NB4: a removal tombstone whose removed object is importable again at HEAD (a revert, a re-add) is re-run, and goes
    red only when the reproducer fails with its ORIGINAL recorded failure ("removed code is back with its bug")."""
    import ast
    if not isinstance(recorded, dict) or not recorded.get("kind"):
        return []
    back = False
    if recorded["kind"] == "module":
        back = any(recorded.get("name") in _module_names(pth) for pth in _tracked_py(root, "HEAD"))
    else:
        for c in recorded.get("candidates") or []:
            try:
                tree = ast.parse(_blob(root, "HEAD", c["file"]) or "")
            except (SyntaxError, KeyError, TypeError):
                continue
            if c.get("qualname") in _qual_defs(tree):
                back = True
    if not back:
        return []
    res = run_source(root, rep, ref=None)
    if res.verdict == FAIL and res.signature and res.signature == rep.get("failure_signature"):
        return [f"tombstone {name}: removed code is back with its bug: {recorded.get('name')!r} is defined again at HEAD "
                f"and the recorded reproducer fails with its original {res.signature}. If the behaviour is wanted, "
                f"`{LEDGER_CMD} restore {eid}`"]
    return []


def _rerun_tombstoned(root: Path, name: str, eid: str, ent: dict, tomb: dict, notes, derived: str, unrecorded_fix=False) -> list:
    """Re-run a tombstone's RECORDED reproducer source at HEAD, once per clone (a local cache in .git/bug-ledger/ keyed
    by the tombstone's content hash; never committed). A tombstone of a fixed bug must PASS; a tombstone written with
    `--target-removed` is accepted only while the reproducer still fails in the target-gone class (not with the bug's
    own recorded failure), the missing symbol is still the recorded one, and nothing at HEAD defines it."""
    rep = ent.get("reproducer")
    if not isinstance(rep, dict) or derived not in ("closed-fixed", *OPEN_STATES):
        return []
    key = tomb.get("_key") or ""
    ref = tomb.get("_ref") or None
    if tomb.get("_skip"):
        return []
    if tomb.get("_unknown_depth") is not None:
        if notes is not None:
            notes.append(f"tombstone {name}: the commit that added it is not in this shallow clone (depth "
                         f"{tomb['_unknown_depth']}): not re-validated here; fetch more history, or run the check in a full clone")
        return []
    cached = cache_read(root, "tombstones", key) if key else None
    if cached:
        if isinstance(cached, dict) and cached.get("verdict") == "target-removed":
            return _back_with_its_bug(root, name, eid, rep, tomb.get("removal"))
        return []
    if TOMB_DEADLINE[0] is not None and time.time() > TOMB_DEADLINE[0]:
        if notes is not None:
            notes.append(f"tombstone {name}: not verified this session (the brief's time budget ran out); `check` verifies it")
        return []
    where = f"at {ref[:10]}" if ref else "in the working tree"        # the commit it really ran at, never "HEAD"
    res = run_source(root, rep, ref=ref)
    open_ = derived in OPEN_STATES
    claims_removal = tomb.get("target_removed") is True
    if res.verdict == PASS and not open_:
        cache_write(root, "tombstones", key, {"verdict": "passes", "at": time.time()}) if key else None
        return []
    gone, text = target_gone(res, rep)
    if gone and claims_removal:
        got, recorded = removal_of(res), tomb.get("removal")
        if not isinstance(recorded, dict) and isinstance(tomb.get("removal_symbol"), list) and tomb.get("removed_in"):
            sym = tomb["removal_symbol"]                  # written by an earlier release: judged like a current one, from the run
            if got and sym and got.get("name") == sym[-1]:
                recorded = got
                if notes is not None:
                    notes.append(f"tombstone {name}: legacy-format target-removed tombstone (symbol {sym}): re-validated "
                                 f"like a current one against {str(tomb['removed_in'])[:10]}")
            else:
                return [f"tombstone {name}: legacy-format removal tombstone names {sym} but the reproducer now fails on "
                        f"{(got or {}).get('name')!r}: not validated. {removal_advice(eid, tomb.get('removed_in'))}"]
        if not isinstance(recorded, dict) or not recorded.get("kind"):
            return [f"tombstone {name}: it claims code was removed but records no exactly checkable evidence of what "
                    f"(written by hand?). {removal_advice(eid)}"]
        mismatch = removal_key(got) != removal_key(recorded)
        rin = tomb.get("removed_in")
        if not _commit_exists(root, rin):
            if (_git(root, "rev-parse", "--is-shallow-repository") or "").strip() == "true":
                if notes is not None:
                    notes.append(f"tombstone {name}: removed_in {str(rin)[:10]} is not in this shallow clone: not validated here")
                return []
            return [f"tombstone {name}: removed_in {str(rin)[:10]!r} is not a commit of this repository"]
        why = removal_problem(root, rin, recorded, rep["target"].split("::")[0], rep.get("source"), ref or "HEAD")
        if why:
            return [f"tombstone {name}: removed_in {str(rin)[:10]}: {why}. {removal_exit(eid, rin)}"]
        if mismatch and notes is not None:
            notes.append(f"tombstone {name}: the reproducer ({where}) now fails first on {(got or {}).get('name')!r}, not on "
                         f"the recorded {recorded.get('name')!r}; the recorded removal still holds (its commit deletes it)")
        back = _back_with_its_bug(root, name, eid, rep, recorded)
        if back:
            return back
        if key:
            cache_write(root, "tombstones", key, {"verdict": "target-removed", "at": time.time()})
        if notes is not None:
            notes.append(f"tombstone {name}: retired as target-removed ({text.splitlines()[0][:120] if text else ''})")
        return []
    how = "FAILS" if res.verdict == FAIL else (f"cannot be judged ({res.why})" if res.verdict == ERROR else "PASSES")
    if open_:
        return [f"tombstone {name}: the entry it binds derives '{derived}' from its own events: an open bug cannot be "
                f"tombstoned (restore it with `{LEDGER_CMD} restore {eid}`). {removal_advice(eid)}"
                + ("" if not gone else " [the tombstone lacks the --target-removed flag]")]
    if gone and not claims_removal and not _own_failure(res, rep):
        return [f"tombstone {name}: the reproducer ({where}) cannot find what it tests ({text.splitlines()[0][:120] if text else ''}) "
                f"and the tombstone does not say the code was removed. {removal_advice(eid)}"]
    miss = missing_import(res) if res.verdict != PASS and not _own_failure(res, rep) else None
    if miss:
        loose = _git(root, "ls-files", "--others", "--", f":(glob)**/{miss}.py", f":(glob)**/{miss}/**") or ""
        if loose.strip():
            return [f"tombstone {name}: the reproducer ({where}) imports {miss!r}, an uncommitted file: it exists in the working "
                    f"tree but git does not track it (untracked or git-ignored), so the fix depends on a file no clone has. Commit it "
                    f"(`git add -f`), or `{LEDGER_CMD} restore {eid}` if the fix is not real"]
        return [f"tombstone {name}: cannot run here: {miss!r} is not importable in this environment (the reproducer "
                f"{where} fails with {res.signature or res.why}). If the current code is fine, "
                f"`{LEDGER_CMD} reattest {eid}` re-runs it here and writes an attestation to commit; otherwise "
                f"`{LEDGER_CMD} restore {eid}`"]
    if unrecorded_fix:
        return [f"tombstone {name}: the entry it embeds claims a fix that no committed version of the entry records, "
                f"and its reproducer {how} {where}: the bug is still open (restore the entry with "
                f"`{LEDGER_CMD} restore {eid}`)."]
    miss = (res.failure or {}).get("name") if isinstance(res.failure, dict) else None
    sig = f"{res.signature or res.why}" + (f": {miss!r} is missing" if miss else "")
    return [f"tombstone {name}: the entry is closed-fixed but its reproducer {how} {where}"
            f"{' with its recorded failure' if _own_failure(res, rep) else ' (' + sig + ')'}: "
            f"a regressed bug cannot be tombstoned (restore it with `{LEDGER_CMD} restore {eid}`). If the API "
            f"changed on purpose, update the reproducer and `rerecord` it first. If the current code is fine and only "
            f"this environment differs, `{LEDGER_CMD} reattest {eid}`."]


def _embedded_tombstone_problems(root: Path, name: str, eid: str, emb, notes, tomb=None) -> list:
    """A tombstone whose bound content is in no committed version (a squash merge, a squashed fix+tombstone pair,
    a rewritten history, or a hand-written one) is judged on the entry it EMBEDS: well formed; derives a closed
    state from its own events (a `fixed` event present for closed-fixed), or an open one under a `--target-removed`
    tombstone; its events contain every event of every committed version; and its embedded reproducer is RUN at HEAD
    (once per clone): it must PASS, or fail in the target-gone class under a tombstone written with `--target-removed`."""
    tomb = tomb if isinstance(tomb, dict) else {}
    if not isinstance(emb, dict):
        return [f"tombstone {name}: the entry it embeds is not a JSON object"]
    errs = validate_entry(emb, f"{eid}.json")
    if errs:
        return [f"tombstone {name}: the entry it embeds is malformed ({'; '.join(errs)[:160]})"]
    derived = derived_from_events(emb)
    open_ok = tomb.get("target_removed") is True and derived in OPEN_STATES and emb.get("state") == derived
    if not (str(derived).startswith("closed-") and emb.get("state") == derived) and not open_ok:
        return [f"tombstone {name}: the entry it embeds derives '{derived}' from its own events: an open bug cannot "
                f"be tombstoned (restore it with `{LEDGER_CMD} restore {eid}`). {removal_advice(eid)}"]
    if derived == "closed-fixed" and not _events(emb, "fixed"):
        return [f"tombstone {name}: the embedded entry is closed-fixed but its history has no `fixed` event"]
    seen, keys = 0, set()
    for c, t in committed_texts(root, eid):
        try:
            old = json.loads(t)
        except ValueError:
            continue
        if isinstance(old, dict) and isinstance(old.get("history"), list):
            seen += 1
            keys |= {_event_key(e) for e in old["history"]}
            if not is_subsequence(old["history"], emb["history"]):
                return [f"tombstone {name}: the entry it embeds lacks events committed in {c[:10]}: it is not a "
                        f"later version of that entry (a hand-written or truncated tombstone)"]
    if not seen and notes is not None:
        notes.append(f"tombstone {name}: no committed version of {eid} exists on this branch (squash or rebase); "
                     f"accepted on the entry it embeds, which derives {derived}")
    nc = newest_committed(root, eid)
    why = reproducer_continuity(nc[2], emb) if nc else None
    if why or (isinstance(emb.get("reproducer"), dict) and emb["reproducer"].get("kind") == "pytest"
               and chain_problems(emb)):
        return [f"tombstone {name}: the entry it embeds is not a later version of the committed entry: "
                f"{why or chain_problems(emb)[0]}"]
    fixed = _events(emb, "fixed")
    unrecorded = bool(fixed) and _event_key(fixed[-1]) not in keys
    return _rerun_tombstoned(root, name, eid, emb, tomb, notes, derived, unrecorded)


def tombstone_problems(root: Path, notes=None, only=None, at_head=False) -> list:
    """A tombstone must have been written by `tombstone`: id, reason, content_sha256, last_derived. The check
    never trusts last_derived: it finds the bound content in git history, requires it to be the entry's NEWEST
    committed version, validates that entry, re-derives its state from its OWN events (open => red) and RE-RUNS its
    recorded reproducer at HEAD once per clone (a regressed bug cannot be tombstoned, hand-written or not)."""
    d = Path(root) / LEDGER_DIR / TOMBSTONES_SUBDIR
    problems = []
    if not d.is_dir():
        return problems
    has_git = _git(root, "rev-parse", "--verify", "-q", "HEAD") is not None
    shallow = (_git(root, "rev-parse", "--is-shallow-repository") or "").strip() == "true"
    skipped = 0
    for f in sorted(d.glob("*.json")):
        eid = f.stem
        if only is not None and eid != only:
            continue
        try:
            raw = f.read_text(encoding="utf-8")
            t = json.loads(raw)
        except (OSError, ValueError):
            problems.append(f"tombstone {f.name}: unreadable JSON")
            continue
        if has_git and not at_head:
            rel = f"{LEDGER_DIR}/{TOMBSTONES_SUBDIR}/{f.name}"
            adds = (_git(root, "log", "-m", "--first-parent", "--diff-filter=A", "--format=%H", "--", rel) or "").split()
            was = _git(root, "show", f"{adds[0]}:./{rel}") if adds else None
            if was is not None and was != raw:
                problems.append(f"tombstone {f.name}: edited after the commit that added it ({adds[0][:10]}): a tombstone is "
                                f"write-once, and a field written into it is evidence to re-derive, never a fact. Restore it "
                                f"(`git checkout {adds[0][:10]} -- {rel}`)")
                continue
        tkey = hashlib.sha256(raw.encode()).hexdigest()
        sha = t.get("content_sha256") if isinstance(t, dict) else None
        if not (isinstance(t, dict) and t.get("id") == eid and _nonempty_str(t.get("reason"))
                and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)
                and t.get("last_derived") in ("passing", "unreproduced", "closed")):
            why = ""
            if isinstance(t, dict) and t.get("last_derived") in ("open", "regressed", "reproduced", "patched"):
                why = f" (it was {t.get('last_derived')} when deleted: an open bug cannot be tombstoned)"
            problems.append(f"tombstone {f.name}: not written by `{LEDGER_CMD} tombstone` (needs id, reason, "
                            f"content_sha256 and last_derived passing/unreproduced/closed){why}")
            continue
        if not has_git:
            continue                      # nothing to verify against: the field checks above are all there is
        tomb = dict(t, _key=tkey)
        origin, where = tomb_origin(root, eid, raw, at_head)
        if origin == "commit":
            tomb["_key"], tomb["_ref"] = f"{tkey}-{where[:16]}-{_checker_hash()}", where
            since = os.environ.get(TOMBSTONES_SINCE_ENV, "").strip()
            if since and subprocess.run(["git", "merge-base", "--is-ancestor", where, since], cwd=str(root),
                                        capture_output=True).returncode == 0:
                skipped += 1
                tomb["_skip"] = True
        elif origin == "unknown":
            tomb["_unknown_depth"] = where
        else:
            tomb["_key"] = ""                       # a NEW tombstone is judged on the working tree and never cached
        texts = committed_texts(root, eid)
        bound = next(((c, tx) for c, tx in texts if hashlib.sha256(tx.encode()).hexdigest() == sha), None)
        if bound is None and isinstance(t.get("entry"), dict):
            problems.extend(_embedded_tombstone_problems(root, f.name, eid, t["entry"], notes, tomb))
            continue
        if bound is not None and json.loads(bound[1]) != t.get("entry"):
            problems.append(f"tombstone {f.name}: the entry it embeds is not the entry file committed in {bound[0][:10]} "
                            f"(its history, flags and dates are re-derived from git, never read from the embedded copy)")
        if bound is None:
            if not shallow:
                problems.append(f"tombstone {f.name}: content_sha256 matches no committed version of the entry in git "
                                f"history (a hand-written tombstone, or the entry was never committed)")
            continue
        newest = newest_committed(root, eid)
        try:
            entry = json.loads(bound[1])
        except ValueError:
            entry = None
        if newest is None or entry is None or newest[1] != bound[1]:
            problems.append(f"tombstone {f.name}: bound to {bound[0][:10]}, which is not the entry's newest committed "
                            f"version (a tombstone must bind the last committed content)")
            continue
        errs = validate_entry(entry, f"{eid}.json")
        derived = derived_from_events(entry)
        if errs:
            problems.append(f"tombstone {f.name}: the entry it binds is malformed ({'; '.join(errs)[:160]})")
        elif derived in OPEN_STATES or entry.get("state") in OPEN_STATES:
            problems.extend(_rerun_tombstoned(root, f.name, eid, entry, tomb, notes, derived if derived in OPEN_STATES
                                              else entry.get("state")))
        elif derived == "closed-fixed":
            problems.extend(_rerun_tombstoned(root, f.name, eid, entry, tomb, notes, derived))
    if skipped and notes is not None:
        notes.append(f"{skipped} tombstone(s) added at or before {os.environ.get(TOMBSTONES_SINCE_ENV)} were not "
                     f"re-validated (--tombstones-since); the structural checks still ran")
    return problems


def exclusive_names(root: Path) -> set:
    """Fixture names that make a reproducer EXCLUSIVE (a fixture that drops and recreates a shared schema, say): its
    entry runs alone in `check` and `fix`, is never cached and never run by the session brief."""
    names = {n for n in os.environ.get(EXCLUSIVE_ENV, "").split(",") if n.strip()}
    try:
        cfg = json.loads((Path(root) / LEDGER_DIR / CONFIG_FILE).read_text(encoding="utf-8"))
        v = cfg.get("exclusive_fixtures") if isinstance(cfg, dict) else None
        if isinstance(v, list):
            names |= {n for n in v if isinstance(n, str)}
    except (OSError, ValueError):
        pass
    return {n.strip() for n in names}


UNKNOWN_PLAN = "<fixture plan unknown>"
_FIXTURE_LINE = re.compile(r"^(\w+) -- (.+?)(?::(\d+))?$")
_LOC_LINE = re.compile(r"^-+ \((.+?):(\d+)\) -+$")
PLAN_TIMEOUT = 300


def _plan_key(root: Path, rep: dict):
    """What the fixture plan of one reproducer depends on: its target, its file, and the test environment (every
    conftest.py / __init__.py above it, the test-support modules it reaches, pytest's configuration)."""
    rel = rep["target"].split("::")[0]
    try:
        fsha = hashlib.sha256((Path(root) / rel).read_bytes()).hexdigest()
    except OSError:
        return None
    blob = json.dumps({"target": rep["target"], "file": fsha, "env": conftest_hashes(root, rep["target"])},
                      sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def _plan_cached(root: Path, key):
    rec = cache_read(root, "plans", key) if key else None
    if not isinstance(rec, dict) or not isinstance(rec.get("fixtures"), list):
        return None
    if rec.get("digest") != hashlib.sha256((key + json.dumps(rec["fixtures"])).encode()).hexdigest():
        return None                                      # edited by hand: ignored, recomputed
    return rec["fixtures"]


def _parse_plans(root: Path, out: str) -> dict:
    """{(real file path, line): set of fixture names} from `pytest --fixtures-per-test -v` output."""
    plans, cur = {}, None
    for line in (out or "").splitlines():
        m = _LOC_LINE.match(line.strip())
        if m:
            cur = (os.path.realpath(os.path.join(str(root), m.group(1))), int(m.group(2)))
            plans.setdefault(cur, set())
            continue
        if line.startswith("-"):
            cur = None if "fixtures used by" in line else cur
            continue
        m = _FIXTURE_LINE.match(line.rstrip())
        if m and cur is not None and not line.startswith(" "):
            plans[cur].add(m.group(1))
    return plans


def _collect_plans(root: Path, reps: dict) -> dict:
    """ONE pytest collection (`--fixtures-per-test -v`: `-q` hides fixtures whose name starts with `_`) over every
    reproducer file. {eid: sorted fixtures, or None when it could not be listed}."""
    out_res = {eid: None for eid in reps}
    todo = {eid: r for eid, r in reps.items() if (Path(root) / r["target"].split("::")[0]).is_file()}
    if not todo:
        return out_res
    env = {k: v for k, v in os.environ.items() if k != GUARD_ENV}
    nodes = sorted({r["target"] for r in todo.values()})
    def run(ns):
        try:
            r = subprocess.run([sys.executable, "-m", "pytest", "--fixtures-per-test", "-v", "-p", "no:cacheprovider",
                                "-m", "", "--rootdir", str(root), *ns], cwd=str(root), capture_output=True, text=True,
                               timeout=PLAN_TIMEOUT, env=env)
        except (OSError, subprocess.SubprocessError):
            return {}
        _RUNS[0] += 1
        return _parse_plans(root, r.stdout)
    plans = run(nodes)
    for eid, r in todo.items():
        f, lines = locate_test(root, r["target"])
        lines = {n + d for n in lines for d in (0, 1)}    # pytest 9 prints the def line + 1; older ones the def line
        got = [plans[(f, ln)] for ln in lines if (f, ln) in plans] if f else []
        if not got:                                      # the batch lost it (a collection error elsewhere): alone
            alone = run([r["target"]])
            got = [alone[(f, ln)] for ln in lines if (f, ln) in alone] if f else []
        if got:
            out_res[eid] = sorted(set().union(*got))
    return out_res


def fixture_plans(root: Path, items: list) -> dict:
    """{eid: sorted fixture names, or None (unknown)} for the pytest reproducers among `items`, computed AT RUN TIME in
    one batched collection (cached by the reproducer file hash and the test environment hash, in .git/bug-ledger)."""
    reps = {e["id"]: e["reproducer"] for e in items
            if isinstance(e.get("reproducer"), dict) and e["reproducer"].get("kind") == "pytest"
            and e.get("state") in RUN_STATES}
    plans, need, keys = {}, {}, {}
    for eid, rep in reps.items():
        key = keys[eid] = _plan_key(root, rep)
        cached = _plan_cached(root, key)
        if cached is not None:
            plans[eid] = cached
        else:
            need[eid] = rep
    if need:
        got = _collect_plans(root, need)
        for eid, fx in (got if isinstance(got, dict) else {}).items():
            plans[eid] = fx
            if fx is not None and keys.get(eid):
                cache_write(root, "plans", keys[eid],
                            {"fixtures": fx, "digest": hashlib.sha256((keys[eid] + json.dumps(fx)).encode()).hexdigest()})
    for eid in reps:
        plans.setdefault(eid, None)                      # a plan nobody could compute is UNKNOWN, never "no fixtures"
    return plans


def exclusive_entries(root: Path, items: list) -> dict:
    """{eid: [reasons]} for every entry that must run ALONE: the exclusive fixtures its plan contains, or UNKNOWN_PLAN
    when exclusive names are configured and its plan cannot be computed (FAIL CLOSED)."""
    names = exclusive_names(root)
    if not names:
        return {}
    plans = fixture_plans(root, items)
    out = {}
    for eid, fx in plans.items():
        if fx is None:
            out[eid] = [UNKNOWN_PLAN]
        elif set(fx) & names:
            out[eid] = sorted(set(fx) & names)
    return out


def entry_exclusive(root: Path, entry: dict) -> list:
    return exclusive_entries(root, [entry]).get(entry.get("id"), [])


def evaluate_all(root: Path, items: list, workers: int, timeout: int = DEFAULT_TIMEOUT) -> list:
    """Evaluate entries in parallel (`workers` at a time); an entry with `serial: true`, or one that uses an exclusive
    fixture (or whose fixture plan is unknown while exclusive names are configured), runs ALONE, after the batch."""
    excl = exclusive_entries(root, items)
    def alone(e):
        return bool(e.get("serial")) or e["id"] in excl
    par = [e for e in items if not alone(e)]
    ser = [e for e in items if alone(e)]
    done = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        for e, ev in zip(par, ex.map(lambda e: evaluate_entry(Path(root), e, timeout), par)):
            done[e["id"]] = ev
    for e in ser:
        done[e["id"]] = evaluate_entry(Path(root), e, timeout)
    return [done[e["id"]] for e in items]


def _fixed_target(root: Path, entries: dict, x: str, seen=()):
    """True when entry `x` is closed-fixed (as an entry, through a duplicate chain, or as a tombstoned fixed bug)."""
    if x in seen:
        return False
    e = entries.get(x)
    if e is not None:
        if e.get("state") == "closed-fixed":
            return True
        return e.get("state") == "closed-duplicate" and _fixed_target(root, entries, e.get("duplicate_of"), seen + (x,))
    try:
        t = json.loads((Path(root) / LEDGER_DIR / TOMBSTONES_SUBDIR / f"{x}.json").read_text(encoding="utf-8"))
        return isinstance(t.get("entry"), dict) and t["entry"].get("state") == "closed-fixed"
    except (OSError, ValueError, AttributeError):
        return False


def duplicate_problems(root: Path, entries: dict) -> list:
    """A duplicate of a FIXED bug claims "the same bug, already fixed": its own reproducer must PASS now. One that still
    fails is a live bug that left every list."""
    out = []
    for eid, e in sorted(entries.items()):
        rep = e.get("reproducer")
        if e.get("state") != "closed-duplicate" or not isinstance(rep, dict) or not _fixed_target(root, entries, e.get("duplicate_of")):
            continue
        res = run_reproducer(Path(root), rep)
        if res.verdict != PASS:
            out.append(f"{eid}.json: duplicate of {e.get('duplicate_of')}, which is fixed, but its own reproducer "
                       f"{rep.get('target')} still {'FAILS' if res.verdict == FAIL else 'cannot be judged (' + str(res.why) + ')'}: a "
                       f"duplicate of a fixed bug whose reproducer still fails is a live bug. `{LEDGER_CMD} reopen {eid}`")
    return out


def run_check(root: Path, workers=None, timeout: int = DEFAULT_TIMEOUT) -> Report:
    t0 = time.time()
    HIST_ROOT[0] = Path(root)
    workers = DEFAULT_WORKERS if workers is None else workers
    prune_stale_worktrees(root)               # the pytest check path prunes what a SIGKILLed run left behind
    runs0 = _RUNS[0]
    entries, problems = load_entries(Path(root))
    items = [entries[k] for k in sorted(entries)]
    evals = evaluate_all(Path(root), items, workers, timeout)
    hp, notes = history_problems(Path(root)) if bugs_dir(Path(root)).is_dir() else ([], [])
    notes = list(notes)
    tp = tombstone_problems(Path(root), notes)
    dp = duplicate_problems(Path(root), entries)
    problems = list(problems) + hp + tp + dp + [e.problem for e in evals if e.problem]
    infos = [i for e in evals for i in e.info]
    return Report(evals, problems, time.time() - t0,
                  list(notes) + [e.note for e in evals if e.note] + [w for e in evals for w in e.warnings] + infos + ENV_WARNINGS,
                  runs=_RUNS[0] - runs0, workers=workers)


def format_problems(report: Report) -> str:
    return (report.cost_line + "\n" + "\n".join(f"  - {p}" for p in report.problems)
            + "".join(f"\n  ({n})" for n in report.notes))


# --------------------------------------------------------------------------- the pytest test
def test_bug_ledger_consistency(capsys):
    import pytest
    if os.environ.get(GUARD_ENV):
        pytest.skip("bug-ledger check is already running (recursion guard)")
    root = find_root(Path(__file__).parent)
    if root is None:
        pytest.fail(f"no {LEDGER_DIR}/ directory found above {Path(__file__).parent}: ledger not adopted "
                    f"here, or not copied into this environment (run `{LEDGER_CMD} install`)")
    with cleanup_on_signals():
        report = run_check(root)
    # capsys.disabled() writes straight to the real terminal and flushes, in every buffering/capture mode
    # (terminalreporter.write_line lost the line under PYTHONUNBUFFERED=1).
    with capsys.disabled():
        print("\n" + report.cost_line, flush=True)
        for note in report.notes:
            print(f"bug-ledger: {note}", flush=True)
    assert not report.problems, "\n" + format_problems(report)
