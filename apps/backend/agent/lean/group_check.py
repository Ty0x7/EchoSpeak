"""Work-together groups: a second agent looks at what was changed before the group says it is done.

Only when the job changed something (a file, an artifact, a command that isn't a look or a test, something sent), and
never the agent who made the last change. The checker's turn has look-only tools plus ``report_check``, which refuses a
verdict until the checker has opened something itself: a file or result, not a teammate's summary. What it finds wrong
becomes a task for whoever made the change (LeanSession._work_together). When nobody else can look, the closing line
says so instead of calling the work checked.
"""
from __future__ import annotations

import re
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Callable, Optional

from agent.lean.evidence import FILE_CHANGE_TOOLS, TERMINAL_TOOLS

if TYPE_CHECKING:
    from agent.lean.personas import AgentPersona
    from agent.lean.toolbox import NativeTool

ARTIFACT_TOOLS = {"create_artifact", "update_artifact"}
# Something outside the project that another person or service sees.
SENT = {
    "email_send", "email_reply", "discord_send_channel", "discord_web_send", "whatsapp_send",
    "calendar_create_event", "calendar_delete_event", "github_create_issue", "github_comment_issue",
    "github_create_pull_request", "notion_create_page", "notion_append_block",
}
CHANGES = FILE_CHANGE_TOOLS | ARTIFACT_TOOLS | SENT | {"self_edit", "self_rollback", "checkpoint_undo", "notepad_write"}
# Tools that show the content itself. A list of names or a web search shows nothing of the work.
LOOKS = {
    "file_read", "file_search", "read_artifact", "read_image", "read_output", "process_output", "self_read", "self_grep",
    "email_search", "email_get_thread", "discord_read_channel",
}
_HARMLESS_REDIRECT = re.compile(r"\d?&?>{1,2}\s*(?:/dev/null|&\d)")
_PAGE = 12_000


def changed(item: dict[str, Any]) -> bool:
    """Whether a finished tool call (a timeline row) changed something."""
    name = str(item.get("name") or "")
    if item.get("status") != "done" or item.get("outcome") == "no_effect":
        return False
    if name in CHANGES:
        return True
    if name not in TERMINAL_TOOLS:
        return False
    from agent.learning.episodes import _MUTATING_CMD
    from agent.lean.loop import _shell_read
    from agent.lean.verification import check_kind

    args = item.get("args") or {}
    command = str(args.get("command") or args.get("cmd") or "")
    if not command:
        return False
    command = _HARMLESS_REDIRECT.sub("", command)
    if _shell_read(command):
        return False
    return bool(_MUTATING_CMD.search(command)) or not check_kind(command)


def subject(item: dict[str, Any]) -> str:
    """The file a change touched, by name ('' when the call doesn't say)."""
    if item.get("name") not in FILE_CHANGE_TOOLS:
        return ""
    args = item.get("args") or {}
    path = str(args.get("dst") or args.get("destination") or args.get("path") or args.get("file_path") or "")
    return PurePath(path.replace("\\", "/")).name


def looked(rows: list[dict[str, Any]], files: set[str]) -> str:
    """What these calls opened of the work itself, in words for the closing line, or '' when they opened none of it.
    When the changed files are known, a file counts only if it is one of those."""
    read: list[str] = []
    other: list[str] = []
    for row in rows:
        name = str(row.get("name") or "")
        if row.get("kind") != "tool" or row.get("status") != "done" or name not in LOOKS:
            continue
        if name in {"file_read", "file_search"}:
            shown = f"{row.get('target') or ''} {row.get('args') or ''} {row.get('output') if name == 'file_search' else ''}"
            hits = [file for file in sorted(files) if file in shown]
            if not files:
                hits = [PurePath(str(row.get("target") or "")).name or "a file"]
            read += hits
        else:
            other.append({"read_artifact": "the artifact", "read_output": "a saved result", "process_output": "a command's output",
                          "read_image": "an image"}.get(name, "the result"))
    read = list(dict.fromkeys(read))
    skipped = len(files - set(read)) if files else 0
    if read and skipped and len(files) > 2:
        read = [f"{len(read)} of the {len(files)} changed files"]
    elif read and skipped:
        read = [f"{read[0]} (not {next(iter(files - set(read)))})"]
    elif len(read) > 3:
        read = [f"{len(read)} files"]
    things = read + list(dict.fromkeys(other))
    if not things:
        return ""
    return "read " + (things[0] if len(things) == 1 else ", ".join(things[:-1]) + " and " + things[-1])


def can_look(persona: "AgentPersona") -> bool:
    toolsets = list(persona.toolsets or [])
    return not toolsets or bool({"core", "all"} & set(toolsets))


def pick(members: list["AgentPersona"], changers: list[str], *, paid: Callable[["AgentPersona"], bool],
         may_speak: Callable[["AgentPersona"], bool]) -> tuple[Optional["AgentPersona"], str]:
    """(checker, why there is none). Rather someone who changed nothing, and rather a local model than a paid one."""
    others = [m for m in members if can_look(m) and m.name != (changers[-1] if changers else "")]
    if not others:
        return None, "nobody else in the group can open files"
    able = [m for m in others if may_speak(m)]
    if not able:
        return None, "the turn limit for paid members was used up"
    return min(able, key=lambda m: (m.name in changers, paid(m))), ""


def brief(checker: str, changers: list[str], work: str, goal: str) -> str:
    made = " and ".join(name for name in changers if name != checker) or "a teammate"
    return (
        f"[System]: {checker}, check the work before the group says it is done. {made} made these changes:\n{work}\n\n"
        f"{goal}\n\n"
        "Open the files or results yourself with your tools and compare them with the goal. Don't go by what anyone "
        "said about them. You can only look, not change anything. Then call report_check: ok true if the goal is met, "
        "or ok false with exactly what is missing or wrong. Extra ideas are not a reason for ok false."
    )


def tools(report: Callable[[bool, str], str], session_id: str) -> list["NativeTool"]:
    """What only a checker's turn gets."""
    from agent.lean import artifacts
    from agent.lean.toolbox import NativeTool

    def report_check(args: dict[str, Any]) -> str:
        summary = str(args.get("summary") or "").strip()
        ok = args.get("ok")
        ok = {"true": True, "yes": True, "false": False, "no": False}.get(str(ok).strip().lower())
        if ok is None or not summary:
            return "Error: give 'ok' (true or false) and 'summary' (what you opened and what you found)."
        return report(ok, summary)

    def read_artifact(args: dict[str, Any]) -> str:
        record = artifacts.get(str(args.get("artifact_id") or "").strip())
        if record is None or record.get("session_id") != session_id:
            ids = ", ".join(f"{row['id']} ({row['title']})" for row in artifacts.list_all(session_id)[:8])
            return f"Error: no such artifact in this chat. There are: {ids or 'none'}."
        content = str(artifacts.version(record).get("content") or "")
        try:
            start = max(0, int(args.get("offset") or 0))
        except (TypeError, ValueError):
            start = 0
        rest = len(content) - start - _PAGE
        return (f"{record['title']} ({record['kind']}, {len(content)} characters)\n{content[start:start + _PAGE]}"
                + (f"\n[{rest} more characters: offset={start + _PAGE}]" if rest > 0 else ""))

    return [
        NativeTool(
            name="report_check",
            description="Give the result of your check, after opening the work yourself. This ends your turn.",
            parameters={"type": "object", "properties": {
                "ok": {"type": "boolean", "description": "true: the goal is met. false: something is missing or wrong."},
                "summary": {"type": "string", "description": "What you opened and what you found, in one or two sentences. "
                                                             "If ok is false: exactly what has to be fixed."},
            }, "required": ["ok", "summary"]},
            func=report_check, ends_turn=True, always=True,
            parallel_safe=True,  # it changes nothing, so a running command elsewhere never holds it back
        ),
        NativeTool(
            name="read_artifact",
            description="Read the current content of an artifact made in this chat.",
            parameters={"type": "object", "properties": {
                "artifact_id": {"type": "string"},
                "offset": {"type": "integer", "description": "Where to continue reading, in characters."},
            }, "required": ["artifact_id"]},
            func=read_artifact, parallel_safe=True, always=True,
        ),
    ]
