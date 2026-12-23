"""Pytest plugin that records, per test FILE, what the test touched (item A of the 16 Dec "faster testing" design).

Load with:  PYTHONPATH=tools/testsel pytest -p trace_plugin ...
It changes no test result. It writes .test-state/testmap/<tree-sha>.json (merged per suite when the backend and
terminal suites run on the same tree). tools/testsel/affected.py reads the map.

Per test file it records:
  executed    repository .py files whose code ran (sys.monitoring PY_START, Python 3.12+)
  opened      repository files opened (audit hook "open")
  dirs        repository directories listed (audit hooks os.listdir / os.scandir / glob.glob)
  imports     repository .py files the test module imports, directly or through other modules (module-level
              import closure, so an import-time break of a module is a known dependency)
  subprocess  True if the test started a subprocess or forked (what ran there is not traced: always run)
Code that ran outside any test (collection, session/module/class fixtures) goes to "global": a change there
means ALL.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

SCHEMA = 1
_SKIP_PARTS = {".git", ".test-state", "__pycache__", ".venv", "node_modules", "site-packages"}
_SUBPROC_EVENTS = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty"}


def env_hash() -> str:
    """Hash of the Python version and the installed distributions (the venv)."""
    from importlib import metadata
    names = sorted({f"{(d.metadata['Name'] or '').lower()}=={d.version}" for d in metadata.distributions()})
    return hashlib.sha256((sys.version + "\n" + "\n".join(names)).encode()).hexdigest()[:16]


def git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


class _State:
    def __init__(self):
        self.root = ""          # repo root with trailing slash
        self.active = False
        self.cur = None         # set receiving executed files
        self.cur_open = None
        self.cur_dirs = None
        self.cur_flag = None    # dict receiving the subprocess flag
        self.rel_cache: dict[str, str | None] = {}
        self.tool = None
        self.glob_exec: set[str] = set()


S = _State()


def _rel(path) -> str | None:
    """Repo-relative path of a file under the repo root, else None."""
    if path in S.rel_cache:
        return S.rel_cache[path]
    r = None
    try:
        p = os.path.realpath(os.fsdecode(path))
        if p.startswith(S.root):
            rel = p[len(S.root):]
            if not (set(rel.split("/")) & _SKIP_PARTS):
                r = rel
    except (TypeError, ValueError, OSError):
        r = None
    S.rel_cache[path] = r
    return r


def _audit(event, args):
    if not S.active:
        return
    try:
        if event == "open":
            p = args[0]
            if isinstance(p, int):
                return
            r = _rel(p)
            if r and not r.endswith(".pyc") and S.cur_open is not None:
                S.cur_open.add(r)
        elif event in ("os.listdir", "os.scandir"):
            p = args[0] if args and args[0] is not None else "."
            if not isinstance(p, int):
                r = _rel(p)
                if r is not None and S.cur_dirs is not None:
                    S.cur_dirs.add(r)
        elif event == "glob.glob":
            r = _rel(args[0]) if args and isinstance(args[0], (str, bytes, os.PathLike)) else None
            if r is not None and S.cur_dirs is not None:
                S.cur_dirs.add(r)
        elif event in _SUBPROC_EVENTS and S.cur_flag is not None:
            S.cur_flag["subprocess"] = True
    except Exception:
        pass


def _start_monitoring():
    mon = sys.monitoring
    for tool in (mon.COVERAGE_ID, mon.PROFILER_ID, mon.OPTIMIZER_ID):
        try:
            mon.use_tool_id(tool, "echospeak-testmap")
            S.tool = tool
            break
        except ValueError:
            continue
    else:
        raise RuntimeError("no free sys.monitoring tool id")

    def on_start(code, offset):
        r = _rel(code.co_filename) if code.co_filename.endswith(".py") else None
        if r and S.cur is not None:
            S.cur.add(r)
        return mon.DISABLE

    mon.register_callback(S.tool, mon.events.PY_START, on_start)
    mon.set_events(S.tool, mon.events.PY_START)


def _mod_file(mod) -> str | None:
    f = getattr(mod, "__file__", None)
    return _rel(f) if isinstance(f, str) and f.endswith(".py") else None


def _import_edges() -> dict[str, set[str]]:
    """file -> repo files it imports (read from the names bound in each loaded repo module, plus parent packages)."""
    edges: dict[str, set[str]] = {}
    for name, mod in list(sys.modules.items()):
        if not isinstance(mod, types.ModuleType):
            continue
        me = _mod_file(mod)
        if not me:
            continue
        deps = edges.setdefault(me, set())
        parts = name.split(".")
        for i in range(1, len(parts)):
            pf = sys.modules.get(".".join(parts[:i]))
            if pf is not None and _mod_file(pf):
                deps.add(_mod_file(pf))
        try:
            values = list(vars(mod).values())
        except Exception:
            continue
        pkg_src = None
        if mod.__file__.endswith("__init__.py"):
            try:
                pkg_src = Path(mod.__file__).read_text(errors="replace")
            except OSError:
                pkg_src = ""
        for v in values:
            target = None
            if isinstance(v, types.ModuleType):
                target = v
                sub = v.__name__
                if pkg_src is not None and sub.startswith(name + "."):
                    # Importing a.b binds b on package a; that is not a dependency of a unless a's own source names it.
                    if not re.search(rf"\b{re.escape(sub.rsplit('.', 1)[-1])}\b", pkg_src):
                        continue
            else:
                modname = None
                if isinstance(v, (type, types.FunctionType, types.BuiltinFunctionType, types.MethodType)):
                    modname = getattr(v, "__module__", None)
                else:
                    modname = getattr(type(v), "__module__", None)
                if isinstance(modname, str):
                    target = sys.modules.get(modname)
            if target is not None:
                tf = _mod_file(target)
                if tf and tf != me:
                    deps.add(tf)
    return edges


def _closure(start: str, edges: dict[str, set[str]]) -> set[str]:
    seen, todo = {start}, [start]
    while todo:
        for d in edges.get(todo.pop(), ()):
            if d not in seen:
                seen.add(d)
                todo.append(d)
    return seen


class TracePlugin:
    def __init__(self, config):
        self.rootdir = Path(str(config.invocation_params.dir)).resolve()  # the suite dir the run started from
        self.repo = Path(git(self.rootdir, "rev-parse", "--show-toplevel")).resolve()
        self.suite = str(self.rootdir.relative_to(self.repo)) or "."
        self.glob = {"executed": set(), "opened": set(), "dirs": set(), "flag": {}}
        self.per: dict[str, dict] = {}
        self.cur_file = None
        self.module_files: dict[str, str] = {}

    def _bucket(self, key):
        return self.per.setdefault(key, {"executed": set(), "opened": set(), "dirs": set(), "flag": {}})

    def _point(self, b):
        S.cur, S.cur_open, S.cur_dirs, S.cur_flag = b["executed"], b["opened"], b["dirs"], b["flag"]

    def start(self):
        S.root = str(self.repo) + "/"
        S.rel_cache.clear()
        self._point(self.glob)
        S.active = True
        sys.addaudithook(_audit)
        _start_monitoring()

    def pytest_collection_modifyitems(self, items):
        for it in items:
            mod = getattr(it, "module", None)
            f = _mod_file(mod) if mod is not None else None
            if f:
                self.module_files[self._key(it)] = f
        self._point(self.glob)

    def _key(self, item) -> str:
        return str(Path(str(item.path)).resolve().relative_to(self.repo))

    @pytest.hookimpl(hookwrapper=True)
    def pytest_make_collect_report(self, collector):
        # importing a test module (and parametrize code) is that test file's own work; other collectors are global
        if not isinstance(collector, pytest.Module):
            yield
            return
        saved = (S.cur, S.cur_open, S.cur_dirs, S.cur_flag)
        try:
            key = str(Path(str(collector.path)).resolve().relative_to(self.repo))
        except ValueError:
            key = None
        if key:
            self._point(self._bucket(key))
        yield
        S.cur, S.cur_open, S.cur_dirs, S.cur_flag = saved

    def pytest_runtest_protocol(self, item, nextitem):
        key = self._key(item)
        if key != self.cur_file:
            sys.monitoring.restart_events()   # re-enable code objects already seen, for this file
            self.cur_file = key
        self._point(self._bucket(key))
        return None

    def pytest_runtest_logfinish(self, nodeid, location):
        self._point(self.glob)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_fixture_setup(self, fixturedef, request):
        # code a non-function fixture runs belongs to every test that uses it: keep it in "global"
        if fixturedef.scope == "function":
            yield
            return
        saved = (S.cur, S.cur_open, S.cur_dirs, S.cur_flag)
        self._point(self.glob)
        yield
        S.cur, S.cur_open, S.cur_dirs, S.cur_flag = saved

    def pytest_sessionfinish(self, session, exitstatus):
        S.active = False
        try:
            sys.monitoring.set_events(S.tool, 0)
            sys.monitoring.free_tool_id(S.tool)
        except Exception:
            pass
        edges = _import_edges()
        tests = {}
        for key, b in self.per.items():
            imports = _closure(self.module_files[key], edges) if key in self.module_files else set()
            tests[key] = {
                "executed": sorted(b["executed"]),
                "opened": sorted(b["opened"]),
                "dirs": sorted(b["dirs"]),
                "imports": sorted(imports),
                "subprocess": bool(b["flag"].get("subprocess")),
            }
        glob = sorted(self.glob["executed"] | self.glob["opened"])
        tree = git(self.repo, "rev-parse", "HEAD^{tree}")
        dirty = subprocess.run(["git", "-C", str(self.repo), "diff-index", "--quiet", "HEAD", "--"]).returncode != 0
        out = self.repo / ".test-state" / "testmap" / f"{tree}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        data = {"schema": SCHEMA, "tree": tree, "commit": git(self.repo, "rev-parse", "HEAD"), "dirty": dirty,
                "suites": {}, "tests": {}}
        if out.exists():
            try:
                old = json.loads(out.read_text())
                if old.get("schema") == SCHEMA and old.get("commit") == data["commit"]:
                    data = old
                    data["dirty"] = data["dirty"] or dirty
            except ValueError:
                pass
        data["suites"][self.suite] = {"env": env_hash(), "python": sys.version.split()[0], "global": glob,
                                      "exit": int(exitstatus)}
        data["tests"].update(tests)
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=0, sort_keys=True))
        os.replace(tmp, out)


def pytest_configure(config):
    plugin = TracePlugin(config)
    config.pluginmanager.register(plugin, "echospeak-trace")
    plugin.start()
