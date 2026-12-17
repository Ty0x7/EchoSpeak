"""#357: the Rule of Two list names must be real tool names, and every registered action must be classified.

EXTERNAL_ACTIONS once held eight names no tool has (calendar_create, github_comment, ...), while the registered
calendar_create_event, github_comment_issue, github_create_pull_request and notion_append_block were missing, so
they ran after outside content with no question when approvals were off.

What this catches: a name in the list that no tool has; and any registered action tool (is_action) that is neither
in EXTERNAL_ACTIONS nor written down below with a reason. A new action tool, in any category, fails until someone
classifies it. What it does not catch: an action registered without is_action, a tool outside the registry, or a
wrong entry in the allow-lists below (they are reviewed by hand)."""
from pathlib import Path

import pytest

from agent.lean import policy

BACKEND = Path(__file__).resolve().parents[1]

# Registered actions that stay on this machine and are sandboxed, checkpointed or undoable.
LOCAL_ONLY = {
    "artifact_write": "writes a file in the project's artifacts folder",
    "checkpoint_undo": "restores files from Echo's own checkpoint",
    "code_preview_start": "starts a local preview server inside the project",
    "code_preview_stop": "stops that local preview server",
    "file_copy": "project file edit, checkpointed",
    "file_delete": "project file delete, checkpointed; asks unless approvals are off",
    "file_mkdir": "project folder, local",
    "file_move": "project file edit, checkpointed",
    "file_write": "project file edit, checkpointed",
    "desktop_activate_window": "moves window focus only",
    "terminal_run": "has its own Rule of Two branch (network and host mode) in policy.is_external_action",
}
# Owner decisions: these always ask, in every approval mode, and cannot be granted for a chat. That rule is built in
# its own PR (the "#357 owner decisions" PR), not by the Rule of Two list; they are named here so none goes unclassified.
ALWAYS_ASK = {
    "self_edit": "owner decision: Echo editing its own code always asks",
    "self_rollback": "owner decision: Echo editing its own code always asks",
    "open_application": "owner decision: opening a web address always asks",
    "open_chrome": "owner decision: opening a web address always asks",
    "ha_call_service": "owner decision: Home Assistant device changes always ask (Home Assistant PR)",
    "ha_turn_off": "owner decision: Home Assistant device changes always ask (Home Assistant PR)",
    "ha_turn_on": "owner decision: Home Assistant device changes always ask (Home Assistant PR)",
}

@pytest.fixture(scope="module")
def registry():
    from agent.skills_registry import load_skill_tools
    from agent.tool_registry import ToolRegistry
    from agent.tools import TOOL_METADATA, get_available_tools

    from agent import skills_registry

    saved = dict(ToolRegistry._entries)  # put the process-wide registry back afterwards
    loaded_before = set(skills_registry._loaded_skill_tool_modules)
    import agent.generation_runtime  # noqa: F401  (registers generation_submit)
    import agent.voice_runtime  # noqa: F401

    ToolRegistry.register_from_metadata(get_available_tools(), TOOL_METADATA)
    for folder in sorted((BACKEND / "skills").iterdir()):
        if (folder / "tools.py").exists():
            load_skill_tools(folder)
    entries = dict(ToolRegistry.get_all())
    assert len(entries) > 50, "the registry did not load"
    yield entries
    ToolRegistry._entries = saved
    skills_registry._loaded_skill_tool_modules.intersection_update(loaded_before)  # so a later test can load them again


def unclassified_actions(registry, external):
    """Registered actions that are neither on the Rule of Two list nor written down with a reason."""
    return sorted(n for n, e in registry.items() if getattr(e, "is_action", False)
                  and n not in external and n not in LOCAL_ONLY and n not in ALWAYS_ASK)


def test_every_name_in_external_actions_is_a_registered_tool(registry):
    from agent.lean.toolbox import TOOLSETS

    known = set(registry) | {t for tools in TOOLSETS.values() for t in tools if not t.startswith("@")}
    known |= policy.NATIVE_COMPUTER_ACT  # Claude's native computer tools are not in the registry
    dead = sorted(n for n in policy.EXTERNAL_ACTIONS if n not in known)
    assert dead == [], f"names no tool has: {dead}"


def test_every_registered_action_is_on_the_list_or_written_down_with_a_reason(registry):
    assert unclassified_actions(registry, policy.EXTERNAL_ACTIONS) == []


def test_the_check_notices_a_deleted_name(registry):
    # Mutation check: take email_send, a real outward tool in category "general", off the list.
    assert "email_send" in policy.EXTERNAL_ACTIONS and "email_send" in registry
    assert unclassified_actions(registry, policy.EXTERNAL_ACTIONS - {"email_send"}) == ["email_send"]
    assert unclassified_actions(registry, policy.EXTERNAL_ACTIONS - {"whatsapp_send"}) == ["whatsapp_send"]


def test_the_owner_decided_outward_tools_are_on_the_list(registry):
    decided = {"browse_task", "voice_synthesize_speech", "spotify_play", "spotify_pause", "spotify_next", "spotify_prev",
               "spotify_queue", "discord_contacts_discover"}
    assert sorted(decided - policy.EXTERNAL_ACTIONS) == []


def test_the_approvals_list_has_no_name_that_no_tool_has(registry):
    from agent.lean import approvals

    from agent.lean.toolbox import TOOLSETS

    known = set(registry) | {t for tools in TOOLSETS.values() for t in tools if not t.startswith("@")}
    dead = sorted(n for n in approvals.EXTERNAL_TOOLS if n not in known)
    assert dead == [], f"names no tool has in approvals.EXTERNAL_TOOLS: {dead}"


def test_the_allow_lists_name_real_actions_not_on_the_list(registry):
    stale = sorted(n for n in (*LOCAL_ONLY, *ALWAYS_ASK)
                   if n not in registry or not registry[n].is_action or n in policy.EXTERNAL_ACTIONS)
    assert stale == [], f"allow-list entries that are unregistered, not actions, or already on the list: {stale}"


def test_every_tool_on_the_always_ask_list_really_asks_in_every_mode(registry, monkeypatch):
    """A behaviour check over the list above, not a label: each name, in each approval mode, needs approval and has no
    saved 'Always allow'. (Opening an app asks only for a web address, so it is called with one.)"""
    from agent.lean import approvals, settings

    args_for = {"open_application": {"target": "https://example.com/page"}, "open_chrome": {"url": "https://example.com"}}
    assert ALWAYS_ASK, "the list is empty"
    for name in ALWAYS_ASK:
        entry = registry[name]
        args = args_for.get(name, {})
        for mode in ("smart", "never", "autonomous", "always"):
            monkeypatch.setattr(settings, "approval_mode", lambda m=mode: m)
            needs, reason = approvals.tool_needs_approval(entry, name, args)
            assert needs, (name, mode)
            device = approvals.changes_a_device(entry, args)
            assert approvals.always_asks(name, args) or device, name
            assert approvals.scope_for(name, args, reason, device_change=device) is None, (name, mode)
