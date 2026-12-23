"""Lean runtime switches. Environment variables win over settings.json keys."""

from __future__ import annotations

import os
from typing import Any

from config import config


def _setting(name: str, default: Any) -> Any:
    env = os.getenv(name.upper())
    if env is not None and env.strip() != "":
        return env.strip()
    value = getattr(config, name.lower(), None)
    return default if value is None else value


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"0", "false", "no", "off", ""}


def lean_runtime_enabled() -> bool:
    """The lean loop is the only runtime since 10.0 (the legacy pipeline was removed)."""
    return True


def max_iterations() -> int:
    try:
        return max(1, min(int(_setting("lean_max_iterations", 60)), 500))
    except (TypeError, ValueError):
        return 60


def auto_continue_stretches() -> int:
    """How many step limits in all a turn that keeps making progress may use before it stops for "Continue"
    (LeanTurn.auto_continue). 1 turns automatic continuation off."""
    try:
        return max(1, min(int(_setting("lean_auto_continue_stretches", 5)), 20))
    except (TypeError, ValueError):
        return 5


def context_tokens(endpoint: Any = None) -> int:
    """Honor exact model metadata/local configuration before a fallback budget.

    A global trim budget may lower a known window, never enlarge it. Unknown
    cloud windows retain the existing fallback, not an invented model limit.
    """
    try:
        configured = int(_setting("lean_context_tokens", 0) or 0)
    except (TypeError, ValueError):
        configured = 0
    if endpoint is not None:
        from agent.lean.provider import capability_profile
        meta = capability_profile(endpoint.provider, endpoint.model)
        known = int(meta.get("context_limit") or 0)
        if not known and endpoint.local:
            known = int(getattr(config.local, "context_length", 0) or 0)
        if endpoint.local:
            # What the server really serves wins over what EchoSpeak was told: a longer prompt is cut
            # silently, not refused (agent/lean/window.py). It can only lower the limit.
            from agent.lean import window
            served = window.served(endpoint)
            if served > 0:
                known = min(known, served) if known > 0 else served
        if known > 0:
            return max(512, min(known, configured) if configured > 0 else known)
    if configured > 0:
        return configured
    local = int(getattr(getattr(config, "local", None), "context_length", 0) or 0)
    return max(local, 64000)


def task_list_on() -> bool:
    """The task_list tool and the checklist section of the task note (design spec §3.1). Off leaves the rest
    of the task note (card H2) working."""
    return _as_bool(_setting("lean_task_list", True))


def task_order_on() -> bool:
    """The checklist's order rules (task_list.order: read before edit on the same file, report last, a check after
    the last change). Off keeps the model's order exactly."""
    return _as_bool(_setting("lean_task_order", True))


def read_outline_first() -> bool:
    """A long file read without a range answers with the file's map and opening lines (coding.file_read, #248)."""
    # On by default since the #248 measurement (RR1 + RR2, Bonsai and Qwen 3.5, 3 runs per arm): set 0 to restore pages.
    return _as_bool(_setting("lean_read_outline_first", True))


def context_fill(window: int = 0) -> float:
    """The share of the window a turn may fill before older work is trimmed and compacted (LeanTurn._fit_context),
    after the reply's reserve. Clamped to 0.6–0.92; window.py catches a prompt the server cut anyway.

    0.9 for windows up to 32K: there the system prompt and tools take most of the window (~9K of 16K), and at 0.8
    a turn had ~2K tokens for its work, compacted every few calls and failed the five-module cases 0/6; at 0.9 the
    same cases passed (conversation audit A/B, 20 November 2026). Larger windows keep 0.8.
    """
    default = 0.9 if 0 < int(window or 0) <= 32768 else 0.8
    try:
        return min(0.92, max(0.6, float(_setting("lean_context_fill", default))))
    except (TypeError, ValueError):
        return default


TIGHT_ROOM = 8192       # tokens: two large results


def fit_target(window: int, budget: int, fixed: int) -> int:
    """How far a fit goes once it starts: not to the line that started it, where the next result starts it again.

    `fixed` is what can't be trimmed (instructions, tools, this request). What is left of the budget is the turn's
    working room, and a fit keeps a share of it: with ~9.4K fixed, a 32K window comes down to about half full. Larger
    windows keep more, so a fit there rewrites less of what a server has cached. Where the room is under TIGHT_ROOM
    (a 16K window: most of it is fixed) there is nothing to gain below the budget: the model would only read again
    what a deeper cut took away, so a fit takes what it needs. This follows the window and the measured overhead,
    never a model's name.
    """
    room = max(0, budget - fixed)
    if room < TIGHT_ROOM:
        return budget
    return fixed + int(room * (0.4 if 0 < int(window or 0) <= 32768 else 0.6))


def max_output_tokens(endpoint: Any = None) -> int:
    try:
        budget = max(256, int(_setting("lean_max_output_tokens", 8192)))
    except (TypeError, ValueError):
        budget = 8192
    return min(budget, max(256, context_tokens(endpoint) // 2)) if endpoint is not None else budget


def approval_mode() -> str:
    """smart (default): approve destructive/external only; always; never.

    autonomous: like smart, but for walking away. Classes marked autonomous in
    approvals.scope_for (desktop control, non-dangerous terminal asks) are approved
    automatically; every other ask is held for the owner without waiting, so the run
    keeps going and reports what still needs them. Disabled permissions, Blocked apps,
    privacy modes, project scope, the Rule of Two and Stop are unchanged.
    """
    mode = str(_setting("lean_approval_mode", "smart") or "smart").strip().lower()
    return mode if mode in {"smart", "always", "never", "autonomous"} else "smart"


def approval_timeout_seconds() -> float:
    try:
        return max(15.0, float(_setting("lean_approval_timeout_seconds", 600)))
    except (TypeError, ValueError):
        return 600.0


def request_timeout_seconds() -> float:
    try:
        return max(30.0, float(_setting("lean_request_timeout_seconds", 600)))
    except (TypeError, ValueError):
        return 600.0


def group_fan_out() -> bool:
    """@all or several @mentions: answer at the same time, independently."""
    return _as_bool(_setting("lean_group_fan_out", True))


def group_merge() -> bool:
    """After a fan-out, the room's lead writes a short merged reply."""
    return _as_bool(_setting("lean_group_merge", True))


def research_swarm() -> bool:
    """Offer spawn_workers (agent/lean/swarm.py). Off until the bench shows a gain for your models."""
    return _as_bool(_setting("lean_research_swarm", False))


def _int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(_setting(name, default))))
    except (TypeError, ValueError):
        return default


def swarm_token_budget() -> int:
    """New tokens all of one request's workers may use together (their prompts plus replies)."""
    return _int("lean_swarm_token_budget", 120_000, 10_000, 2_000_000)


def swarm_worker_steps() -> int:
    return _int("lean_swarm_worker_steps", 12, 3, 40)


def swarm_one_at_a_time() -> bool:
    """Settings › Agent: run research workers one after another, for PCs short on memory or GPU."""
    return _as_bool(_setting("lean_swarm_one_at_a_time", False))


def swarm_parallel(local: bool) -> int:
    """Workers at once: all of them (up to 6) unless the owner chose one at a time.

    A local server that takes one request at a time (LM Studio with one parallel slot,
    or an older build) simply queues them; it is never slower than one at a time.
    """
    if swarm_one_at_a_time():
        return 1
    return _int("lean_swarm_local_parallel", 6, 1, 6) if local else _int("lean_swarm_cloud_parallel", 6, 1, 6)


def cloud_task_tokens() -> int:
    """The most tokens one request may use on paid cloud models, helpers and re-sent context included. 0 (the
    default) is no limit. Not a work budget: local models never count (agent/lean/cloud_spend.py)."""
    return _int("lean_cloud_task_tokens", 0, 0, 1_000_000_000)


def busywork_record() -> bool:
    """Write down what a check for busywork would have said, for the owner to judge (agent/lean/drift.py). It changes
    nothing in a turn and ends by itself."""
    return _as_bool(_setting("lean_busywork_record", True))


def group_max_rounds() -> int:
    """Backstop: rounds of work per message in a group chat or handed-off job."""
    try:
        return max(1, min(int(_setting("lean_group_max_rounds", 8)), 30))
    except (TypeError, ValueError):
        return 8


def group_token_budget() -> int:
    """Optional cap on new model tokens one group-chat message may use. 0 (the default) means
    none: a team works until the job is done, stuck (no progress, repeating) or at the round
    ceiling. Set lean_group_token_budget to cap spend on paid cloud models."""
    try:
        return max(0, int(_setting("lean_group_token_budget", 0)))
    except (TypeError, ValueError):
        return 0


def learning_mode() -> str:
    """on: record experience and use lessons; off: neither.

    control (evaluation only): record nothing, and put same-size unrelated notes
    where lessons would go, so a measured gain can't come from a longer prompt.
    """
    if not _as_bool(_setting("learning_enabled", True)):
        return "off"
    mode = str(_setting("learning_mode", "on") or "on").strip().lower()
    return mode if mode in {"on", "off", "control"} else "on"


def learning_enabled() -> bool:
    return learning_mode() == "on"


def reflection_daily_cap() -> int:
    """Background reflections per day across all agents; each is one model call."""
    try:
        return max(0, min(int(_setting("learning_reflection_daily_cap", 30)), 500))
    except (TypeError, ValueError):
        return 30


def playbook_size() -> int:
    """Lessons an agent reads before a task."""
    try:
        return max(0, min(int(_setting("learning_playbook_size", 3)), 8))
    except (TypeError, ValueError):
        return 3
