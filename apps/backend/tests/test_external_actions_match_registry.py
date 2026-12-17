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
    "file_delete": "project file delete, checkpointed and always asks (destructive)",
    "file_mkdir": "project folder, local",
    "file_move": "project file edit, checkpointed",
    "file_write": "project file edit, checkpointed",
    "discord_contacts_discover": "only reads who is in a channel (it is an untrusted source instead)",
    "terminal_run": "has its own Rule of Two branch (network and host mode) in policy.is_external_action",
}
# Registered actions the owner has not decided on yet. Each is listed in issue #357; do not move one into
# EXTERNAL_ACTIONS here without that decision.
OWNER_DECISION_357 = {
    "browse_task": "owner decision, #357: a browser agent that can fill and submit forms",
    "desktop_activate_window": "owner decision, #357: moves focus only, low harm",
    "open_application": "owner decision, #357: opens an http(s) URL in the browser",
    "open_chrome": "owner decision, #357: opens a URL in Chrome",
    "self_edit": "owner decision, #357: edits Echo's own code (destructive, asks in smart mode)",
    "self_rollback": "owner decision, #357: restores Echo's own code",
    "spotify_next": "owner decision, #357: Spotify playback",
    "spotify_pause": "owner decision, #357: Spotify playback",
    "spotify_play": "owner decision, #357: Spotify playback",
    "spotify_prev": "owner decision, #357: Spotify playback",
    "spotify_queue": "owner decision, #357: Spotify playback",
    "voice_synthesize_speech": "owner decision, #357: cloud voice can spend credit",
    "ha_call_service": "owner decided: always asks (Home Assistant PR), kept out of this list",
    "ha_turn_off": "owner decided: always asks (Home Assistant PR), kept out of this list",
    "ha_turn_on": "owner decided: always asks (Home Assistant PR), kept out of this list",
}


@pytest.fixture(scope="module")
def registry():
    from agent.skills_registry import load_skill_tools
    from agent.tool_registry import ToolRegistry
    from agent.tools import TOOL_METADATA, get_available_tools

    import agent.generation_runtime  # noqa: F401  (registers generation_submit)
    import agent.voice_runtime  # noqa: F401

    ToolRegistry.register_from_metadata(get_available_tools(), TOOL_METADATA)
    for folder in sorted((BACKEND / "skills").iterdir()):
        if (folder / "tools.py").exists():
            load_skill_tools(folder)
    entries = dict(ToolRegistry.get_all())
    assert len(entries) > 50, "the registry did not load"
    return entries


def unclassified_actions(registry, external):
    """Registered actions that are neither on the Rule of Two list nor written down with a reason."""
    return sorted(n for n, e in registry.items() if getattr(e, "is_action", False)
                  and n not in external and n not in LOCAL_ONLY and n not in OWNER_DECISION_357)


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


def test_the_allow_lists_name_real_actions_not_on_the_list(registry):
    stale = sorted(n for n in (*LOCAL_ONLY, *OWNER_DECISION_357)
                   if n not in registry or not registry[n].is_action or n in policy.EXTERNAL_ACTIONS)
    assert stale == [], f"allow-list entries that are unregistered, not actions, or already on the list: {stale}"
