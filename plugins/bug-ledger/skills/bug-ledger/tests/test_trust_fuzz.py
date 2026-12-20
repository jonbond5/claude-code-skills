"""S0: the trust audit as a test. For each of eight ledger states and every field of the files it holds, apply plausible
one-field hand edits (change the value, delete the key, date 2020-01-01, empty a list, swap a commit for another real
commit), COMMIT, and assert on what the real CLI / pytest check / a fresh clone PRODUCE: either all three go red, or the
status, brief and retirements output is unchanged AND tests/trust_table.py lists the field as display-only."""
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from conftest import SKILL, make_repo, sh, git
from fuzz_scenarios import SCENARIOS
import trust_table

WORKERS = int(os.environ.get("BUG_LEDGER_FUZZ_WORKERS", "8"))
DATE = "2020-01-01T00:00:00Z"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
DATEISH = re.compile(r"(^|\.|_)(at|deleted_at|recorded_at)$")


def _leaves(o, path=(), out=None):
    out = [] if out is None else out
    if isinstance(o, dict):
        for k, v in o.items():
            _leaves(v, path + (k,), out)
    elif isinstance(o, list) and o and all(isinstance(x, dict) for x in o):
        for i, x in enumerate(o):
            _leaves(x, path + (i,), out)
    else:
        out.append((path, o))
    return out


def _fmt(path):
    s = ""
    for p in path:
        s += f"[{p}]" if isinstance(p, int) else (("." if s else "") + p)
    return s


def _pattern(path):
    return re.sub(r"\[[0-9]+\]", "[]", _fmt(path))


def _get(o, path):
    for p in path:
        o = o[p]
    return o


def _edits(path, value, commits):
    """[(kind, new value or DELETE)] for one leaf."""
    DELETE = object()
    key = str(path[-1])
    out = [("value", ("tampered" if value is None or isinstance(value, (str, list)) else
                      (not value if isinstance(value, bool) else value + 1))), ("delete", DELETE)]
    if isinstance(value, str) and (DATEISH.search(key) or re.match(r"^\d{4}-\d\d-\d\dT", value)):
        out.append(("date-2020", DATE))
    if isinstance(value, str) and HEX40.match(value):
        out.append(("swap-commit", next(c for c in commits if c != value)))
    if isinstance(value, list):
        out.append(("empty-list", []))
    return out, DELETE


def _sample(leaves, kind):
    """Every leaf of the file; of a history list only the first and the last event; of a tombstone's bound entry (an
    exact copy of one blob) only the history, state, title, fix_commit, target and seal."""
    seen_idx = {}
    for path, _ in leaves:
        idx = [p for p in path if isinstance(p, int)]
        if idx:
            seen_idx.setdefault(_pattern(path), set()).add(idx[0])
    out = []
    for path, v in leaves:
        pat = _pattern(path)
        idx = [p for p in path if isinstance(p, int)]
        if idx:
            ids = sorted(seen_idx[pat])
            if idx[0] not in (ids[0], ids[-1]):
                continue
        if kind == "tombstone" and path[0] == "entry" and not (
                path[1] in ("history", "state", "title", "fix_commit", "seal", "id") or path[1:3] == ("reproducer", "target")):
            continue
        out.append((path, v))
    return out


NORM = [(re.compile(r"\b\d+(\.\d+)?s\b"), "Ns"), (re.compile(r"\b\d+ ?(min|h|d|s)\b ago"), "N ago"),
        (re.compile(r"\bin [0-9a-f]{7,40}\b"), "in C"), (re.compile(r"\bat [0-9a-f]{7,40}\b"), "at C"),
        (re.compile(r"BUG LEDGER \([^)]*\)"), "BUG LEDGER (R)"), (re.compile(r"cached N ago"), "cached"),
        (re.compile(r"; also last known.*?(?=\(derived)"), " "), (re.compile(r"\[cached[^\]]*\]"), "[cached]")]


def _norm(s):
    for rx, rep in NORM:
        s = rx.sub(rep, s)
    return s


def _ledger(path, env, *args):
    return sh([sys.executable, "-m", "bug_ledger", *args], path, env=env)


def _surfaces(path, env):
    _ledger(path, env, "session-brief")                       # warm the brief's cache: the second run is the steady state
    return tuple(_norm(_ledger(path, env, *a).text) for a in (("status",), ("session-brief",), ("retirements", "--days", "3650")))


def _three(path, env, tmp):
    c = _ledger(path, env, "check")
    p = sh([sys.executable, "-m", "pytest", "tests/test_bug_ledger.py", "-q", "-p", "no:cacheprovider"], path, env=env)
    tmp.mkdir(parents=True, exist_ok=True)
    fresh = tmp / "fresh"
    sh(["git", "clone", "-q", str(path), str(fresh)], tmp, env=env)
    f = _ledger(fresh, env, "check")
    return c, p, f


def _apply(src, name, tmp_root, env, relfile, path, kind_edit, new, DELETE, commits, orig_surfaces):
    work = tmp_root / name
    shutil.copytree(src, work, symlinks=True)
    target = work / relfile
    data = json.loads(target.read_text())
    parent = _get(data, path[:-1]) if len(path) > 1 else data
    if new is DELETE:
        del parent[path[-1]]
    else:
        parent[path[-1]] = new
    target.write_text(json.dumps(data, indent=2) + "\n")
    git(work, "add", "-A")
    git(work, "commit", "-qm", f"one-field edit {name}")
    c, p, f = _three(work, env, work.parent / (name + "_x"))
    red = (c.rc != 0, p.rc != 0, f.rc != 0)
    same = None
    if not all(red):
        same = _surfaces(work, env) == orig_surfaces
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(work.parent / (name + "_x"), ignore_errors=True)
    return red, same


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_every_one_field_edit_is_red_or_display_only(scenario, tmp_path):
    repo = make_repo(tmp_path / "base")
    ids = SCENARIOS[scenario](repo)
    env = repo.env()
    commits = git(repo.path, "rev-list", "--all").split()
    orig = _surfaces(repo.path, env)
    assert orig == _surfaces(repo.path, env), "the surfaces are not deterministic: the unchanged control would be noise"
    files = sorted((repo.path / ".ledger").glob("*/*.json"))
    jobs, undocumented = [], []
    for f in files:
        kind = {"tombstones": "tombstone", "attestations": "attestation"}.get(f.parent.name, "entry")
        data = json.loads(f.read_text())
        for path, value in _sample(_leaves(data), kind):
            row = trust_table.row_for(kind, _fmt(path))
            if row is None:
                undocumented.append(f"{kind}:{_fmt(path)}")
                continue
            edits, DELETE = _edits(path, value, commits)
            for ek, new in edits:
                jobs.append((f, kind, path, ek, new, DELETE, row))
    assert not undocumented, f"fields missing from tests/trust_table.py: {sorted(set(undocumented))}"
    results = []
    tmp_root = tmp_path / "edits"
    tmp_root.mkdir()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(_apply, repo.path, f"e{i}", tmp_root, env, str(f.relative_to(repo.path)), path, ek, new, DELETE,
                          commits, orig) for i, (f, kind, path, ek, new, DELETE, row) in enumerate(jobs)]
        results = [x.result() for x in futs]
    bad = []
    for (f, kind, path, ek, new, DELETE, row), (red, same) in zip(jobs, results):
        label = f"{f.parent.name}/{_fmt(path)} [{ek}]"
        if all(red):
            continue
        if row[2] == "display-only" and same:
            continue
        bad.append(f"{label}: red(check,pytest,fresh)={red}, surfaces unchanged={same}, table role={row[2]}")
    assert not bad, f"{len(bad)} of {len(jobs)} one-field edits changed something without going red:\n  " + "\n  ".join(bad)


def test_the_trust_md_is_generated_from_the_table():
    assert (SKILL / "docs" / "trust.md").read_text() == trust_table.render()
