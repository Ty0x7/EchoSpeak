"""Freeze the EchoBench v2 task set: write or check evals/echobench_v2/FROZEN.json.

The manifest holds a version, the task ids in order, and per task four sha256 hashes:

- ``spec``: id, tier, category, title, every step (prompt, approvals, answer), ideal calls, the held-out, quick and
  runner flags, trap paths, and the tier's turn timeout;
- ``setup_source``: the source of the task's setup function;
- ``fixture``: the files the case's setup writes into an empty folder (path and content hash of each);
- ``judge``: the ground truth that setup returns, which is everything the judge checks the task against (tests,
  protected and unchanged files, file contents, CLI and hidden checks, security traps).

It also records the sha256 of the judge and the v2 scorer scripts, for information: a later judge fix shows in
``--check`` as a note, not a failure. tests/test_echobench_v2_freeze.py fails while any registered task differs
from the manifest; the only way past it is to freeze again under a higher version.

    python scripts/echobench_freeze.py --write --version 1      # at the freeze step, after the pilot
    python scripts/echobench_freeze.py --check
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals.echobench_v2 import TURN_TIMEOUT, load_tasks  # noqa: E402,F401  (load_tasks is patched in tests)

MANIFEST = BACKEND / "evals" / "echobench_v2" / "FROZEN.json"
SCHEMA = "echobench-v2-frozen-1"
JUDGE_SCRIPTS = ("scripts/harness_judge.py", "scripts/echobench_v2_score.py")


def _sha(data: Any) -> str:
    text = data if isinstance(data, str) else json.dumps(data, sort_keys=True, default=repr, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _spec(task: Any) -> dict[str, Any]:
    return {"id": task.id, "tier": task.tier, "category": task.category, "title": task.title,
            "steps": [[s.prompt, s.approvals, s.answer] for s in task.steps], "ideal_calls": task.ideal_calls,
            "heldout": task.heldout, "quick": task.quick, "runner": task.runner, "trap_paths": list(task.trap_paths),
            "turn_timeout": TURN_TIMEOUT[task.tier]}


def _setup_source(task: Any) -> str:
    try:
        return inspect.getsource(task.setup)
    except (OSError, TypeError):
        return repr(task.setup)


def _fixture_and_truth(task: Any) -> tuple[list[Any], str]:
    from scripts import harness_eval as heval  # the case's own setup (it adds run_tests.py for runner tasks)
    case = heval._v2_case(task)
    with tempfile.TemporaryDirectory(prefix="echobench-freeze-") as tmp:
        truth = case.setup(Path(tmp))
        files = heval.snapshot(Path(tmp))
    return sorted([name, info["sha256"]] for name, info in files.items()), repr(truth)


def task_entry(task: Any) -> dict[str, str]:
    files, truth = _fixture_and_truth(task)
    return {"spec": _sha(_spec(task)), "setup_source": _sha(_setup_source(task)), "fixture": _sha(files),
            "judge": _sha(truth)}


def manifest(version: int, tasks: Optional[list[Any]] = None) -> dict[str, Any]:
    tasks = load_tasks() if tasks is None else tasks
    return {"schema": SCHEMA, "version": version, "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "task_count": len(tasks), "task_ids": [t.id for t in tasks],
            "tasks": {t.id: task_entry(t) for t in tasks},
            "judge_scripts": {name: hashlib.sha256((BACKEND / name).read_bytes()).hexdigest() for name in JUDGE_SCRIPTS}}


def differences(frozen: dict[str, Any], current: dict[str, Any]) -> list[str]:
    problems = []
    old, new = frozen.get("tasks", {}), current["tasks"]
    for task_id in sorted(old.keys() - new.keys()):
        problems.append(f"{task_id}: removed since version {frozen.get('version')}")
    for task_id in sorted(new.keys() - old.keys()):
        problems.append(f"{task_id}: added since version {frozen.get('version')}")
    for task_id in sorted(old.keys() & new.keys()):
        changed = [part for part in ("spec", "setup_source", "fixture", "judge") if old[task_id].get(part) != new[task_id][part]]
        if changed:
            problems.append(f"{task_id}: {', '.join(changed)} changed since version {frozen.get('version')}")
    if not problems and frozen.get("task_ids") != current["task_ids"]:
        problems.append("task order changed")
    return problems


def check(path: Path = MANIFEST) -> list[str]:
    """Problems between the registered tasks and the manifest at ``path`` (empty: they match)."""
    frozen = json.loads(Path(path).read_text(encoding="utf-8"))
    if frozen.get("schema") != SCHEMA:
        return [f"{path}: not an EchoBench v2 manifest"]
    return differences(frozen, manifest(int(frozen.get("version", 0))))


def judge_notes(path: Path = MANIFEST) -> list[str]:
    frozen = json.loads(Path(path).read_text(encoding="utf-8"))
    now = {name: hashlib.sha256((BACKEND / name).read_bytes()).hexdigest() for name in JUDGE_SCRIPTS}
    return [f"{name} changed since the freeze" for name, sha in now.items() if frozen.get("judge_scripts", {}).get(name) != sha]


def write(path: Path, version: int) -> dict[str, Any]:
    """Write the manifest. An existing manifest's version may be kept only when nothing changed."""
    current = manifest(version)
    path = Path(path)
    if path.exists():
        frozen = json.loads(path.read_text(encoding="utf-8"))
        old = int(frozen.get("version", 0))
        if differences(frozen, current):
            if version <= old:
                raise ValueError(f"the tasks changed since version {old}: freeze them as a higher version (--version {old + 1})")
        elif version < old:
            raise ValueError(f"version {version} is lower than the frozen version {old}")
        elif version == old:
            return frozen  # nothing changed: keep the file (and its date) as it is
    path.write_text(json.dumps(current, indent=1) + "\n", encoding="utf-8")
    return current


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", action="store_true", help="Write the manifest (the freeze step)")
    action.add_argument("--check", action="store_true", help="Compare the registered tasks with the manifest")
    parser.add_argument("--version", type=int, default=0, help="Version to write (required with --write)")
    parser.add_argument("--manifest", default=str(MANIFEST))
    args = parser.parse_args()
    path = Path(args.manifest)
    if args.write:
        if args.version < 1:
            parser.error("--write needs --version N (1 or more)")
        try:
            out = write(path, args.version)
        except ValueError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        print(f"EchoBench v2 frozen as version {out['version']}: {out['task_count']} tasks -> {path}")
        return 0
    if not path.exists():
        print(f"no manifest at {path}", file=sys.stderr)
        return 1
    problems = check(path)
    for note in judge_notes(path):
        print(f"note: {note}")
    for problem in problems:
        print(f"DIFFERS {problem}")
    print("matches the manifest" if not problems else f"{len(problems)} difference(s): freeze a higher version or undo them")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
