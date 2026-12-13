"""A per-turn thinking decision for local models, by fixed rules (off unless ``LEAN_THINKING_AUTO=1``).

Session 1b measured Qwen4 on eight development tasks, three runs per level: "low" scored the same as "high" (9.61
against 9.62) in about a quarter less time. It also found that a change of level is not free: Qwen4's template writes
the level into the prompt's first line (Bonsai's does for "xhigh"), so the first call at a new level re-reads the
whole conversation. So the decision is made once per turn, before its first call, and goes one way only:

1. A conversation starts at "low" (the lowest level the model takes: Bonsai's profile maps every level to "medium").
2. It goes up to the level the owner set when the previous turn of the conversation did not succeed, the turn is a
   research run, or the owner asks in words ("think harder", "take your time", ...).
3. It never comes back down in that conversation: at most one change of level, so at most one full re-read.

Pre-registered before the session's Phase 5 results were read (evidence folder
``session-2026-12-13-s12/phase6b/1-thinking-rule-DESIGN.md``).
"""
from __future__ import annotations

import re
from typing import Any, Optional

LOW = "low"
# Turn ends that are not a success, though the run itself did not crash (agent/lean/loop.py stop reasons).
NOT_SUCCEEDED = frozenset({"unverified_claim", "promise_unfulfilled", "output_limit", "no_answer", "model_repetition",
                           "max_steps", "budget", "refusals"})
_ASKED = re.compile(r"(?i)\b(think (?:harder|hard|carefully|deeply|it through|this through|step by step)|take your time"
                    r"|deep[- ]dive|reason (?:carefully|it through))\b")
_LOWEST = {"minimal", "low"}
KEY = "thinking_auto"


def enabled() -> bool:
    try:
        from config import config
        return bool(getattr(config, "lean_thinking_auto", False))
    except Exception:
        return False


def decide(requested: str, message: str, *, research: bool = False, state: Optional[dict[str, Any]] = None) -> tuple[str, str]:
    """(effort for this turn, reason). ``state`` is what the conversation kept from its last turn."""
    requested = str(requested or "medium").lower()
    state = state or {}
    if requested in _LOWEST:
        return requested, "the owner's level is already the lowest"
    if state.get("raised"):
        return requested, "raised earlier in this conversation"
    if research:
        return requested, "research run"
    if _ASKED.search(str(message or "")):
        return requested, "asked to think harder"
    if state.get("last_succeeded") is False:
        return requested, "the previous turn did not succeed"
    return LOW, "start low"


def succeeded(result: dict[str, Any], stop_reasons: list[str]) -> bool:
    """Did the turn succeed, for rule 2: it ran to an answer that no check marked as failed or cut short."""
    if not result.get("success"):
        return False
    return not any(reason in NOT_SUCCEEDED for reason in stop_reasons)


def load(session_id: str) -> dict[str, Any]:
    try:
        from agent.state import get_state_store
        state = get_state_store().get_thread_state(session_id)
        return dict((state.source_metadata or {}).get(KEY) or {})
    except Exception:
        return {}


def save(session_id: str, value: dict[str, Any]) -> None:
    try:
        from agent.state import get_state_store
        store = get_state_store()
        state = store.get_thread_state(session_id)
        metadata = dict(state.source_metadata or {})
        metadata[KEY] = value
        store.update_thread_state(session_id, source_metadata=metadata)
    except Exception:
        pass
