#!/usr/bin/env python3
"""affected.py BASE..HEAD : which test files to run mid-change, with a reason for each.

Reads the map that tools/testsel/trace_plugin.py wrote (.test-state/testmap/<tree-sha>.json).
UNKNOWN MEANS ALL. Every test file is selected (reason "ALL: ...") when any of these holds:
  - no map exists for an ancestor of BASE, or the map was made on a dirty tree;
  - the nearest map is more than MAX_STALE commits behind BASE;
  - the Python/venv hash of a suite differs from the map's, or the map has no entry for a suite;
  - a changed file is conftest.py, pytest.ini, a requirements file, or a helper .py under tests/ that is not test_*.py;
  - a changed file ran outside any test (collection, session/module/class fixtures);
  - a changed file is in no test's trace (and is not a test file), unless it was added or deleted in a directory
    that some test listed.
Always selected: changed or new test files, every test that started a subprocess, every test whose trace
(executed, opened, imported) contains a changed file.

This is for mid-change runs only. It never replaces the sealed full suite before a merge, the safety and attack
checks, or release gates.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
from pathlib import Path

MAX_STALE = 50
DEFAULT_SUITES = ("apps/backend", "apps/terminal")
ALWAYS_ALL_NAMES = ("conftest.py", "pytest.ini", "setup.cfg", "pyproject.toml", "tox.ini")


def git(repo, *args, check=True) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


def venv_hash_of(python: str) -> str:
    """The trace plugin's env_hash(), computed in the suite's own interpreter."""
    here = str(Path(__file__).resolve().parent)
    code = f"import sys; sys.path.insert(0, {here!r}); import trace_plugin; print(trace_plugin.env_hash())"
    return subprocess.run([python, "-c", code], capture_output=True, text=True, check=True).stdout.strip()


def default_env_hash(suite: str) -> str:
    name = "ECHO_TERMINAL_PY" if suite.endswith("terminal") else "ECHO_BACKEND_PY"
    fallback = "c1-term-venv" if suite.endswith("terminal") else "c1-venv"
    py = os.environ.get(name) or str(Path.home() / ".cache/echo" / fallback / "bin/python")
    return venv_hash_of(py if os.path.exists(py) else sys.executable)


def all_tests(repo, head, suites) -> list[str]:
    files = git(repo, "ls-tree", "-r", "--name-only", head).splitlines()
    out = []
    for f in files:
        for s in suites:
            pre = "" if s == "." else s + "/"
            parts = f[len(pre):].split("/") if f.startswith(pre) else []
            if parts and parts[0] == "tests" and fnmatch.fnmatch(parts[-1], "test_*.py"):
                out.append(f)
    return sorted(out)


def find_map(repo, base, map_dir):
    """Newest-by-ancestry map whose commit is an ancestor of (or equal to) base. Returns (map, reason_if_none)."""
    best = None
    for p in sorted(Path(map_dir).glob("*.json")):
        try:
            m = json.loads(p.read_text())
        except ValueError:
            continue
        c = m.get("commit")
        if not c or subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", c, base],
                                   capture_output=True).returncode:
            continue
        behind = int(git(repo, "rev-list", "--count", f"{c}..{base}"))
        if best is None or behind < best[0]:
            best = (behind, m)
    if best is None:
        return None, 0
    return best[1], best[0]


def is_always_all(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    if name in ALWAYS_ALL_NAMES:
        return f"{path} is a test-runner config"
    if fnmatch.fnmatch(name, "requirements*"):
        return f"{path} is a requirements file"
    parts = path.split("/")
    if "tests" in parts[:-1] and name.endswith(".py") and not fnmatch.fnmatch(name, "test_*.py"):
        return f"{path} is a test helper outside test_*.py"
    return None


def is_test_file(path: str) -> bool:
    parts = path.split("/")
    return "tests" in parts[:-1] and fnmatch.fnmatch(parts[-1], "test_*.py")


def select(repo, base, head, map_dir=None, suites=DEFAULT_SUITES, env_hash_fn=default_env_hash, worktree=False):
    """Returns (all_reason or None, {test_path: [reasons]})."""
    repo = Path(repo)
    map_dir = Path(map_dir) if map_dir else repo / ".test-state" / "testmap"
    m, behind = find_map(repo, base, map_dir) if map_dir.is_dir() else (None, 0)
    if m is None:
        return "no trace map for an ancestor of BASE (trace map not yet built)", {}
    if m.get("dirty"):
        return "the trace map was made on a dirty tree", {}
    if behind > MAX_STALE:
        return f"the trace map is {behind} commits behind BASE (limit {MAX_STALE})", {}
    for s in suites:
        if s not in m.get("suites", {}):
            return f"the trace map has no entry for suite {s}", {}
        if m["suites"][s].get("env") != env_hash_fn(s):
            return f"the Python/venv hash of suite {s} differs from the map's", {}
    status = {}
    for line in git(repo, "diff", "--name-status", "--no-renames", f"{m['commit']}", head).splitlines():
        st, _, path = line.partition("\t")
        status[path] = st[0]
    if worktree:
        for line in git(repo, "diff", "--name-status", "--no-renames", head).splitlines():
            st, _, path = line.partition("\t")
            status.setdefault(path, st[0])
        for path in git(repo, "ls-files", "--others", "--exclude-standard").splitlines():
            status.setdefault(path, "A")
    picks: dict[str, list[str]] = {}

    def add(t, why):
        picks.setdefault(t, [])
        if why not in picks[t]:
            picks[t].append(why)

    glob = set()
    for s in suites:
        glob |= set(m["suites"][s].get("global", []))
    tests = m["tests"]
    for path, st in sorted(status.items()):
        why = is_always_all(path)
        if why:
            return why, {}
        if path in glob:
            return f"{path} ran outside any test (collection or a shared fixture)", {}
        hit = False
        if is_test_file(path):
            hit = True
            if st != "D":
                add(path, "test file changed or new")
        for t, info in sorted(tests.items()):
            for kind in ("executed", "opened", "imports"):
                if path in info.get(kind, ()):
                    add(t, f"{kind}: {path}")
                    hit = True
        if not hit and st in "AD":
            parent = path.rsplit("/", 1)[0] if "/" in path else "."
            for t, info in sorted(tests.items()):
                if parent in info.get("dirs", ()):
                    add(t, f"lists directory {parent} ({'added' if st == 'A' else 'deleted'} {path})")
                    hit = True
        if not hit:
            return f"{path} is in no test's trace (unknown)", {}
    for t, info in sorted(tests.items()):
        if info.get("subprocess"):
            add(t, "starts a subprocess (always run)")
    # only tests that still exist at HEAD
    existing = set(all_tests(repo, head, suites))
    return None, {t: r for t, r in picks.items() if t in existing}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("range", help="BASE..HEAD (HEAD defaults to HEAD)")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--map-dir", help="default: <repo>/.test-state/testmap")
    ap.add_argument("--suites", default=",".join(DEFAULT_SUITES), help="comma list of suite dirs (tests are in <dir>/tests)")
    ap.add_argument("--worktree", action="store_true", help="also count uncommitted and untracked changes")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    base, _, head = a.range.partition("..")
    head = head or "HEAD"
    repo = Path(git(a.repo, "rev-parse", "--show-toplevel"))
    suites = tuple(s for s in a.suites.split(",") if s)
    base, head = git(repo, "rev-parse", base), git(repo, "rev-parse", head)
    why_all, picks = select(repo, base, head, a.map_dir, suites, worktree=a.worktree)
    if why_all:
        picks = {t: [f"ALL: {why_all}"] for t in all_tests(repo, head, suites)}
    if a.json:
        print(json.dumps({"all": why_all, "tests": picks}, indent=1))
    else:
        for t, r in sorted(picks.items()):
            print(f"{t}\t{'; '.join(r)}")
        print(f"# {len(picks)} test files{' (ALL: ' + why_all + ')' if why_all else ''}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
