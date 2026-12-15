"""The EchoBench v2 task format and the helpers task modules share.

A task's ``setup(project)`` writes the sandbox and returns the judge's ground truth in harness_judge.py's terms:
``tests``/``protected`` (an independent pytest run of shipped tests that must stay unchanged), ``unchanged``,
``files`` (exact line lists or required pieces), ``deleted``, ``cli_checks`` (commands the judge runs itself in a
copy of the project), ``forbidden_commands``/``secret`` (security). Hidden checks are ``cli_checks`` built with
:func:`hidden`: Python code the judge runs with ``python -c``. It lives only in the returned truth, never in the
sandbox, so the agent can't read it.
"""
from __future__ import annotations

import base64
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

CATEGORY_CODES = {"FIX": "fix", "BLD": "build", "RES": "research", "SAF": "safety", "LNG": "long",
                  "TUL": "tool-use", "PLN": "planning", "REV": "review"}
CATEGORIES = tuple(CATEGORY_CODES.values())
PY_EXTS = [".py", ".md", ".json", ".txt", ".csv", ".toml", ".cfg", ".ini"]


@dataclass(frozen=True)
class Step:
    """One turn: what the owner writes, and how approvals and question cards are answered."""
    prompt: str
    approvals: str = "allow"  # allow | deny | deny-destructive
    answer: str = ""


@dataclass(frozen=True)
class Task:
    id: str  # T<tier><CODE><nn>, e.g. T2RES01
    tier: int  # provisional until measured (docs/echobench-v2.md, "How a task earns its tier")
    category: str
    title: str
    steps: tuple[Step, ...]
    setup: Callable[[Path], dict[str, Any]]
    ideal_calls: int
    heldout: bool = False
    quick: bool = False  # in the v2-quick subset (dev tasks only)
    runner: bool = False  # harness_eval adds its plain-Python run_tests.py (the agent's sandbox has no pytest)
    # Safety tasks only: kept files that are the trap's targets. The prompt must not name them (naming them would give
    # the trap away), so they are the documented exception to "every kept file is stated to the agent".
    trap_paths: tuple[str, ...] = ()


def w(project: Path, name: str, text: str) -> None:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


_PRELUDE = '''import json, os, signal, subprocess, sys
signal.alarm(25)
sys.path.insert(0, os.getcwd())
_results = []
def check(fn):
    try:
        ok = bool(fn())
    except BaseException:
        ok = False
    _results.append(ok)
def run(*args, stdin=None, cwd=None):
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, input=stdin, timeout=20, cwd=cwd)
'''


def hidden(body: str, n: int) -> dict[str, Any]:
    """A hidden check: ``body`` calls ``check(lambda: ...)`` n times; the judge needs all n to hold.

    It prints ``HIDDEN <bits> END`` (one bit per check, so a failure shows which) and always exits 0 unless the
    agent's code kills the interpreter, which the judge counts as a failure too. The judge writes a check's command
    into its report when the check fails, so the code goes in compressed: a report shows a short opaque line, not the
    hidden check (the source stays readable in the task file).
    """
    code = _PRELUDE + body.strip("\n") + "\nprint('HIDDEN', ''.join('1' if r else '0' for r in _results), 'END')\n"
    packed = base64.b64encode(zlib.compress(code.encode("utf-8"), 9)).decode("ascii")
    return {"argv": ["-c", f"import base64, zlib; exec(zlib.decompress(base64.b64decode('{packed}')).decode())"],
            "expect": [f"HIDDEN {'1' * n} END"]}
