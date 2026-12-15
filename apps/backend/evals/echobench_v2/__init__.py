"""EchoBench v2 tasks (design: docs/echobench-v2.md).

Each task module is named t<tier>_<batch>.py (t1_core.py, t3_batch2.py, ...) and defines ``TASKS``, a list of
:class:`Task`. Modules are found by name, so agents writing batches in parallel never edit a shared file. A task id
names its provisional tier and its category, ``T<tier><CODE><nn>`` (T3FIX02: tier 3, fix, number 2), and a module
may only hold tasks of its own tier.

harness_eval.py turns every task into a Case (category as its ``skill``, the tier's turn timeout) and registers the
sets v2-t1 ... v2-t4, v2-all, v2-dev, v2-heldout and v2-quick. Held-out tasks need --heldout-question to run.
Reference solutions and near misses are in tests/echobench_v2_refs/, not here.
"""
from __future__ import annotations

import importlib
import pkgutil
import re
from typing import Iterable

from .spec import CATEGORIES, CATEGORY_CODES, Step, Task, hidden, w  # noqa: F401

TIERS = (1, 2, 3, 4)
# Per-turn limit by tier (seconds). T1 tasks are H-level; T4 tasks may need long work in one turn.
TURN_TIMEOUT = {1: 600.0, 2: 900.0, 3: 1500.0, 4: 2400.0}
# Planning figures for the budget (minutes per attempt, provisional until runs exist: docs/echobench-v2.md#budget).
EXPECTED_MINUTES = {1: 1.0, 2: 3.0, 3: 8.0, 4: 15.0}
_ID = re.compile(r"^T([1-4])(" + "|".join(CATEGORY_CODES) + r")(\d{2})$")
_MODULE = re.compile(r"^t([1-4])_[a-z0-9_]+$")


def parse_id(task_id: str) -> tuple[int, str]:
    """(tier, category) named by a task id such as T3FIX02."""
    match = _ID.match(task_id)
    if not match:
        raise ValueError(f"{task_id!r} is not a v2 task id (T<tier><{'|'.join(CATEGORY_CODES)}><nn>)")
    return int(match.group(1)), CATEGORY_CODES[match.group(2)]


def validate(tasks: Iterable[Task], module_tier: int) -> list[Task]:
    out = []
    for task in tasks:
        tier, category = parse_id(task.id)
        if tier != task.tier or category != task.category:
            raise ValueError(f"{task.id}: id says T{tier} {category}, task says T{task.tier} {task.category}")
        if task.tier != module_tier:
            raise ValueError(f"{task.id} is tier {task.tier} in a t{module_tier}_ module")
        if not task.steps or task.ideal_calls < 1:
            raise ValueError(f"{task.id}: a task needs at least one step and an ideal call count")
        out.append(task)
    return out


def load_tasks() -> list[Task]:
    """Every registered task, by tier and then id."""
    tasks: list[Task] = []
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda info: info.name):
        match = _MODULE.match(info.name)
        if not match:
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        tasks.extend(validate(module.TASKS, int(match.group(1))))
    ids = [task.id for task in tasks]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate v2 task ids: " + ", ".join(sorted({i for i in ids if ids.count(i) > 1})))
    return sorted(tasks, key=lambda task: (task.tier, task.id))


def tasks_by_id() -> dict[str, Task]:
    return {task.id: task for task in load_tasks()}
