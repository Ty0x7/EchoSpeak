"""Toolsets and tool execution for the lean loop.

Like Hermes, an agent sees a fixed, named set of tools for the whole turn.
Nothing is re-selected per message, so a tool the agent needs halfway
through a task is always there. Small local models get compact schemas.
"""

from __future__ import annotations

import contextvars
import json
import platform
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from loguru import logger

from agent.lean.policy import redact_payload, redact_secrets

from agent.lean.widgets import collect as collect_widgets
from config import config

# Kept small on purpose (see docs/research/harness-review.md, tool audit): every
# schema is sent on every request, and small models choose worse from long lists.
TOOLSETS: dict[str, list[str]] = {
    "core": [
        "calculate", "system_info",
        "file_list", "file_read", "file_find", "file_search", "file_edit", "file_write",
        "file_copy", "file_move", "file_delete", "checkpoint_undo",
        "project_status", "project_workspace", "save_project_image", "create_artifact", "update_artifact",
        "create_media", "creation_status", "picture_loras",
        "set_reminder", "list_reminders", "cancel_reminder",
        # The real logs of Claude Code and Codex sessions on this computer (agent/lean/session_logs.py).
        "agent_sessions",
    ],
    # Looking things up on the web.
    "web": ["web_search", "safe_web_fetch", "youtube_transcript", "research_notebook", "spawn_workers"],
    # Live data and media shown as cards.
    "live": [
        "weather_live", "sports_live", "browse_task",
        "stock_history", "product_search", "video_search", "image_search",
    ],
    # open_application shows what was built (a page, a game, a document) on the user's screen. An agent that can
    # run commands on this PC can already start apps there; this is the checked route, under the same Open apps
    # switch and approval (GTA_CLONE session, 26 November 2026: the sandbox can't reach the screen).
    "terminal": ["terminal", "process_output", "process_stop", "open_application"],
    "vision": ["take_screenshot", "analyze_screen", "vision_qa", "read_image"],
    "desktop": [
        "open_application", "open_chrome", "notepad_write",
        "desktop_list_windows", "desktop_find_control", "desktop_activate_window",
        "desktop_click", "desktop_type_text", "desktop_send_hotkey", "computer_action",
    ],
    "comms": [
        "email_read_inbox", "email_search", "email_get_thread", "email_send", "email_reply",
        "discord_read_channel", "discord_send_channel", "discord_web_read_recent",
        "discord_web_send", "discord_contacts_add", "discord_contacts_discover",
    ],
    "self": ["self_list", "self_read", "self_grep", "self_git_status", "self_edit", "self_rollback", "project_update_context"],
    "memory": ["memory_save", "memory_search", "chat_search", "document_search", "soul_update"],
    # Skill, MCP, and Connection tools that registered at runtime, plus finding,
    # proposing and checking new connections (agent/integrations.py).
    "skills": ["@external", "find_tools", "find_integrations", "propose_integration", "check_integration", "ask_remote_agent",
               "propose_skill"],
}

# External tools sent with every request before the rest wait for find_tools.
EXTERNAL_INLINE_LIMIT = 12

# What a builder on a small local model is shown up front (Toolbox.focus); team, ask and
# saved-output tools ride along as always-on tools, and everything else waits for find_tools.
BUILDER_FOCUS = {
    "file_list", "file_read", "file_find", "file_search", "file_edit", "file_write", "checkpoint_undo",
    "project_status", "terminal", "process_output", "process_stop",
}

# What any agent on a local model is shown up front in ordinary chat (review R12): the everyday
# tools. Always-on tools ride along; the rest (media, shopping, stocks, integrations, proposals…)
# stay callable by name and load through find_tools. Cloud models keep every schema.
CHAT_FOCUS = BUILDER_FOCUS | {
    "calculate", "file_write", "create_artifact", "update_artifact",
    "set_reminder", "list_reminders", "cancel_reminder",
    "web_search", "safe_web_fetch", "weather_live", "sports_live",
    "take_screenshot", "read_image", "vision_qa", "computer_action", "open_application",
    "memory_save", "memory_search", "chat_search", "document_search",
    # Offered only when this request asks for deep research, so it stays when present.
    "spawn_workers",
    # Saved long results: listed up front here; only the coding profile lists it on the first save (card H1b).
    "read_output",
}

# Lean-native tools that change this PC, held to the same Settings › Permissions
# switches as their registry counterparts (file_write, terminal_run in agent/tools.py).
# Checked when the toolbox is built and again when the tool runs, since settings can
# change mid-turn.
NATIVE_POLICY_FLAGS: dict[str, tuple[str, ...]] = {
    "file_edit": ("ENABLE_SYSTEM_ACTIONS", "ALLOW_FILE_WRITE"),
    "terminal": ("ENABLE_SYSTEM_ACTIONS", "ALLOW_TERMINAL_COMMANDS"),
    "process_output": ("ENABLE_SYSTEM_ACTIONS", "ALLOW_TERMINAL_COMMANDS"),
    "process_stop": ("ENABLE_SYSTEM_ACTIONS", "ALLOW_TERMINAL_COMMANDS"),
}

# Names kept so stored personas and API callers keep working; not offered in the editor.
TOOLSET_ALIASES: dict[str, list[str]] = {"research": ["web", "live"]}
for _alias, _parts in TOOLSET_ALIASES.items():
    TOOLSETS[_alias] = [tool for part in _parts for tool in TOOLSETS[part]]

DEFAULT_TOOLSETS = ["core", "web", "live", "terminal", "vision", "memory", "skills"]

# Names models trained on other harnesses reach for (Claude Code, Codex, OpenAI
# examples): run the matching tool instead of failing with "unknown tool".
# A value may carry fixed arguments, e.g. the old process_start tool.
TOOL_ALIASES: dict[str, tuple[str, dict[str, Any]]] = {
    **{name: ("terminal", {}) for name in ("bash", "shell", "run_command", "run_shell_command", "exec_command",
                                           "execute_command", "run_terminal_cmd", "powershell", "terminal_run")},
    "process_start": ("terminal", {"background": True}),
    "view_image": ("read_image", {}),
    "open_image": ("read_image", {}),
    **{name: ("file_read", {}) for name in ("read_file", "view_file", "read", "cat")},
    **{name: ("file_write", {}) for name in ("write_file", "create_file", "write")},
    **{name: ("file_edit", {}) for name in ("edit_file", "edit", "str_replace", "replace_in_file", "apply_edit")},
    **{name: ("file_search", {}) for name in ("grep", "grep_search", "search_files", "search_code", "rg")},
    **{name: ("file_find", {}) for name in ("glob", "find_files", "file_glob", "find")},
    **{name: ("file_list", {}) for name in ("ls", "list_dir", "list_directory", "list_files")},
    **{name: ("safe_web_fetch", {}) for name in ("web_fetch", "fetch", "fetch_url", "open_url", "browse")},
    **{name: ("web_search", {}) for name in ("search_web", "google_search", "internet_search", "search")},
    **{name: ("memory_save", {}) for name in ("save_memory", "remember")},
    **{name: ("memory_search", {}) for name in ("recall", "search_memory")},
}

# Argument names from the same harnesses, per target tool: renamed, never overriding a value given. An empty or null
# value counts as not given: the native file_read opens `path or file`, so {"path": "", "file": ".env"} read .env
# while the secret mask, which reads path, saw nothing (#324).
ARG_ALIASES: dict[str, dict[str, str]] = {
    # "file" and "filepath": file_read opens `file` too, and the secret mask reads only path (#324).
    "file_read": {"file_path": "path", "filename": "path", "file": "path", "filepath": "path"},
    "file_write": {"file_path": "path", "filename": "path", "contents": "content", "text": "content"},
    "file_edit": {"file_path": "path", "old_string": "old_text", "new_string": "new_text", "old_str": "old_text",
                  "new_str": "new_text"},
    "file_search": {"query": "pattern", "regex": "pattern", "include": "file_glob"},
    "file_find": {"glob": "pattern", "name": "pattern"},
    "file_list": {"directory": "path", "dir": "path", "dir_path": "path"},
    "terminal": {"cmd": "command", "workdir": "cwd", "run_in_background": "background"},
    "safe_web_fetch": {"link": "url"},
    "web_search": {"q": "query"},
}

# Arguments whose tool reads text itself: "NVDA, AMD" is two tickers, "Red|Blue" two options, "step 2" a step.
# They go to the tool as they came.
READS_TEXT_ITSELF = {("ask_user", "options"), ("stock_history", "symbols"), ("task_list", "tasks"), ("task_list", "done")}
# What small models write for yes, no and "not given". The yes and no words are the ones pydantic reads for our other tools.
_YES, _NO = {"true", "yes", "on", "1", "y", "t"}, {"false", "no", "off", "0", "n", "f"}
_NOT_GIVEN = {"", "null", "none"}
_SECONDS = re.compile(r"\s*(?:s|secs?|seconds?)$", re.IGNORECASE)


def _given(args: dict[str, Any], key: str) -> bool:
    """The call gave this argument a value: present, and not null or an empty string."""
    return key in args and args[key] is not None and args[key] != ""


# Tools that take paths on this PC (sandbox /work/... paths are mapped back for them).
FILE_PATH_TOOLS = {"file_read", "file_write", "file_edit", "file_list", "file_find", "file_search", "file_copy",
                   "file_move", "file_delete", "file_mkdir", "read_image"}

# Read-only tools can run in parallel when the model asks for several at once.
PARALLEL_SAFE = {
    "get_system_time", "calculate", "system_info", "file_list", "file_read", "file_find", "file_search",
    "web_search", "safe_web_fetch", "youtube_transcript", "weather_live",
    "sports_live", "project_status", "project_workspace", "memory_search", "chat_search", "email_read_inbox",
    "email_search", "email_get_thread", "discord_read_channel", "self_list",
    "self_read", "self_grep", "self_git_status", "desktop_list_windows",
}

# What the model sees for registry tools, where the registered text is vague,
# overlaps another tool, or exposes parameters that do nothing (Anthropic,
# "Writing effective tools for agents": say when to use each tool, keep
# parameters few and unambiguous). Only the schema changes; the tool doesn't.
TOOL_OVERRIDES: dict[str, dict[str, Any]] = {
    "get_system_time": {"description": "The current local date, time, weekday and time zone on this PC."},
    "calculate": {
        "description": "Evaluate a math expression exactly (arithmetic, percentages, powers, roots). "
        "Use it for any calculation beyond a trivial sum instead of working it out yourself.",
        "params": {"expression": "The expression, e.g. 0.17 * 2340 or sqrt(2) * 10."},
    },
    "system_info": {"description": "This PC: OS, CPU, GPU, memory, disk, network (VPN or not, Wi-Fi or wired) and installed desktop apps."},
    "file_list": {
        "description": "List what is directly inside one folder (files and subfolders). To find files by name "
        "anywhere below a folder use file_find; to search text inside files use file_search.",
        "params": {"path": "Folder to list (default: the project folder).", "limit": "Most entries to return."},
    },
    "web_search": {
        "description": "Search the web for current or factual information. Returns titles, links and snippets. "
        "If the snippets don't answer the question, open the best result with safe_web_fetch.",
        "drop": ["objective", "local_first", "freshness"],
        "params": {"query": "A short keyword query, e.g. 'Edmonton population 2024'."},
        "add": {"read": {"type": "integer", "description": "Also open and read this many top results (0-3). "
                         "Use 2-3 for comparisons, prices, reviews and 'best X' questions."}},
    },
    "safe_web_fetch": {
        "params": {"max_text_chars": "Cap on the page text returned; leave it unset unless the page is huge."},
    },
    "weather_live": {
        "description": "Current weather and today's forecast for a place, from a weather API. "
        "Use this rather than web_search for weather.",
    },
    "analyze_screen": {"description": "Read the text on screen with OCR. Only for models that cannot see images; "
                       "otherwise use take_screenshot, which shows you the actual screen."},
}


_FAILURE_PREFIXES = (
    "refused", "[exit code", "[timed out", "❌",  # ❌: every skill tool's failure marker
    "failed", "error", "path not allowed", "cwd not allowed", "command rejected",
    "command blocked", "tool '", "file write is disabled", "terminal commands are disabled",
    "rejected", "mutation blocked", "playwright error", "unsupported", "exitcode=127",
    # The desktop tools (agent/tools.py) report failure only in their text. "Control not found."
    # once counted as a success, and a 4B model took it as "I clicked Singleplayer".
    "control not found", "window not found", "no matching controls", "click failed", "type failed",
    "hotkey failed", "activate failed", "invalid hotkey", "pywinauto is not available", "no text provided",
    # The rest of agent/tools.py (review R5: 93 failure messages in 36 tools counted as success,
    # among them "Email send failed: …"). Exact starts, never a keyword anywhere: file and page
    # content returned by a tool can begin with any word.
    "destination already exists", "path is a directory", "path is not a directory",
    "file not found", "path not found", "source path not found", "workspace path not found",
    "cwd not found", "original email", "email send failed", "email reply failed", "email read failed",
    "email search failed", "email get_thread failed", "discord bot client not available",
    "discord bot module not available", "playwright is not available", "screen analysis is not available",
    "screen analysis failed", "calculation error", "invalid url", "missing contact", "missing discord",
    "undo is blocked", "code preview is disabled", "code preview blocked", "code preview failed",
    "self-modification is disabled", "system actions are disabled", "file operations are disabled",
    "artifact write is disabled", "discord contacts update is disabled", "application launching is disabled",
    "desktop automation is disabled", "execution_status=error", "browse failed", "invalid discord",
    "discord contact discovery failed", "could not find user", "discord web read failed", "discord web send failed",
    "no content provided", "search error", "invalid youtube url", "youtube transcript is not available",
    # Found on 22 December 2026: refusals and faults that still counted as done.
    "no checkpoints found", "no checkpoint exists for", "invalid checkpoint entry", "checkpoint path is outside",
    "checkpoint scope could not be verified", "the undo history can't be read",
    "timed out sending message to", "timed out reading messages from", "message content is required", "message is empty",
    "discord bot is not enabled", "discord bot is not running", "discord bot is still connecting",
    "discord bot event loop is unavailable", "discord bot loop is not running", "the bot is not connected to any discord",
    "unknown discord recipient", "discord recipient '", "discord web is not logged in", "discord ui did not load",
    "no messages found (discord ui not loaded", "email integration is not enabled",
    "playwright browsers not available", "desktop automation is only supported", "notepad_write is only supported",
    "open_chrome is only supported", "binary file detected", "command is empty", "give a query.", "[stopped after",
    "not a file:", "not a directory:", "path must be within project root", "search timed out.", "skill review blocked",
    # Not failures, so not listed: empty results ("No emails found.", "No matches found …").
)
# Structured failure lines some tools print instead of a sentence: "[WEATHER_LIVE] ok=false …",
# "ExitCode=1 Status=fail …", "Channel 'x' not found in server 'y'".
_FAILURE_LINE = re.compile(r"^(?:\[[A-Z_]+\]\s+ok=false\b|\[exited with code (?!0\b)-?\d+\b|exitcode=-?\d+\s+status=(?:fail|timeout)\b|channel '[^'\n]*' not found in server\b"
                           r"|server '[^'\n]*' not found\.|'[^'\n]*' is not a text channel\.|file has \d+ lines\. start line \d+ is out of range"
                           r"|found user '[^'\n]*' but no messages in dm\b|discovered dm url \S+ but failed to save\b"
                           r"|notepad opened and artifact saved to [^\n]*, but typing failed\b|backup file [^\n]* not found\. re-run undo|[^\n]* was left as it is\. its backup was made by an older version"
                           r"|skill '[^'\n]*' (?:already exists at|was not found\.)|skill \*\*[^*\n]*\*\* (?:is still experimental|failed activation validation)"
                           r"|🤖 \*\*remote agent response\*\* \(task: `[^`\n]*`, status: (?:failed|rejected|cancell?ed)\))",
                           re.IGNORECASE)
# Failures of an action that had already started: it may have taken effect, so it is never repeated blindly.
_EFFECT_UNKNOWN = re.compile(r"^(?:\[timed out|\[stopped after|timed out sending message to\b|exitcode=124\s+status=timeout\b)", re.IGNORECASE)


def looks_failed(output: str) -> bool:
    """Whether a tool's plain-text result reports a failure (its first line, by known shapes only)."""
    text = str(output or "").strip()
    return text.lower().startswith(_FAILURE_PREFIXES) or bool(_FAILURE_LINE.match(text))


# Exceptions a tool raises when it checks its inputs and refuses (bad arguments, validation, a
# missing file, a denied permission): nothing ran, so the call simply failed. Any other exception
# may have interrupted an effect halfway (a lost connection, a timeout, a cancel mid-batch), so its
# outcome is uncertain and the work ledger won't let it be repeated blindly. A tool that can fail
# after it starts changing things raises something else (OSError, InterruptedError, RuntimeError);
# computer_action does (agent/lean/computer.py _stopped). Review R1: every exception used to count
# as uncertain, so one bad click coordinate needed the owner to reconcile it by hand.
_REJECTED_BEFORE_EFFECT = (ValueError, TypeError, LookupError, PermissionError,
                           FileNotFoundError, NotADirectoryError, IsADirectoryError, FileExistsError)


def uncertain_after(exc: BaseException) -> bool:
    """Whether a tool's exception leaves its effect unknown (see _REJECTED_BEFORE_EFFECT)."""
    return not isinstance(exc, _REJECTED_BEFORE_EFFECT)


# MCP errors agent/mcp_client.py reports before anything reached the server: nothing ran.
_MCP_NOT_SENT = {"mcp_server_unavailable", "invalid_mcp_tool_name", "mcp_scope_denied"}


def _mcp_outcome(raw: Any, output: str) -> tuple[bool, bool, str]:
    """(ok, uncertain, output) for an MCP result that arrived as JSON text.

    mcp_client returns its own failures as a JSON string ({"isError": true, "error": {...}}), and a server's
    error result can arrive the same way. Read as text it looked like success, and the work ledger recorded
    the action as completed (C1). A call that raised in flight (timeout, lost connection) may have acted on
    the server, so its effect is unknown; one stopped before sending, or reported by the server, failed.
    """
    payload = raw
    if isinstance(raw, str) and raw.lstrip().startswith("{"):
        try:
            payload = json.loads(raw)
        except ValueError:
            return True, False, output
    if not isinstance(payload, dict) or not payload.get("isError"):
        return True, False, output
    error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
    code = str(error.get("code") or "")
    message = str(error.get("message") or "").strip()
    if not code:  # the server's own error result: the tool ran and said it failed
        return False, False, output
    return False, code not in _MCP_NOT_SENT, f"Error: the MCP call failed ({code}){': ' + message if message else ''}.\n{output}"


def _declared_type(spec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """(the one type a parameter declares besides null, its schema), or ("", {}) when it is open to more than one."""
    options = [dict(option) for option in spec.get("anyOf") or spec.get("oneOf") or [spec]]
    found = [(kind, option) for option in options
             for kind in (option.get("type") if isinstance(option.get("type"), list) else [option.get("type")])
             if kind != "null"]
    return found[0] if len(found) == 1 and found[0][0] else ("", {})


def _typed_argument(key: str, value: Any, spec: dict[str, Any]) -> Any:
    """`value` as the type its schema declares when text can only mean that; ValueError when it can't be that type.

    Models send "false" for false, and every non-empty text counts as true: replace_all "false" replaced everything.
    A parameter that takes text is never touched: a file's content can be "false" or "12".
    """
    kind, schema = _declared_type(spec)
    if value is None or value == "" or not isinstance(value, (str, list, dict)):
        return value
    text = value.strip() if isinstance(value, str) else ""
    if kind == "boolean":
        if text.lower() in _YES | _NO:
            return text.lower() in _YES
        raise ValueError(f"{key} must be true or false")
    if kind in {"integer", "number"} and re.search(r"second|timeout", f"{key} {spec.get('description') or ''}", re.IGNORECASE):
        text = _SECONDS.sub("", text)  # "120s" where the argument is in seconds
    if kind == "integer":
        if re.fullmatch(r"[+-]?[0-9]{1,18}(\.0+)?", text):
            return int(text.partition(".")[0])
        raise ValueError(f"{key} must be a whole number, such as 5")
    if kind == "number":
        if re.fullmatch(r"[+-]?[0-9]{1,18}(\.[0-9]+)?", text):
            return float(text) if "." in text else int(text)
        raise ValueError(f"{key} must be a number, such as 5 or 2.5")
    if kind == "array" and isinstance(value, str) and (schema.get("items") or {}).get("type") == "string":
        allowed = schema["items"].get("enum") or []
        if (text.lower() in [str(item).lower() for item in allowed]) if allowed else not (text[:1] == "[" and text[-1:] == "]"):
            return [text if allowed else value]
        raise ValueError(f"{key} must be a list, such as {json.dumps(allowed[:2] or ['first', 'second'])}")
    return value


@dataclass
class ToolResult:
    ok: bool
    output: str
    duration_ms: int
    # Cards for the chat built from the tool's own data (see agent/lean/widgets.py).
    widgets: list[dict[str, Any]] = field(default_factory=list)
    # Facts for the step's summary line (agent/lean/steps.py), e.g. results and pages read.
    meta: dict[str, Any] = field(default_factory=dict)
    # Scoped IDs only. The provider loads actual pixels immediately before inference.
    observations: list[dict[str, str]] = field(default_factory=list)
    # What happened to the call (agent/lean/evidence.py OUTCOMES), set where it is known.
    outcome: str = ""
    # What the harness observed it change: files on disk, a process's exit, the screen.
    effects: list[dict[str, Any]] = field(default_factory=list)
    uncertain: bool = False  # execution lost its receipt; unsafe to repeat automatically
    own_words: bool = False  # a failure in EchoSpeak's own words: nothing from the tool's source is in it
    outside: bool = False  # a sandbox command that fetched with "Always on" internet: what it printed is outside text

    def __post_init__(self) -> None:
        if not self.outcome:
            self.outcome = "ok" if self.ok else "failed"


@dataclass
class NativeTool:
    """A lean-runtime tool implemented here instead of in ToolRegistry."""

    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[[dict[str, Any]], str | ToolResult]
    parallel_safe: bool = False
    # Set for tools that hand the conversation to another agent. Called before
    # the tool runs: returns an "Error: ..." for bad arguments, otherwise the
    # short note shown on the tool card in the caller's message.
    handoff: Optional[Callable[[dict[str, Any]], str]] = None
    # A "final output" tool (complete_task): once it succeeds the agent's turn ends.
    ends_turn: bool = False
    # Coordination tools (handoff, task board, completion) the runtime offers only
    # when they apply: kept whatever toolsets the persona has.
    always: bool = False
    # Callable by name but never sent as a schema: Claude's computer toolset members,
    # which the Anthropic adapter declares as one native toolset instead.
    hidden: bool = False
    # Offered whenever this tool is: the toolset members come with computer_action.
    rides_with: str = ""
    # Asks the owner on every call, whatever the approval mode and without an "always allow" grant: the reason shown
    # on the card. Used where the owner's explicit consent is the authorisation itself (a memory correction, #239).
    consent: str = ""
    # Called with the arguments before any approval card: returns "Error: ..." when the call can't be carried out as
    # given, so the owner is never asked to approve something that would then be refused (use_project_folder).
    check: Optional[Callable[[dict[str, Any]], str]] = None


def _alias_key(name: str) -> str:
    """'Web-Fetch' and 'web fetch' -> 'web_fetch'."""
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")


def _flag_enabled(flag: str) -> bool:
    return bool(getattr(config, str(flag).lower(), False))


_APP_WORDS = re.compile(
    r"(?i)\b(open|launch|start|run|play|close|switch\s+to|app|apps|application|program|game|games|shortcut|"
    r"desktop|window|click|type|screen)\b")


def wants_apps(goal: str) -> bool:
    """The request is about launching apps or using the desktop."""
    return bool(_APP_WORDS.search(str(goal or "")))


def native_permitted(name: str) -> bool:
    """A lean-native tool's Settings › Permissions switches are all on (or it has none)."""
    return all(_flag_enabled(flag) for flag in NATIVE_POLICY_FLAGS.get(name, ()))


def _compact_description(text: str, limit: int = 240) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    period = cut.rfind(". ")
    return (cut[: period + 1] if period > 80 else cut.rstrip() + "…")


def _compact_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Trim a JSON schema to what a small model needs to call the tool."""
    properties = {}
    for key, raw in dict(schema.get("properties") or {}).items():
        prop = dict(raw or {})
        clean: dict[str, Any] = {}
        if "anyOf" in prop and "type" not in prop:
            types = [item.get("type") for item in prop["anyOf"] if isinstance(item, dict) and item.get("type") not in (None, "null")]
            if types:
                clean["type"] = types[0]
        for field in ("type", "enum", "items", "default"):
            if field in prop:
                clean[field] = prop[field]
        if prop.get("description"):
            clean["description"] = _compact_description(prop["description"], 140)
        clean.setdefault("type", "string")
        properties[key] = clean
    compact: dict[str, Any] = {"type": "object", "properties": properties}
    required = [item for item in list(schema.get("required") or []) if item in properties]
    if required:
        compact["required"] = required
    return compact


# The most tools a request that names connected apps keeps listed on a focused model (Toolbox.named_app_tools).
NAMED_APP_TOOLS = 12

class Toolbox:
    def __init__(
        self,
        *,
        toolsets: Optional[list[str]] = None,
        extra_tools: Optional[list[NativeTool]] = None,
        session_id: str = "default",
        project_root: str = "",
    ) -> None:
        from agent.tool_registry import ToolRegistry

        self.session_id = session_id
        self.project_root = project_root
        self.notes: list[str] = []
        # The request named this PC as where commands run (see runtime._ON_THIS_PC).
        self.prefer_host = False
        self.native: dict[str, NativeTool] = {tool.name: tool for tool in (extra_tools or [])}
        wanted: list[str] = []
        include_external = False
        for name in toolsets or DEFAULT_TOOLSETS:
            if name == "all":
                wanted.extend(ToolRegistry.get_names())
                wanted.extend(self.native)
                include_external = True
                continue
            for tool in TOOLSETS.get(name, [name]):
                if tool == "@external":
                    include_external = True
                else:
                    wanted.append(tool)
        if include_external:
            for entry_name, entry in ToolRegistry.get_all().items():
                if str(getattr(entry, "origin", "native")) in {"skill", "mcp", "connection"}:
                    wanted.append(entry_name)

        self.entries: dict[str, Any] = {}
        for name in dict.fromkeys(wanted):
            if name in self.native:
                continue
            entry = ToolRegistry.get(name)
            if entry is None or not getattr(entry, "available", True):
                continue
            if not self._entry_in_scope(name, entry):
                continue
            if any(not _flag_enabled(flag) for flag in getattr(entry, "policy_flags", ()) or ()):
                continue
            self.entries[name] = entry
        # Native tools only appear when one of their toolsets was requested, and the
        # owner's permission switches allow them.
        requested = set(wanted)
        self.requested = requested
        self.native = {name: tool for name, tool in self.native.items()
                       if (name in requested or tool.always or (tool.rides_with and tool.rides_with in requested))
                       and native_permitted(name)}
        # Connected apps can bring dozens of tools each (one Photoshop server has 128). Past a
        # few, their schemas wait until find_tools asks for them (Anthropic's Tool Search,
        # "deferred loading"): every schema is sent on every request, and small models
        # choose worse from long lists. A deferred tool is still callable by name.
        self.deferred: set[str] = set()
        # Bumped whenever the schemas change mid-turn, so the loop re-sends them.
        self.schema_version = 0
        external = [name for name, entry in self.entries.items()
                    if str(getattr(entry, "origin", "native")) in {"skill", "mcp", "connection"}]
        if len(external) > EXTERNAL_INLINE_LIMIT and "find_tools" in requested:
            self.deferred = set(external)
            self._offer_find_tools()
            groups: dict[str, int] = {}
            for name in external:
                entry = self.entries[name]
                group = str(getattr(entry, "mcp_server", "") or getattr(entry, "owner", "") or "skills").split(":")[-1]
                groups[group] = groups.get(group, 0) + 1
            listing = ", ".join(f"{group} ({count})" for group, count in sorted(groups.items()))
            self.notes.append(f"{len(external)} tools from connected apps load on demand: {listing}. "
                              "Call find_tools with what you need before using one.")

    def _entry_in_scope(self, name: str, entry: Any) -> bool:
        from agent.tool_registry import ToolRegistry

        if getattr(entry, "origin", None) in {"mcp", "connection"} and ToolRegistry.get(name) is not entry:
            return False
        if not (getattr(entry, "project_ids", ()) or getattr(entry, "session_ids", ())):
            return True
        from agent.state import get_state_store

        state = get_state_store().get_thread_state(self.session_id)
        return ToolRegistry.available_in_scope(name, project_id=state.active_project_id or "",
                                              session_id=self.session_id)

    def _offer_find_tools(self) -> None:
        if "find_tools" in self.native:
            return
        self.native["find_tools"] = NativeTool(
            name="find_tools",
            description=("Load more tools by what they do, e.g. \"web search\", \"blender render\" or \"obs scenes\": "
                         "the user's connected apps and any of your tools not listed yet. They become callable "
                         "from your next step."),
            parameters={"type": "object", "properties": {
                "query": {"type": "string", "description": "What you need to do, or the app's name."},
            }, "required": ["query"]},
            func=self._find_tools,
        )

    def named_app_tools(self, text: str) -> set[str]:
        """Tools of the connected apps the request names ("reset omar_t's password in the accounts service").

        A clean X1/XH1 comparison (18 November 2026) told qwen3.5:9b "Connected apps: accounts" and it still searched
        the files for "the accounts service" in 7 of 8 runs: it never chose find_tools. When the owner names the app,
        nothing needs choosing. At most NAMED_APP_TOOLS, so a broadly named app can't undo the focus.
        """
        words = set(re.findall(r"[a-z0-9]+", str(text or "").lower()))
        by_app: dict[str, set[str]] = {}
        for name in self.entries:
            app = self._app(name).strip().lower()
            if app and str(getattr(self.entries.get(name), "origin", "")) in {"mcp", "connection"}:
                by_app.setdefault(app, set()).add(name)
        named = set()
        for app, names in sorted(by_app.items()):
            if set(app.split()) <= words and len(named | names) <= NAMED_APP_TOOLS:
                named |= names
        return named

    def focus(self, keep: set[str], named_in: str = "") -> None:
        """Send only `keep`'s schemas; every other tool waits behind find_tools, still callable by name.

        For small local models (Claude Code defers its rarely used tools the same way): a 4B
        builder offered 58 tools spent minutes per step and chose worse among them. The tools of a connected
        app that ``named_in`` (the request) names stay listed.
        """
        keep = set(keep) | (self.named_app_tools(named_in) if named_in else set())
        self.focused_keep = set(keep)   # a native tool added later waits too unless it is in here (read_output, H1b)
        held = {name for name in self.entries if name not in keep}
        held |= {name for name, tool in self.native.items()
                 if name not in keep and name != "find_tools" and not tool.always and not tool.hidden}
        if not held:
            return
        # Connected apps newly held here are named, or a model asked to use "the accounts service" sees six
        # alphabetical built-ins as examples and concludes the app isn't there (eval X1). Apps already deferred by
        # the inline limit are named in that note.
        apps = sorted({self._app(name).strip() for name in held - self.deferred
                       if str(getattr(self.entries.get(name), "origin", "")) in {"skill", "mcp", "connection"}} - {""})
        self.deferred |= held
        self._offer_find_tools()
        self.schema_version += 1
        named = f" Connected apps: {', '.join(apps)}; find_tools with an app's name loads its tools." if apps else ""
        self.notes.append(f"Only your main tools are listed, to keep this model focused. {len(held)} more "
                          f"(for example {', '.join(sorted(held)[:6])}) load when you call find_tools with what you need."
                          + named)

    # Words that say nothing about which tool is meant.
    _PLAIN = frozenset("""a an and are as at be by can do does did for from get give go have help how i if in into is it
        its let lets look make me my of on or out please show so some than that the their them then there these they this
        to up us use want was we what when where which who why will with would you your about all any just like need""".split())

    def suggest(self, request: str, limit: int = 2) -> list[str]:
        """Deferred tools the request itself names strongly enough to list up front.

        The find_tools keyword score, run on the request before the first step, so a focused local model sees a
        tool it would otherwise have to know to ask for (owner session f75dae98: "look at codex and claude
        sessions" never reached agent_sessions). Strong matches only: a word of the tool's name and at least two
        distinct meaningful words of the request in its name or description. At most ``limit`` tools.
        """
        words = {w for w in re.findall(r"[a-z0-9]+", str(request or "").lower()) if len(w) > 2 and w not in self._PLAIN}
        if not words or not self.deferred:
            return []

        def vocab(name: str) -> set[str]:
            found = set(re.findall(r"[a-z0-9]+", (name + " " + self._description(name)).lower()))
            return found | {w.rstrip("s") for w in found}

        texts = {name: vocab(name) for name in self.names}
        # A word that appears in at most two tools says which tool is meant ("codex", "claude"); "project",
        # "check" or "create" appear in many and say nothing (they listed save_project_image for "create
        # hello.txt in the project" in the evaluation prompts).
        def distinctive(word: str) -> bool:
            forms = {word, word.rstrip("s")}
            return sum(1 for text in texts.values() if forms & text) <= 2

        scored: list[tuple[int, str]] = []
        for name in sorted(self.deferred):
            if name.startswith("mcp__"):
                continue      # connected apps have their own listing rules
            name_words = set(re.findall(r"[a-z0-9]+", name.lower()))
            name_words |= {w.rstrip("s") for w in name_words}
            hits = {w for w in words if {w, w.rstrip("s")} & texts.get(name, set())}
            in_name = {w for w in hits if {w, w.rstrip("s")} & name_words}
            rare = {w for w in hits if distinctive(w)}
            if in_name and len(rare) >= 2:
                scored.append((3 * len(in_name) + 2 * len(rare) + len(hits), name))
        scored.sort(key=lambda row: (-row[0], row[1]))
        return [name for _score, name in scored[:limit]]

    def list_suggested(self, request: str) -> list[str]:
        """List what ``suggest`` finds (they stay callable either way)."""
        found = self.suggest(request)
        if found:
            self.deferred.difference_update(found)
            self.schema_version += 1
        return found

    # Naming MCP, a connector or an integration is asking about connections (campaign round 3, mcplab).
    _CONNECT_REQUEST = re.compile(r"(?i)\bmcp\b|\bmodel context protocol\b|\bintegrations?\b|\bconnectors?\b")
    _CONNECT_TOOLS = ("find_integrations", "propose_integration", "check_integration")

    def list_connection_tools(self, request: str) -> list[str]:
        """List the connection tools when the request names MCP, a connector or an integration.

        Live (mcplab, qwen3.5:9b, Chat): "connect an MCP filesystem server for my notes folder … set it up" reached
        find_integrations in 1 of 3 runs; the others searched the web for install steps and suggested nothing.
        ``suggest`` needs a word of the tool's own name, and nobody says "find integrations".
        """
        if not self._CONNECT_REQUEST.search(str(request or "")):
            return []
        found = [name for name in self._CONNECT_TOOLS if name in self.deferred]
        if found:
            self.deferred.difference_update(found)
            self.schema_version += 1
        return found

    def _description(self, name: str) -> str:
        tool = self.native.get(name)
        return str(tool.description if tool else getattr(self.entries.get(name), "description", "") or "")

    def _app(self, name: str) -> str:
        """The connected app a tool belongs to, followed by a space, or "" for EchoSpeak's own tools."""
        entry = self.entries.get(name)
        app = str(getattr(entry, "mcp_server", "") or "").split(":")[-1] if entry is not None else ""
        if not app and name.startswith("mcp__") and name.count("__") >= 2:
            app = name.split("__")[1]
        return f"{app.replace('_', ' ')} " if app else ""

    def _find_tools(self, args: dict[str, Any]) -> str:
        words = [w for w in re.findall(r"[a-z0-9]+", str(args.get("query") or "").lower()) if len(w) > 1]
        if not words:
            return "Error: say what the tool should do, e.g. \"render\" or the app's name."
        from agent import semantic

        pool = sorted(self.deferred | {n for n in self.entries if n not in self.deferred and n.startswith("mcp__")})
        # A connected app's name is part of what matches: "the accounts service" finds the accounts app's tools.
        texts = [f"{self._app(name)}{name.split('__')[-1].replace('_', ' ')}: {self._description(name)}"
                 for name in pool]
        # By meaning too, when the local embedding model is installed: "make the video brighter"
        # finds a tool called adjust_lumetri. Keywords alone otherwise (agent/semantic.py).
        meaning = semantic.similarities(str(args.get("query") or ""), texts) or [0.0] * len(pool)
        scored: list[tuple[float, str]] = []
        for name, text, similarity in zip(pool, texts, meaning):
            keyword = sum(3 if w in name.lower() else 1 for w in words if w in text.lower())
            if keyword or similarity >= 0.35:
                scored.append((keyword + 10 * max(0.0, similarity), name))
        scored.sort(key=lambda row: (-row[0], row[1]))
        found = [name for _, name in scored[:8]]
        if not found:
            return f"No tool matches \"{args.get('query')}\". Use find_integrations to connect a new app."
        self.deferred.difference_update(found)
        self.schema_version += 1
        lines = [f"- {name}: {_compact_description(self._description(name), 160)}" for name in found]
        return "Loaded these tools; call them from your next step:\n" + "\n".join(lines)

    @property
    def names(self) -> list[str]:
        return list(self.entries) + list(self.native)

    def computer_ready(self) -> bool:
        """Screen capture and desktop input are both usable this turn."""
        names = set(self.names)
        return ({"take_screenshot", "computer_action"} <= names and platform.system() == "Windows"
                and bool(getattr(config, "enable_system_actions", False))
                and bool(getattr(config, "allow_desktop_automation", False)))

    def computer_context(self, native: bool = False, goal: str = "") -> str:
        """Describe this turn's actual screen/control tools without granting any.

        native: the model gets Claude's own computer toolset instead of computer_action
        (agent/lean/cloud_streams.py), so the note names its actions instead.
        goal: the request. App names (favorites, blocked apps) are added only when it is
        about launching apps or using the desktop; elsewhere they are noise a model can
        mistake for facts (a shortcut called "26.2" was once given as Echo's version).
        """
        names = set(self.names)
        if not names.intersection({"take_screenshot", "read_image", "vision_qa", "computer_action"}):
            return ""
        guidance = (" Use your built-in computer tool for mouse and keyboard input, never a made-up terminal click command."
                    if native else " Use computer_action for mouse/keyboard input, never a made-up terminal click command.")
        if "open_application" in names:
            if not getattr(config, "allow_open_application", False):
                guidance += " App launching is disabled in Settings > Permissions > Open apps."
            else:
                guidance += ((" open_application launches installed apps by Start-menu name, desktop shortcut name or "
                              "executable path; apps in the owner's Blocked apps list are refused.")
                             if platform.system() == "Windows" else
                             (" open_application opens an installed app by name, or a file, folder or URL (target) in "
                              "its default app, and checks the window appeared; apps in the owner's Blocked apps list "
                              "are refused."))
                if wants_apps(goal):
                    favorites = list(getattr(config, "open_application_favorites", None) or [])
                    blocked = list(getattr(config, "open_application_blocklist", None) or [])
                    if favorites:
                        guidance += (" App or shortcut names the owner often opens (suggestions, not a complete list "
                                     "of what may launch): " + json.dumps(favorites[:12], ensure_ascii=False)[:600] + ".")
                    if blocked:
                        guidance += (" Blocked apps, never to be opened any other way: "
                                     + json.dumps(blocked[:20], ensure_ascii=False)[:600] + ".")
        if "computer_action" not in names:
            return ("Computer control is not available to this agent. Screen/image tools only inspect; "
                    "they do not click or type. To enable control, the owner must find this agent under Agents "
                    "in the left sidebar, click its Edit button and enable Desktop control, then enable "
                    "Allow actions on this computer and Control the desktop in Settings > Permissions. "
                    "Do not substitute terminal scripts "
                    "for a missing or denied desktop permission.")
        if platform.system() != "Windows":
            return "Computer control is unavailable on this operating system; desktop input currently requires Windows."
        if not (getattr(config, "enable_system_actions", False) and getattr(config, "allow_desktop_automation", False)):
            return ("computer_action is offered by this agent's Desktop toolset, but desktop control is disabled. "
                    "The owner must enable Allow actions on this computer and Control the desktop in "
                    "Settings > Permissions before it can act. Do not bypass those settings with terminal commands.")
        if "take_screenshot" not in names:
            return ("computer_action is enabled for this agent, but take_screenshot is not in its toolbox. "
                    "The owner should also enable Screen & images (Vision) when editing this agent, "
                    "so it can get the fresh observation ID required for input." + guidance)
        if native and self.computer_ready():
            return ("Computer control is enabled for this agent through your built-in computer tool. Take a screenshot "
                    "first, act in its coordinates, then take another screenshot to check before continuing. Holds and waits "
                    "last at most 5 seconds here, and pressing and releasing a mouse button in separate steps is off "
                    "(use left_click_drag). Desktop approvals still apply." + guidance)
        return ("Computer control is enabled for this agent through computer_action. Capture with take_screenshot, "
                "then pass its observation_id and a small actions array to computer_action; inspect the returned "
                "image before continuing. Fresh captures and existing desktop approvals are still required." + guidance)

    def restrict_to_read_only(self) -> None:
        """Keep only tools that look things up: for turns that plan, not act."""
        self.entries = {name: entry for name, entry in self.entries.items() if name in PARALLEL_SAFE}
        self.native = {name: tool for name, tool in self.native.items() if tool.parallel_safe or tool.always}

    def schemas(self) -> list[dict[str, Any]]:
        rendered: list[dict[str, Any]] = []
        for name, entry in self.entries.items():
            if name in self.deferred:
                continue
            schema: dict[str, Any] = dict(getattr(entry, "input_schema", {}) or {})
            if not schema.get("properties"):
                func = getattr(entry, "func", None)
                args_schema = getattr(func, "args_schema", None)
                if args_schema is not None:
                    try:
                        schema = args_schema.model_json_schema()
                    except Exception:
                        schema = {"type": "object", "properties": {}}
            description = getattr(entry, "description", "") or getattr(getattr(entry, "func", None), "description", "")
            parameters = _compact_schema(schema)
            override = TOOL_OVERRIDES.get(name) or {}
            if override.get("description"):
                description = override["description"]
            for dropped in override.get("drop", ()):
                parameters["properties"].pop(dropped, None)
                if dropped in parameters.get("required", []):
                    parameters["required"].remove(dropped)
            for param, text in (override.get("params") or {}).items():
                if param in parameters["properties"]:
                    parameters["properties"][param]["description"] = text
            for param, spec in (override.get("add") or {}).items():
                parameters["properties"].setdefault(param, dict(spec))
            rendered.append({
                "type": "function",
                "function": {
                    "name": name,
                    "description": _compact_description(description, 320),
                    "parameters": parameters,
                },
            })
        for tool in self.native.values():
            if tool.hidden or tool.name in self.deferred:
                continue
            rendered.append({
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            })
        return rendered

    def entry(self, name: str) -> Any:
        return self.entries.get(name)

    def is_parallel_safe(self, name: str) -> bool:
        if name in self.native:
            return self.native[name].parallel_safe
        return name in PARALLEL_SAFE

    def handoff(self, name: str) -> Optional[Callable[[dict[str, Any]], str]]:
        tool = self.native.get(name)
        return tool.handoff if tool else None

    def ends_turn(self, name: str) -> bool:
        tool = self.native.get(name)
        return bool(tool and tool.ends_turn)

    def resolve_name(self, name: str) -> str:
        """Accept harmless spelling drift such as 'Web-Search' -> 'web_search'."""
        if name in self.entries or name in self.native:
            return name
        key = re.sub(r"[^a-z0-9]", "", str(name or "").lower())
        for candidate in self.names:
            if re.sub(r"[^a-z0-9]", "", candidate.lower()) == key:
                return candidate
        alias = TOOL_ALIASES.get(_alias_key(name))
        if alias and (alias[0] in self.entries or alias[0] in self.native):
            return alias[0]
        return name

    def _schema_aliases(self, name: str) -> list[tuple[str, tuple[str, ...]]]:
        """Per field of a registry tool's argument schema: (the name it accepts first, the other names it accepts),
        in the order pydantic tries them."""
        schema = getattr(getattr(self.entries.get(name), "func", None), "args_schema", None)
        found: list[tuple[str, tuple[str, ...]]] = []
        for field in (getattr(schema, "model_fields", None) or {}).values():
            names = [c for c in (getattr(getattr(field, "validation_alias", None), "choices", None) or [])
                     if isinstance(c, str)]
            if len(names) > 1:
                found.append((names[0], tuple(names[1:])))
        return found

    def _typed_arguments(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """The call's arguments as the types the tool's own schema declares, for our own tools only: what an MCP
        server, a connection or a skill receives is what the model sent."""
        native, entry = self.native.get(name), self.entries.get(name)
        if native is not None:
            schema = native.parameters
        elif str(getattr(entry, "origin", "")) == "native" and getattr(entry.func, "args_schema", None) is not None:
            try:
                schema = entry.func.args_schema.model_json_schema()
            except Exception:  # a schema JSON can't describe (as in schemas()): the tool's own validation decides
                return args
        else:
            return args
        typed, required = dict(args), schema.get("required") or ()
        for key, spec in (schema.get("properties") or {}).items():
            if key not in args:
                continue
            if (key not in required and isinstance(args[key], str) and args[key].strip().lower() in _NOT_GIVEN
                    and _declared_type(spec)[0] not in {"", "string"}):
                del typed[key]
                continue
            if (name, key) in READS_TEXT_ITSELF:
                continue
            try:
                typed[key] = _typed_argument(key, args[key], spec)
            except ValueError:
                # A registry tool's own validation explains what it can't read.
                if native is not None:
                    raise
        return typed

    def normalize_call(self, name: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """The tool and arguments to actually run: spelling, other harnesses' names, their argument names."""
        resolved = self.resolve_name(name)
        args = dict(args or {})
        alias = TOOL_ALIASES.get(_alias_key(name))
        if alias and resolved == alias[0] and name not in self.entries and name not in self.native:
            for key, value in alias[1].items():
                args.setdefault(key, value)
        for old, new in ARG_ALIASES.get(resolved, {}).items():
            if old in args and not _given(args, new):
                args[new] = args.pop(old)
        if resolved in FILE_PATH_TOOLS and resolved not in self.native:
            # Every other name the file tool's own schema accepts becomes the name it accepts first, which is what the
            # overwrite and removal guards, the approval card's preview and the secret mask read. file_write {"file":
            # …}, file_delete {"dir": …} and file_copy {"to": …} acted on files those checks never saw (#324). The
            # first other name with a value wins; the tool then reads the same value the checks read.
            for first, others in self._schema_aliases(resolved):
                if not _given(args, first):
                    for other in others:
                        if _given(args, other):
                            args[first] = args.pop(other)
                            break
        args = self._typed_arguments(resolved, args)
        if resolved in FILE_PATH_TOOLS:
            # A sandbox path from the terminal (/work/Desktop/...) means the same folder on this PC.
            from agent.lean.terminal import to_host_path

            for key in ("path", "src", "dst", "source", "destination"):
                if isinstance(args.get(key), str) and (host := to_host_path(args[key], self.project_root)):
                    args[key] = host
        if resolved == "terminal" and resolved in self.native:
            if getattr(self, "prefer_host", False) and not str(args.get("where") or "").strip():
                # The user asked for this PC; host commands still go through approvals and the command checks.
                args["where"] = "host"
            terminal = getattr(self.native[resolved].func, "__self__", None)
            if terminal is not None and hasattr(terminal, "effective_where"):
                # The policy sees the destination the Terminal instance will use,
                # including Auto's host fallback when Docker is unavailable.
                from agent.lean.terminal import BoundPlace

                args["where"] = BoundPlace(terminal.effective_where(args))
                if args["where"] != "host" and self._asks_internet_plainly(args):
                    args["network"] = True
        if resolved == "terminal_run":
            args.pop("where", None)  # it runs where the setting says and has no such argument: the checks and card neither
        if resolved == "create_media":
            from agent.generation_service import resolve_selection
            args["provider"], args["model"] = resolve_selection(str(args.get("kind") or "image"),
                str(args.get("provider") or ""), str(args.get("model") or ""))
        return resolved, args

    def _asks_internet_plainly(self, args: dict[str, Any]) -> bool:
        """curl or wget of a web address, once "Always on" waits for a call to ask (terminal._outside_text_read): its
        card is shown anyway (policy._downloads_unflagged), so the internet it needs is on the card and granted by it."""
        from agent.lean import web_commands
        from agent.lean.terminal import network_policy

        return (bool(getattr(self, "taint", None)) and network_policy() == "on"
                and web_commands.downloads(str(args.get("command") or args.get("cmd") or "")))

    def tool_context(self) -> dict[str, Any]:
        root = str(self.project_root or "").strip()
        return {
            "thread_id": self.session_id,
            "session_id": self.session_id,
            "allowed_tool_names": list(self.entries),
            "permissions": {},
            "enforce_tools": True,
            # With a Project attached, work stays inside it. Otherwise the
            # configured file roots (workspace, Desktop, extras) apply.
            "strict_scope": bool(root),
            "project_root": root,
            # Folders the owner allowed for reading only (set by the loop per call, agent/lean/file_access.py).
            "read_roots": list(getattr(self, "read_roots", None) or []),
            # The request already holds text from outside (set by the loop: LeanTurn.taint).
            "outside_text": bool(getattr(self, "taint", None)),
            "lean_runtime": True,
        }

    def run(self, name: str, args: dict[str, Any]) -> ToolResult:
        from agent import privacy

        name = self.resolve_name(name)
        blocked = privacy.tool_block_reason(name, args)
        if blocked:
            return ToolResult(False, f"Blocked by the user's privacy setting: {blocked} This is intended, not a fault: "
                              "don't retry it or look for another way around it. Continue without it, or tell the "
                              "user what it would need.", 0, outcome="refused")
        from agent.lean.secret_files import refuse_marker_write
        marker = self._in_tool_context(lambda: refuse_marker_write(name, args))
        if marker:
            return ToolResult(False, marker, 0, outcome="refused")
        snap = self._file_snapshot(name, args)
        # Connections the tool makes count as its component's (agent/privacy.py backstop).
        with privacy.scope(privacy.tool_component(name, args)):
            result = self._run(name, args)
        result = self._observe(name, args, result)
        from agent.lean import file_access
        if not result.ok and name in file_access.READ_TOOLS and file_access.is_refusal(result.output):
            # The folder boundary said no (a never-readable place, or outside with nobody to ask): a policy result,
            # not a tool fault, so learning and the judge don't count it as a failure to recover from.
            result.outcome = "refused"
        # A project's secrets files are shown without their values (agent/lean/secret_files.py).
        from agent.lean.secret_files import guard_output
        # In the tool's context, so the mask resolves a path as the tool did (a link to .env, #325).
        output = result.output
        result.output = self._in_tool_context(lambda: guard_output(name, args, output))
        if snap is not None and result.ok:
            self._attach_file_change(snap, result)
        return result

    # ── structured file changes (agent/lean/file_changes.py) ────────────
    def _in_tool_context(self, fn: Callable[[], Any]) -> Any:
        from agent.tools import _tool_execution_context

        token = _tool_execution_context.set(self.tool_context())
        try:
            return fn()
        finally:
            _tool_execution_context.reset(token)

    def file_removal_state(self, answer: str, timeline: list[dict[str, Any]]) -> dict[str, tuple[str, bool]]:
        from agent.lean import evidence

        return self._in_tool_context(lambda: evidence.file_removal_state(answer, timeline))

    def recorded_args(self, args: dict[str, Any]) -> dict[str, Any]:
        """A call's arguments for the event stream and the saved turn (agent/lean/secret_files.py)."""
        from agent.lean.secret_files import recorded_args

        return self._in_tool_context(lambda: recorded_args(args))

    def _file_snapshot(self, name: str, args: dict[str, Any]):
        from agent.lean import file_changes

        if name not in file_changes.TRACKED:
            return None
        try:
            return self._in_tool_context(lambda: file_changes.snapshot(name, args))
        except Exception:
            logger.debug("file_change snapshot for {} failed", name, exc_info=True)
            return None

    def _attach_file_change(self, snap: Any, result: ToolResult) -> None:
        from agent.lean import file_changes

        try:
            change = self._in_tool_context(lambda: file_changes.applied(snap, str(self.project_root or "")))
        except Exception:
            logger.debug("file_change for {} failed", snap.name, exc_info=True)
            return
        if change:
            result.meta = {**(result.meta or {}), "file_change": change}

    def replaces_existing(self, name: str, args: dict[str, Any]) -> bool:
        """A copy or move with overwrite, onto something that is there: it would be replaced."""
        if self.resolve_name(name) not in {"file_copy", "file_move"} or not isinstance(args, dict):
            return False
        from agent.tools import FileMoveArgs, _safe_file_path

        try:
            call = FileMoveArgs.model_validate(args)  # as the tool reads them: overwrite="false" is not an overwrite
            target = self._in_tool_context(lambda: _safe_file_path(call.dst)) if call.overwrite else None
            return target is not None and target.exists()
        except Exception:
            return bool(args.get("overwrite"))

    def file_change_preview(self, name: str, args: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The change a file tool call would make, for its approval card. A dry run: nothing is written."""
        from agent.lean import file_changes

        name = self.resolve_name(name)
        if name not in file_changes.TRACKED:
            return None
        try:
            return self._in_tool_context(lambda: file_changes.proposed(name, args, str(self.project_root or "")))
        except Exception:
            logger.debug("Proposed file_change for {} failed", name, exc_info=True)
            return None

    def replaced_file(self, name: str, args: dict[str, Any]) -> str:
        """The existing file a move or copy would replace, for its approval card, or ""."""
        from agent.lean import file_changes

        try:
            return self._in_tool_context(
                lambda: file_changes.replaced_file(self.resolve_name(name), args, str(self.project_root or "")))
        except Exception:
            logger.debug("Replaced file for {} failed", name, exc_info=True)
            return ""

    def script_delete(self, name: str, args: dict[str, Any]) -> str:
        """What a command's card says when it runs a saved file that deletes files, or "". Nothing is run."""
        from agent.lean import script_deletes, terminal

        name = self.resolve_name(name)
        if name not in {"terminal", "terminal_run", "process_start"} or not isinstance(args, dict):
            return ""
        root = str(self.project_root or "")
        try:
            folder, _error = self._in_tool_context(lambda: terminal.working_folder(root, args.get("cwd")))
            return script_deletes.found(str(args.get("command") or args.get("cmd") or ""), folder,
                                        lambda path: terminal.to_host_path(path, root), terminal._WORKSPACE_DESTRUCTIVE) if folder else ""
        except Exception:
            # A check that fails must not pass for a check that found nothing.
            logger.warning("Could not check the files a command runs", exc_info=True)
            return "the files this command runs couldn't be checked, and could delete or overwrite files"

    def leads_to(self, name: str, args: dict[str, Any], path: str) -> bool:
        """Whether this file call still acts on ``path``, the one its card shows: a link can be pointed elsewhere."""
        from agent.lean import file_changes

        try:
            return str(self._in_tool_context(lambda: file_changes.call_path(self.resolve_name(name), args))) == path
        except Exception:
            return False

    def _unavailable(self, name: str) -> ToolResult:
        """A call to a tool this turn doesn't have: the owner's setting (refused) or a name that doesn't exist (skipped)."""
        from agent.lean import capabilities
        from agent.tool_registry import ToolRegistry

        entry, now = self.entries.get(name), ToolRegistry.get(name)
        if entry is not None and now is not None and now is not entry and now.origin == "mcp":
            # Its server stopped, or came back, since this turn began: a fault, not a setting or an unknown name.
            why = ("its server was started again; the tool can be used from the user's next message" if now.available
                   else f"its server isn't running. {now.unavailable_reason}")
            return ToolResult(False, f"Error: {name} didn't run: {why}", 0)
        message = capabilities.unavailable_message(name, self)
        return ToolResult(False, message, 0, outcome="skipped" if "unknown tool" in message[:40] else "refused")

    def _observe(self, name: str, args: dict[str, Any], result: ToolResult) -> ToolResult:
        """Record what the call actually changed (agent/lean/evidence.py), and catch success that isn't there."""
        from agent.lean import evidence

        if not (result.ok or name in evidence.TERMINAL_TOOLS) or result.outcome != ("ok" if result.ok else "failed"):
            return result
        from agent.tools import _tool_execution_context

        token = _tool_execution_context.set(self.tool_context())
        try:
            effects, problem = evidence.observe(name, args, result.output, result.meta)
        except Exception:
            logger.debug("Observing {}'s effects failed", name, exc_info=True)
            return result
        finally:
            _tool_execution_context.reset(token)
        result.effects.extend(effects)
        if problem:
            result.ok, result.outcome = False, "failed"
            result.output = (result.output or "").rstrip() + f"\n\n[EchoSpeak: {problem}. Don't report it as done.]"
        result.outcome = evidence.outcome_for(result.ok, result.outcome, result.effects)
        return result

    def _run(self, name: str, args: dict[str, Any]) -> ToolResult:
        started = time.perf_counter()
        if name in self.deferred:  # called by name: keep its schema from now on
            self.deferred.discard(name)
            self.schema_version += 1
        if name in self.native and not native_permitted(name):
            # Switched off after this turn started.
            return self._unavailable(name)
        if name in self.native:
            from agent.tools import _tool_execution_context

            context = self.tool_context()

            def invoke_native():
                token = _tool_execution_context.set(context)
                try:
                    return self.native[name].func(args)
                finally:
                    _tool_execution_context.reset(token)

            widgets: list[dict[str, Any]] = []
            uncertain = False
            try:
                raw, widgets = contextvars.copy_context().run(collect_widgets, invoke_native)
                if isinstance(raw, ToolResult):
                    raw.duration_ms = int((time.perf_counter() - started) * 1000)
                    # The system prompt already explains ready controls; repeat only what is missing.
                    if raw.ok and raw.observations and not self.computer_ready() and (note := self.computer_context()):
                        raw.output += "\n\n" + note
                    raw.output = redact_secrets(raw.output)
                    from agent.lean.widgets import normalize
                    raw.widgets = redact_payload([clean for w in raw.widgets if (clean := normalize(w)) is not None])
                    return raw
                output = str(raw or "")
                ok = not looks_failed(output)
            except Exception as exc:
                logger.warning("Lean native tool {} failed: {}", name, exc)
                output, ok = f"Error: {exc}", False
                uncertain = uncertain_after(exc)
            return ToolResult(ok, redact_secrets(output), int((time.perf_counter() - started) * 1000),
                              redact_payload(widgets) if ok else [], uncertain=uncertain or bool(_EFFECT_UNKNOWN.match(output)),
                              outside=bool(context.get("brought_outside_text")))
        if name == "web_search" and name in self.entries:
            return self._search_and_read(args)
        return self._run_entry(name, args)

    def _search_and_read(self, args: dict[str, Any]) -> ToolResult:
        """web_search, then read the best results, recovering when a page can't answer.

        - A URL in the query is read directly (source-aware: GitHub, PyPI, … through their
          APIs), not replaced by a generic search for its words.
        - Results arrive ranked (agent/search_rank.py). Off-topic results aren't opened.
        - Each page is graded (agent/source_router.py). A failed, blocked, JavaScript-only,
          sign-in or off-topic page is skipped and the next candidate is read instead, so
          the requested number of usable pages is reached when it exists.
        Snippets are leads; pages read here are inspected evidence, kept in the research notebook.
        """
        from agent import search_rank
        from agent.lean import progress, steps

        started = time.perf_counter()
        args = dict(args)
        raw_read = args.pop("read", None)
        query = str(args.get("query") or args.get("q") or "")
        try:
            read = steps.default_reads(query) if raw_read in (None, "") else int(raw_read)
        except (TypeError, ValueError):
            read = 0
        can_read = "safe_web_fetch" in self.entries
        read = max(0, min(3, read)) if can_read else 0
        given = search_rank.urls_in(query) if can_read else []
        pages: list[str] = []
        skipped: list[str] = []
        widgets: list[dict[str, Any]] = []

        def open_page(url: str) -> bool:
            progress.report(f"Reading {steps.short_url(url)}")
            page = self._run_entry("safe_web_fetch", {"url": url, "objective": query, "max_text_chars": 3500})
            # The specific reason (timeout, blocked, sign-in, off-topic) beats a generic "couldn't be read".
            reason = steps.page_problem(page.output) or ("" if page.ok else "couldn't be read")
            if reason:
                skipped.append(f"- {url}: {reason}")
                return False
            pages.append(f"### {url}\n{page.output.strip()}")
            widgets.extend(page.widgets)
            return True

        for url in given[:3]:
            open_page(url)
        rest = search_rank.urls_in(query) and re.sub(r"https?://\S+", " ", query).strip(" ?")
        if given and (not rest or len(rest.split()) < 2):
            # The question was the URL: what it says is the answer, no generic search needed.
            result = ToolResult(True, "", 0, widgets=widgets)
            result.output = (f"Read the address given directly instead of searching.\n\n## Pages read (inspected, not just snippets)\n\n"
                             + "\n\n".join(pages) if pages else "The address given couldn't be read:\n" + "\n".join(skipped))
            result.ok = bool(pages)
            result.meta = {"results": 0, "pages": len(pages), "skipped": len(skipped), "direct": len(given)}
            result.duration_ms = int((time.perf_counter() - started) * 1000)
            return result

        progress.report(f"Searching for “{query[:70]}”")
        result = self._run_entry("web_search", args)
        blocks = steps.result_blocks(result.output) if result.ok else []
        result.meta = {"results": len(blocks)}
        widgets = list(result.widgets) + widgets
        wanted = read
        if blocks and wanted:
            candidates = [url for url, text in blocks if search_rank.coverage(query, text) > 0 and url not in given]
            progress.report(f"{len(blocks)} results · reading the best {min(wanted, len(candidates))}")
            reads = 0
            for url in candidates[:wanted + 2]:  # two spares, for pages that fail or don't answer
                if reads >= wanted:
                    break
                reads += open_page(url)
            off_topic = len(blocks) - len(candidates)
            if off_topic:
                skipped.append(f"- {off_topic} result(s) didn't mention the question's terms and weren't opened")
        result.meta.update({"pages": len(pages), "skipped": len(skipped), "direct": len(given)})
        if pages:
            result.output += ("\n\n## Pages read (inspected, not just snippets)\n\n" + "\n\n".join(pages))
        if skipped:
            result.output += "\n\n## Not used\n" + "\n".join(skipped)
        if wanted and not pages and blocks:
            result.output += ("\n\nNone of the results could be read as evidence. Try a more specific query, "
                              "a source you know is authoritative (safe_web_fetch), or say what you couldn't confirm.")
        result.widgets = widgets
        result.duration_ms = int((time.perf_counter() - started) * 1000)
        return result

    def _run_entry(self, name: str, args: dict[str, Any]) -> ToolResult:
        """Run a registry tool (agent/tools.py) with this toolbox's context."""
        started = time.perf_counter()
        entry = self.entries.get(name)
        if entry is None or not self._entry_in_scope(name, entry):
            return self._unavailable(name)

        from agent.tools import _tool_execution_context, strip_echo_file_wrapper

        def invoke() -> str:
            token = _tool_execution_context.set(self.tool_context())
            try:
                func = entry.func
                if hasattr(func, "invoke"):
                    return func.invoke(args)
                return func(**args)
            finally:
                _tool_execution_context.reset(token)

        widgets: list[dict[str, Any]] = []
        visual: list[dict[str, str]] = []
        uncertain = own_words = False
        try:
            raw, widgets = contextvars.copy_context().run(collect_widgets, invoke)
            if str(getattr(entry, "origin", "")) == "mcp":
                from agent.lean import observations
                raw, images = observations.mcp_images(raw, self.session_id, name)
                widgets.extend({"type": "observation", "data": observations.public(item)} for item in images)
                visual = [observations.reference(item) for item in images]
            output = raw if isinstance(raw, str) else json.dumps(raw, default=str, ensure_ascii=False)
            ok = not looks_failed(output) and not (isinstance(raw, dict) and raw.get("isError"))
            uncertain = bool(_EFFECT_UNKNOWN.match(output))
            if ok and str(getattr(entry, "origin", "")) == "mcp":
                ok, uncertain, output = _mcp_outcome(raw, output)
            if ok and str(getattr(entry, "origin", "")) == "mcp":
                from agent import mcp_apps
                view = mcp_apps.for_result(self.session_id, name, args, raw)  # the server's interactive view, if any
                if view is not None:
                    widgets.append(view)
        except Exception as exc:
            message = str(exc)
            if "validation error" in message.lower():
                message = f"Invalid arguments for {name}: {message[:600]}"
                # The call's own arguments were refused; a validation error from inside the tool could quote a page.
                schema = getattr(entry.func, "args_schema", None)
                own_words = schema is not None and getattr(exc, "title", "") == schema.__name__
            output, ok = f"Error: {message}", False
            uncertain = uncertain_after(exc)
            logger.warning("Lean tool {} failed: {}", name, exc)
        try:
            from agent.tool_registry import ToolUsageStats

            ToolUsageStats.record_call(name)
            if not ok:
                ToolUsageStats.record_error(name)
        except Exception:
            pass
        if "<<<ECHO_FILE" in output:
            try:
                first_line = output.split("\n", 1)[0]
                body = strip_echo_file_wrapper(output)
                output = f"{first_line}\n{body}" if not first_line.startswith("<<<") else body
            except Exception:
                pass
        return ToolResult(ok, redact_secrets(output), int((time.perf_counter() - started) * 1000),
                          redact_payload(widgets) if ok else [], observations=visual if ok else [], uncertain=uncertain,
                          own_words=own_words)


def describe_call(name: str, args: dict[str, Any]) -> str:
    """One readable line for the chat timeline and approval cards. It never raises: the line is only a label, and
    the run calls it before and after every tool and on every approval, so a model's odd arguments failing here
    failed the whole turn (a malformed URL, as "Invalid IPv6 URL", five turns in a row on 19 December 2026)."""
    try:
        return _describe_call(name, args if isinstance(args, dict) else {})
    except Exception:
        logger.debug("Tool label failed for {}", name, exc_info=True)
        return str(name)


def _describe_call(name: str, args: dict[str, Any]) -> str:
    pick = lambda *keys: next((str(args[k]) for k in keys if args.get(k)), "")  # noqa: E731
    if name == "ask_user":
        return f"Asking you: {pick('question')[:90]}"
    if name == "task_list":
        return "Planning the steps" if any(args.get(k) for k in ("tasks", "todos", "plan", "steps")) else "Checklist"
    if name == "web_search":
        return f"Searching “{pick('query', 'q')}”"
    if name == "stock_history":
        symbols = args.get("symbols") or args.get("symbol") or ""
        return f"Stock prices for {', '.join(map(str, symbols)) if isinstance(symbols, list) else symbols}"
    if name == "product_search":
        return f"Shopping for “{pick('query')}”"
    if name == "video_search":
        return f"Finding videos of “{pick('query')}”"
    if name == "image_search":
        return f"Finding pictures of “{pick('query')}”"
    if name in {"create_artifact", "update_artifact"}:
        return f"{'Creating' if name == 'create_artifact' else 'Updating'} {pick('title', 'artifact_id') or 'artifact'}"
    if name == "board":
        verb = {"post": "Posting on the board", "read": "Reading a board post", "answer": "Answering a board post", "close": "Closing a board post"}
        return f"{verb.get(pick('action'), 'Looking at the board')}: {pick('title', 'id')}".rstrip(": ")
    if name == "safe_web_fetch":
        from agent.lean.steps import short_url

        return f"Reading {short_url(pick('url', 'link'))}"
    if name == "calculate":
        return f"Calculating {pick('expression', 'expr', 'query')[:80]}".rstrip()
    if name in {"file_read", "file_list"}:
        return f"{'Reading' if name == 'file_read' else 'Listing'} {pick('path') or '.'}"
    if name == "file_write":
        return f"Writing {pick('path')}"
    if name == "file_delete":
        return f"Deleting {pick('path')}"
    if name in {"file_move", "file_copy"}:
        return f"{'Moving' if name == 'file_move' else 'Copying'} {pick('src', 'source', 'path')} → {pick('dst', 'destination')}"
    if name == "file_mkdir":
        return f"Creating folder {pick('path')}"
    if name in {"terminal_run", "terminal"}:
        return f"Running `{pick('command')[:160]}`"
    if name == "file_edit":
        return f"Editing {Path(pick('path')).name or pick('path')}"
    if name == "file_search":
        return f"Searching code for “{pick('pattern', 'query')[:80]}”"
    if name == "file_find":
        return f"Finding files {pick('pattern', 'glob')}"
    if name == "process_start":
        return f"Starting `{pick('command')[:140]}` in the background"
    if name == "process_output":
        return f"Checking process {pick('process_id', 'id')}"
    if name == "process_stop":
        return f"Stopping process {pick('process_id', 'id')}"
    if name == "memory_save":
        return "Saving to memory"
    if name == "memory_search":
        return f"Recalling “{pick('query')}”"
    if name == "document_search":
        return f"Searching your documents for “{pick('query')}”"
    if name == "soul_update":
        from agent.lean.soul import describe

        return describe(args)
    if name == "delegate_to_agent":
        return f"Asking {pick('agent')} for help"
    preview = ", ".join(f"{k}={str(v)[:40]}" for k, v in list(args.items())[:3])
    return f"{name}({preview})" if preview else name


# The argument that names what a call acted on. Kept on the timeline so finished
# work can be graded afterwards (agent/learning): which file was written, which
# command ran, what was searched. File contents and message bodies never are.
_TARGET_KEYS = ("path", "file", "src", "source", "command", "query", "q", "url", "pattern", "glob")


def call_target(args: dict[str, Any], limit: int = 300) -> str:
    """'src/app.py', 'pytest -q', 'a.txt -> b.txt'; stored credentials redacted."""
    from agent.lean.policy import redact_secrets

    pick = lambda keys: next((str(args[k]) for k in keys if isinstance(args.get(k), str) and args[k].strip()), "")  # noqa: E731
    first, dest = pick(_TARGET_KEYS), pick(("dst", "destination"))
    text = f"{first} -> {dest}" if first and dest and dest != first else (first or dest)
    return redact_secrets(" ".join(text.split()))[:limit]


def safe_args_preview(args: dict[str, Any], limit: int = 600) -> dict[str, Any]:
    preview: dict[str, Any] = {}
    for key, value in list(args.items())[:12]:
        text = value if isinstance(value, (int, float, bool)) or value is None else str(value)
        if isinstance(text, str) and len(text) > limit:
            text = text[:limit] + f"… ({len(str(value))} chars)"
        preview[key] = text
    return preview


def project_root_for_session(session_id: str) -> str:
    try:
        from agent.state import get_state_store
        from agent.projects import get_project_manager

        state = get_state_store().get_thread_state(session_id)
        project_id = str(state.active_project_id or "")
        if not project_id:
            return ""
        project = get_project_manager().get_project(project_id)
        root = str(getattr(project, "workspace_root", "") or getattr(project, "git_root", "") or "")
        return root if root and Path(root).exists() else ""
    except Exception:
        return ""
