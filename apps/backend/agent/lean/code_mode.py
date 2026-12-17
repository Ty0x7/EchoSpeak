"""Echo Code's native environment: the selected model as a coding assistant, in the shared Lean harness.

Chat, Code and Agents share one runtime (agent/lean/runtime.py), loop, toolbox, verification ledger,
approvals and learning. They differ in who answers and what they're for:

- **Chat** (agent/lean/chat_mode.py): the model itself, for conversation and research.
- **Code** (here): the model itself, for software engineering in the session's project. It has no
  agent identity, roster, team, delegation, soul or agent-work tools. It gets an engineering
  workflow, the project and git context, file, terminal and docs tools, and the 11.11.5
  verification ledger, which measures checks and states completion.
- **Agents**: Echo and the other persistent agents, with identities, teams, routines and work.

External harnesses (Codex, Claude Code, ACP) run in Echo Code too, through agent/echo_code.py; they
never pass through here. Native Code uses the selected configured local or API endpoint;
external coding subscriptions retain their own harness, authentication and session ownership.
"""
from __future__ import annotations

from typing import Any

from agent.lean.toolbox import BUILDER_FOCUS

IDENTITY = (
    "You are {model}, working as a coding assistant in Echo Code, EchoSpeak's coding environment. "
    "You're the model the user picked, not one of EchoSpeak's agents: no persona, no team. "
    "You work in the user's project on this computer with file, terminal and search tools."
)

# One assistant (agent/environments.py): Echo does the engineering, in whichever conversation has the project.
IDENTITY_UNIFIED = (
    "You are Echo, the user's personal AI assistant in EchoSpeak, running on {model}. This conversation has a "
    "trusted project folder attached: besides answering, researching and remembering, you work in it as its "
    "engineer, with file and terminal tools. The project is context, not the subject of every message: a greeting "
    "or a question about the news, sports, the weather or EchoSpeak gets a normal answer, without touching the project."
)

RULES_HEADING = "## How you work in Echo Code"
# One assistant: the same workflow, named for when it applies.
RULES_HEADING_UNIFIED = ("## When the request is work in the project\n"
                         "Use this workflow for engineering requests. For anything else, answer directly; don't inspect the "
                         "project to answer an unrelated question.")

RULES = """## How you work in Echo Code
Understand the request → inspect the project → plan when it's not trivial → edit files → run commands → verify → adapt → report.
- Locate things with file_search / file_find; don't guess paths. Follow the code's existing style.
- To change a file, search for the function or a keyword first, read about 40 lines around the hit, then edit that snippet. Never page through a whole file to find one thing.
- Make precise edits with file_edit; use file_write for new files. Never leave placeholders or stubs.
- Run tests, builds, linters and the program itself with the terminal, preferring the project's own commands.
- A command that ran is not a task that's done. After your last change, verify with the check that matters (the failing test, the build, the type checker). For a substantial change, call set_objective first with the acceptance criteria and the check.
- When a check fails, read the actual error and fix the cause. Don't edit tests to make them pass unless the user asked for test changes; don't repeat the same fix.
- To show what you built (a page, a game, an app), call open_application with target set to its full path or URL (pages that load modules or fetch files need a local server first). For a game or a user interface, passing tests and a clean start don't show it works: open it, take_screenshot of its window (window_title) and look: a blank canvas, an error page or missing parts means it isn't done. Report what the screenshot showed.
- Keep changes scoped to what was asked. Mention anything else you noticed instead of fixing it unasked.
- Git: inspect with git status / git diff. Don't commit, push, rebase or discard changes unless the user asks.
- Finish with a short report: what changed (files), how it was verified (commands and results), and anything not verified or left to do. Use code fences for code and commands; no charts or cards."""

# What native Code works with: files, terminal, the web for docs, memory, skills, and reading images
# (a screenshot of an error). Not live-data cards, shopping, media generation, reminders or desktop control.
CODE_TOOLSETS = ["core", "web", "terminal", "vision", "memory", "skills"]
_NOT_IN_CODE = {
    "set_reminder", "list_reminders", "cancel_reminder", "create_media", "creation_status", "create_artifact",
    "update_artifact", "save_project_image", "spawn_workers", "computer_action",
    "product_search", "video_search", "image_search", "stock_history", "weather_live", "sports_live",
}
# Small local models see these up front; the rest load through find_tools (agent/lean/toolbox.py focus). Card H1
# (context-space-1215): web, live data, calculate and memory_search wait too, unless the request asks for them
# (toolbox.REQUEST_TOOLS): a coding turn paid about 800 tokens a call for them. project_status (the terminal shows the
# same) and checkpoint_undo (rare, and asked for by name) wait as well, and so do process_output / process_stop until a
# background process exists (Toolbox.run lists them when the terminal starts one; runtime when one is already running).
# file_list too: the prompt lists the project's top level and file_find / file_search find the rest.
CODE_FOCUS = ((BUILDER_FOCUS - {"project_status", "checkpoint_undo", "process_output", "process_stop", "file_list"})
              | {"set_objective"})
# read_output waits too (card H1b): it is listed the moment a long result is saved behind an out-… handle
# (LeanTurn._list_read_output), and the saved result's own line names it, so nothing can need it before then.

# One assistant (docs/research/agent-first.md): attaching a project adds engineering tools to Echo; it
# doesn't take the conversation ones away. Before, a trusted project swapped Echo for the Code profile,
# and "when do the Oilers play next?" was answered without sports_live, by eight web calls, with no
# evidence ledger and no citation review (conversation audit, 16 November 2026).
CONVERSATION_TOOLS = frozenset({
    "set_reminder", "list_reminders", "cancel_reminder", "create_media", "creation_status", "create_artifact",
    "update_artifact", "product_search", "video_search", "image_search", "stock_history", "weather_live", "sports_live",
})
# Still not offered beside a project: research workers, the desktop and the screen, and the real browser.
_NOT_BESIDE_A_PROJECT = (_NOT_IN_CODE - CONVERSATION_TOOLS) | {"browse_task"}
# memory_save is offered only when the request asks to remember or to correct a saved fact; then it is listed.
UNIFIED_FOCUS = CODE_FOCUS | {"memory_save"}


def _unified() -> bool:
    from agent import environments

    return environments.unified()


def toolsets() -> list[str]:
    return CODE_TOOLSETS + ["live"] if _unified() else list(CODE_TOOLSETS)


def focus() -> set[str]:
    return set(UNIFIED_FOCUS if _unified() else CODE_FOCUS)


def rules() -> str:
    if not _unified():
        return RULES
    return RULES.replace(RULES_HEADING, RULES_HEADING_UNIFIED, 1).replace(
        "; no charts or cards.", ".")


def identity(model: str) -> str:
    from agent import environments

    return (IDENTITY_UNIFIED if environments.unified() else IDENTITY).format(model=model or "a coding model")


def restrict(toolbox: Any) -> None:
    """Code's tool boundary, in trusted code: what isn't for engineering is never offered."""
    out = _NOT_BESIDE_A_PROJECT if _unified() else _NOT_IN_CODE
    toolbox.entries = {name: entry for name, entry in toolbox.entries.items() if name not in out}
    toolbox.native = {name: tool for name, tool in toolbox.native.items() if name not in out}
    toolbox.deferred -= out
    # Never offered beside a project, whatever the settings: the capability report must not call them "turned off in
    # Settings" (card H1 found "A real browser ...: turned off in Settings › Permissions" in every project prompt).
    toolbox.requested = set(getattr(toolbox, "requested", set()) or set()) - out
