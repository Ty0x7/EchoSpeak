"""The shared settings list: one set of keys, labels, options, groups and defaults for every EchoSpeak look.

The terminal and the desktop app are two looks at the same settings. Both draw the words below (labels, options,
descriptions) from here, served at ``GET /settings/schema``. A look may lay them out differently or abbreviate in a
footer (``short_label``), but may not word them differently. ``tests/test_shared_settings.py`` and the matching
terminal and web tests fail when a copy drifts.

A "surface" is a look: ``app`` or ``tui``. Settings that only one look shows stay in that look; this list holds the
ones both show (and says so in ``surfaces``).
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

SCHEMA_VERSION = 1

GROUPS: list[dict[str, Any]] = [
    {"id": "permissions", "label": "Permissions", "order": 10},
    {"id": "approvals", "label": "Approvals", "order": 20},
    {"id": "privacy", "label": "Privacy", "order": 30},
    {"id": "models", "label": "Models", "order": 40},
    {"id": "chat", "label": "Chat", "order": 50},
    {"id": "voice", "label": "Voice", "order": 60},
    {"id": "search", "label": "Search", "order": 70},
    {"id": "assistant", "label": "Assistant", "order": 80},
    {"id": "companion", "label": "Echo Companion", "order": 90},
]


def _opt(value: Any, label: str, description: str = "", hint: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"value": value, "label": label}
    if description:
        out["description"] = description
    if hint:
        out["hint"] = hint
    return out


def _s(key: str, type_: str, label: str, group: str, default: Any, *, help: str = "", options: list | None = None,
       short_label: str = "", requires: str = "", surfaces: tuple = ("app", "tui"), scope: str = "global",
       apply: str = "plain") -> dict[str, Any]:
    out: dict[str, Any] = {"key": key, "type": type_, "label": label, "group": group, "default": default,
                           "surfaces": list(surfaces), "scope": scope, "apply": apply}
    if help:
        out["help"] = help
    if options:
        out["options"] = options
    if short_label:
        out["short_label"] = short_label
    if requires:
        out["requires"] = requires
    return out


MASTER_KEY = "enable_system_actions"

# Permission switches, in the order both looks show them. Labels are the app's.
_PERMISSIONS = [
    _s(MASTER_KEY, "bool", "Allow actions on this computer", "permissions", False,
       help="Master switch. When off, agents can still chat, search the web, and read files."),
    _s("allow_file_write", "bool", "Create and edit files", "permissions", False, requires=MASTER_KEY,
       help="Inside the folders agents can use. Every overwrite is checkpointed so it can be undone."),
    _s("allow_terminal_commands", "bool", "Run terminal commands", "permissions", False, requires=MASTER_KEY,
       help="Uses the Terminal settings. Dangerous commands still ask first."),
    _s("allow_playwright", "bool", "Browse the web in a real browser", "permissions", False, requires=MASTER_KEY,
       help="For pages that need clicking or logging in."),
    _s("allow_open_application", "bool", "Open apps", "permissions", False, requires=MASTER_KEY,
       help="Launch installed apps and shortcuts, except the ones in Blocked apps."),
    _s("allow_open_chrome", "bool", "Open Chrome", "permissions", False, requires=MASTER_KEY,
       help="Open links in your browser."),
    _s("allow_desktop_automation", "bool", "Control the desktop", "permissions", False, requires=MASTER_KEY,
       help="Click, type, and switch windows. Always asks first."),
    _s("allow_email", "bool", "Email", "permissions", False, requires=MASTER_KEY,
       help="Read and send email with the account in Channels."),
    _s("allow_self_modification", "bool", "Edit EchoSpeak itself", "permissions", False, requires=MASTER_KEY,
       help="Let agents change EchoSpeak's own code. For development only."),
]

_APPROVAL = _s(
    "lean_approval_mode", "select", "Approval mode", "approvals", "smart",
    short_label="approval",
    help="When agents stop and ask you. Approval modes only decide what waits for you: they never override privacy "
         "settings, folder access, the sandbox, or capabilities switched off in Permissions.",
    options=[
        _opt("always", "Ask first", "Ask first: every action waits for your OK."),
        _opt("smart", "Ask for risky actions",
             "Ask for risky actions: deleting files, sending messages, controlling the desktop and dangerous "
             "commands wait for you.", "Recommended"),
        _opt("autonomous", "Work independently",
             "Work independently: desktop control and ordinary commands outside the sandbox run without asking, so "
             "long tasks keep going while you're away. Deleting, dangerous commands, sending messages, cloud costs "
             "and tasks for other agents are never approved for you: they're held and listed for you at the end.",
             "Walk away"),
        _opt("never", "Don't ask",
             "Don't ask: actions run without approval. Commands that could wipe the system, pull requests and tasks "
             "for remote agents still ask."),
    ])

_PRIVACY = _s(
    "privacy_mode", "select", "Privacy mode", "privacy", "standard", apply="privacy_reconcile",
    options=[
        _opt("standard", "Standard", "Everything works as you set it up. Echo shows what talks to the internet."),
        _opt("private", "Private",
             "Your messages, files, memories and searches never go to a service outside your machines. Local models "
             "and your own SearXNG keep working.", "Your content stays home"),
        _opt("offline", "Offline",
             "Only this PC and your own network. Nothing reaches the internet: no web pages, downloads or update "
             "checks."),
    ])

_SEARCH = _s(
    "web_search_provider", "select", "Search engine", "search", "auto",
    help="Auto tries the best one that's configured, then falls back to DuckDuckGo.",
    options=[
        _opt("auto", "Automatic"),
        _opt("duckduckgo", "DuckDuckGo"),
        _opt("searxng", "SearXNG (self-hosted)", "Needs its address (Settings, Search)."),
        _opt("brave", "Brave Search", "Needs an API key (Settings, Search)."),
        _opt("tavily", "Tavily", "Needs an API key (Settings, Search)."),
    ])

_ASSISTANT = _s(
    "assistant_mode", "select", "Assistant mode", "assistant", "unified",
    help="Unified: one Echo for chat and code; attaching a trusted project to a conversation gives Echo file and "
         "terminal tools there. Environments: the classic separate Chat, Code and Agents areas (legacy).",
    options=[
        _opt("unified", "Unified", hint="Recommended"),
        _opt("environments", "Environments (legacy)"),
    ])

_CONTEXT = _s(
    "local.context_length", "int", "Context length", "models", 32768, apply="context_window",
    short_label="context",
    help="How much of the conversation the model can see at once. For a model served from an EchoSpeak preset "
         "(Qwen4, Bonsai) the size is the preset's, and changing it restarts that model's service. "
         "The choices come from GET /settings/context-windows.")

_EFFORTS = ["minimal", "low", "medium", "high", "extra_high", "max", "ultra"]
_EFFORT = _s(
    "chat_reasoning_effort", "select", "Reasoning effort", "chat", "medium", short_label="effort",
    help="How hard the model thinks before it answers, for every chat in the app and the terminal. "
         "Models without effort controls ignore it.",
    options=[_opt(v, v.replace("_", " ").capitalize(), hint="Default" if v == "medium" else "") for v in _EFFORTS])
_THINKING = _s(
    "chat_thinking_enabled", "bool", "Thinking", "chat", True,
    help="Ask the model to think before it answers, when it can.")

_READ_ALOUD = _s(
    "voice_read_aloud", "bool", "Read replies aloud", "voice", False, short_label="read aloud",
    help="Speak each finished reply with the voice from Settings, Voice. One switch for the app and the terminal.")

_COMPANION = _s(
    "companion_enabled", "bool", "Echo Companion", "companion", False, apply="companion",
    help="The small avatar that tells you what your coding agents did.")

SETTINGS: list[dict[str, Any]] = [
    *_PERMISSIONS, _APPROVAL, _PRIVACY, _CONTEXT, _EFFORT, _THINKING, _READ_ALOUD, _SEARCH, _ASSISTANT, _COMPANION,
]
for _i, _row in enumerate(SETTINGS):
    _row["order"] = (_i + 1) * 10

BY_KEY: dict[str, dict[str, Any]] = {row["key"]: row for row in SETTINGS}
PERMISSION_KEYS = tuple(row["key"] for row in _PERMISSIONS)


def schema_payload() -> dict[str, Any]:
    return {"version": SCHEMA_VERSION, "groups": GROUPS, "settings": SETTINGS}


def schema_etag() -> str:
    raw = json.dumps(schema_payload(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return '"' + hashlib.sha256(raw).hexdigest()[:16] + '"'


def option_values(key: str) -> list[Any]:
    return [o["value"] for o in (BY_KEY.get(key) or {}).get("options", [])]


def invalid_option(key: str, value: Any) -> bool:
    """True when ``key`` is a select in the list and ``value`` is not one of its options."""
    row = BY_KEY.get(key)
    return bool(row and row["type"] == "select" and value not in option_values(key))
