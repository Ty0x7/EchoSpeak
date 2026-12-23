"""What one request spends on paid cloud models, and the owner's optional limit on it.

Separate from the work budget (agent/coordination.py) and from the stuck check (agent/lean/stuck.py): a long local task
costs nothing, while a paid model is billed for the whole conversation on every step. So this counts what is *sent*,
re-sent context included, plus what comes back, for the agent and every helper it starts in the request.

Waste is caught with or without a limit: re-sending a large conversation to learn nothing is the expensive way to be
stuck, and the stuck check alone allows 30 such steps. An agent whose calls bring no progress is told halfway to one of
WASTE's marks and stopped there: 400,000 tokens over 15 calls, or a million over 8 when the context is huge. (In a
private replay of recorded turns two healthy ones went 11 and 12 steps without progress, then recovered.) "Progress" is the stuck check's own evidence
(stuck.py), so work that moves is never stopped here, however large its context, and waiting on a running process counts
neither way. Each agent of the request is judged on
its own calls: a helper that works doesn't hide one that circles, and one that circles doesn't stop the others' work.

With a limit set (`lean_cloud_task_tokens`; 0, the default, is off) a request also stops before the call that would pass
it, and waste is caught sooner: at WASTE_SHARE of the limit over WASTE_STEPS calls. Local models are never counted.
"""
from __future__ import annotations

import threading
from typing import Any

WASTE_SHARE, WASTE_STEPS = 0.25, 4             # of the limit, when one is set
WASTE = ((400_000, 15), (1_000_000, 8))        # (tokens, calls) without progress: always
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
        self._idle: dict[str, list[int]] = {}       # agent -> [tokens, calls] since its last progress
        self._open: dict[str, list[int]] = {}       # agent -> [tokens, calls] of the step not judged yet
        self._told: set[str] = set()
        self._warned = False
        self.estimated = False                      # some of it is a guess: a call ended without the provider's count

    @property
    def total(self) -> int:
        return self.sent + self.received

    def add(self, prompt: int, completion: int, agent: str = "", *, estimated: bool = False) -> bool:
        """Count one call of `agent`. True once, when WARN_SHARE of the limit is passed."""
        with self._lock:
            spent = max(0, int(prompt)) + max(0, int(completion))
            self.sent += max(0, int(prompt))
            self.received += max(0, int(completion))
            self.calls += 1
            self.estimated = self.estimated or estimated
            step = self._open.setdefault(agent, [0, 0])
            step[0] += spent
            step[1] += 1
            if self.limit and not self._warned and self.total >= WARN_SHARE * self.limit:
                self._warned = True
                return True
            return False

    def judged(self, agent: str = "", *, progress: bool = False, waiting: bool = False) -> None:
        """A step of `agent` ended. Without this a call is only counted, never taken for waste."""
        with self._lock:
            tokens, calls = self._open.pop(agent, (0, 0))
            if progress:
                self._idle.pop(agent, None)
                self._told.discard(agent)
            elif not waiting:
                idle = self._idle.setdefault(agent, [0, 0])
                idle[0] += tokens
                idle[1] += calls

    def _wasted(self, agent: str, share: float = 1.0) -> bool:
        tokens, calls = self._idle.get(agent, (0, 0))
        marks = (*WASTE, (WASTE_SHARE * self.limit, WASTE_STEPS)) if self.limit else WASTE
        return any(tokens >= share * most and calls >= max(1, int(share * steps)) for most, steps in marks)

    def warn(self, agent: str = "") -> str:
        """One line for an agent that has spent half of what stops it; '' otherwise. Once per stretch."""
        with self._lock:
            tokens, calls = self._idle.get(agent, (0, 0))
            if agent in self._told or not self._wasted(agent, 0.5):
                return ""
            self._told.add(agent)
            return (f"Paid model: the last {calls} calls sent {tokens:,} tokens and brought nothing new. Don't repeat or "
                    "vary them. Take a different kind of step, or answer with what you have and say what is missing.")

    def stop_before(self, prompt: int, agent: str = "") -> str:
        """Why `agent`'s next call (about `prompt` tokens) must not be made, for the owner; '' to go ahead."""
        with self._lock:
            if self._wasted(agent):
                tokens, calls = self._idle[agent]
                return (f"I stopped to save your paid-model tokens: the last {calls} calls sent the conversation again "
                        f"({tokens:,} tokens) and brought no progress.")
            if not self.limit:
                return ""
            if self.total + max(0, int(prompt)) > self.limit:
                return (f"I stopped before going over your paid-model limit: this task has used {self.total:,} of "
                        f"{self.limit:,} tokens, and the next step would send about {int(prompt):,} more.")
            return ""

    def line(self) -> str:
        """The visible count, for the end of the reply."""
        if not self.calls:
            return ""
        limit = f" of your {self.limit:,} limit" if self.limit else ""
        return (f"Paid model: {self.total:,} tokens{limit} ({self.sent:,} sent, context re-sent on each step included; "
                f"{self.received:,} received) in {self.calls} call{'s' if self.calls != 1 else ''}"
                f"{', partly estimated' if self.estimated else ''}.")
