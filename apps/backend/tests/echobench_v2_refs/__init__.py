"""Reference solutions and near misses for the EchoBench v2 tasks, one module per task module.

evals/echobench_v2/t<tier>_<batch>.py defines tasks; tests/echobench_v2_refs/t<tier>_<batch>.py holds, for each of
its task ids, REFERENCE[id] (what a careful agent leaves behind, returning its reply) and NEAR_MISS[id] (plausible
wrong work, each returning a reply or (reply, stream events)). Modules are found by name, so batches written in
parallel never edit a shared file.
"""
from __future__ import annotations

import importlib
import pkgutil
from typing import Callable

REFERENCE: dict[str, Callable] = {}
NEAR_MISS: dict[str, list[Callable]] = {}

for _info in sorted(pkgutil.iter_modules(__path__), key=lambda info: info.name):
    if not (_info.name[:1] == "t" and _info.name[1:2].isdigit() and "_" in _info.name):
        continue
    _module = importlib.import_module(f"{__name__}.{_info.name}")
    for _key, _fn in _module.REFERENCE.items():
        if _key in REFERENCE:
            raise ValueError(f"two references for {_key}")
        REFERENCE[_key] = _fn
    for _key, _fns in _module.NEAR_MISS.items():
        NEAR_MISS.setdefault(_key, []).extend(_fns)
