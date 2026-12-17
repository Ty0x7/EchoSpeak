"""#357: the Rule of Two list names must be real tool names, and real outward tools must be on it.

EXTERNAL_ACTIONS once held eight names no tool has (calendar_create, github_comment, ...), while the registered
calendar_create_event, github_comment_issue, github_create_pull_request and notion_append_block were missing, so
they ran after outside content with no question when approvals were off. Both directions are derived from the
tool registry so the list cannot go stale unnoticed."""
from pathlib import Path

import pytest

from agent.lean import approvals, policy

BACKEND = Path(__file__).resolve().parents[1]
# is_action tools in an outward category that only read; asking after outside content would not protect anything.
READ_ONLY_IN_OUTWARD_CATEGORY = {"discord_contacts_discover"}
OUTWARD_CATEGORIES = {"discord", "email", "communications"}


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


def test_every_name_in_external_actions_is_a_registered_tool(registry):
    from agent.lean.toolbox import TOOLSETS

    known = set(registry) | {t for tools in TOOLSETS.values() for t in tools if not t.startswith("@")}
    known |= policy.NATIVE_COMPUTER_ACT  # Claude's native computer tools are not in the registry
    dead = sorted(n for n in policy.EXTERNAL_ACTIONS if n not in known)
    assert dead == [], f"names no tool has: {dead}"


def test_every_registered_outward_tool_is_in_external_actions(registry):
    outward = set()
    for name, entry in registry.items():
        if name in approvals.EXTERNAL_TOOLS:
            outward.add(name)
        elif getattr(entry, "is_action", False) and str(getattr(entry, "category", "")) in OUTWARD_CATEGORIES:
            outward.add(name)
    outward -= READ_ONLY_IN_OUTWARD_CATEGORY
    assert outward, "no outward tool found: the criteria matched nothing"
    missing = sorted(n for n in outward if n not in policy.EXTERNAL_ACTIONS)
    assert missing == [], f"outward tools missing from EXTERNAL_ACTIONS: {missing}"
