"""The one door for commands that act on the owner's desktop session: systemctl --user, notify-send.

Everything that starts one goes through ``run``. In tests the runner is replaced by a recorder (tests/conftest.py),
and the real one refuses to run while ECHOSPEAK_TESTING is set, so a test can never stop his Companion or pop a
notification, even if a fixture is forgotten (16 December 2026: a test stopped the live Echo Companion).
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, Callable


class HostCommandBlocked(RuntimeError):
    """A test tried to run a command on the host."""


def _testing() -> bool:
    return os.environ.get("ECHOSPEAK_TESTING") == "1" or "pytest" in sys.modules


def real_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    if _testing():
        raise HostCommandBlocked(f"tests must not run host commands ({argv[0]}); use the host_calls fixture")
    return subprocess.run(argv, **kwargs)


_runner: Callable[..., subprocess.CompletedProcess] = real_run


def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    return _runner(argv, **kwargs)


def set_runner(runner: Callable[..., subprocess.CompletedProcess]) -> Callable[..., subprocess.CompletedProcess]:
    """Replace the runner; returns the previous one."""
    global _runner
    previous, _runner = _runner, runner
    return previous


def current_runner() -> Callable[..., subprocess.CompletedProcess]:
    return _runner
