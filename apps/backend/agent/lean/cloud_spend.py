"""What one request spends on paid cloud models, and the owner's optional limit on it.

Separate from the work budget (agent/coordination.py) and from the stuck check (agent/lean/stuck.py): a long local task
costs nothing, while a paid model is billed for the whole conversation on every step. So this counts what is *sent*,
re-sent context included, plus what comes back, for the agent and every helper it starts in the request.

With a limit set (`lean_cloud_task_tokens`; 0, the default, is off) a request stops before the call that would pass it.
It also stops early when WASTE_SHARE of the limit went out over WASTE_STEPS or more calls that brought no progress:
re-sending a large conversation to learn nothing is the expensive way to be stuck. Local models are never counted.
"""
from __future__ import annotations

import threading
from typing import Any

WASTE_SHARE, WASTE_STEPS = 0.25, 4
WARN_SHARE = 0.8


def paid(endpoint: Any) -> bool:
    from agent.cloud_providers import CLOUD_PROVIDERS

    return endpoint is not None and not getattr(endpoint, "local", False) \
        and str(getattr(endpoint, "provider", "")) in CLOUD_PROVIDERS


class CloudMeter:
    """One per request, shared by its helpers (which may run in parallel)."""

    def __init__(self, limit: int = 0) -> None:
        self._lock = threading.Lock()
        self.limit = max(0, int(limit or 0))
        self.sent = self.received = self.calls = 0
        self._idle_tokens = self._idle_calls = 0
        self._warned = False

    @property
    def total(self) -> int:
        return self.sent + self.received

    def add(self, prompt: int, completion: int) -> bool:
        """Count one call. True once, when WARN_SHARE of the limit is passed."""
        with self._lock:
            spent = max(0, int(prompt)) + max(0, int(completion))
            self.sent += max(0, int(prompt))
            self.received += max(0, int(completion))
            self.calls += 1
            self._idle_tokens += spent
            self._idle_calls += 1
            if self.limit and not self._warned and self.total >= WARN_SHARE * self.limit:
                self._warned = True
                return True
            return False

    def progressed(self) -> None:
        with self._lock:
            self._idle_tokens = self._idle_calls = 0

    def stop_before(self, prompt: int) -> str:
        """Why the next call (about `prompt` tokens) must not be made, for the owner; '' to go ahead."""
        with self._lock:
            if not self.limit:
                return ""
            if self.total + max(0, int(prompt)) > self.limit:
                return (f"I stopped before going over your paid-model limit: this task has used {self.total:,} of "
                        f"{self.limit:,} tokens, and the next step would send about {int(prompt):,} more.")
            if self._idle_calls >= WASTE_STEPS and self._idle_tokens >= WASTE_SHARE * self.limit:
                return (f"I stopped to save your paid-model tokens: the last {self._idle_calls} calls sent the conversation "
                        f"again ({self._idle_tokens:,} tokens) and brought no progress.")
            return ""

    def line(self) -> str:
        """The visible count, for the end of the reply."""
        if not self.calls:
            return ""
        limit = f" of your {self.limit:,} limit" if self.limit else ""
        return (f"Paid model: {self.total:,} tokens{limit} ({self.sent:,} sent, context re-sent on each step included; "
                f"{self.received:,} received) in {self.calls} call{'s' if self.calls != 1 else ''}.")
