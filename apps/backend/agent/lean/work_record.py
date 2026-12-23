"""What a turn did to the project, for the turns after it, and requests that only ask to carry on.

The history a turn sees holds earlier replies only, never their tool calls (runtime._history). That is right for
a conversation, but a reply often says little about the work: in the owner's GTA-clone session (19 November 2026)
one turn wrote a Python package (src/core/engine.py, src/vehicle/car.py, src/game/player.py) and ended on "Great!
Now let me continue building out the map system…". The owner said "why stopped? and continue", and the next turn,
knowing nothing of those files, started a JavaScript game beside them. It also never said why it had stopped: the
request itself, "why stopped? and continue", had become the work's objective.

``turn_line`` is a short, deterministic record of a turn's changes and of how it ended, built from the state
store's tool runs. It's attached to that turn's reply in the history (so it stays byte-identical turn after turn and
the model server's cached prefix survives). ``is_continuation`` recognises a request that only asks to carry on.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# Tools that change files, and the verb for each in the record.
_FILE_VERBS = {
    "file_write": "wrote", "file_edit": "edited", "file_delete": "deleted", "file_move": "moved",
    "file_copy": "copied", "file_mkdir": "made folder", "artifact_write": "wrote", "checkpoint_undo": "undid changes to",
}
_TERMINALS = {"terminal", "terminal_run", "process_start"}
# How a turn stopped before its work was done, in the words the next turn (and the user) need.
_UNFINISHED = {
    "max_steps": "it reached its step limit before finishing",
    "budget": "it reached its work budget (tokens or time) before finishing",
    "no_answer": "it ended without a final answer, in the middle of the work",
    "cancelled": "it was stopped",
    "stopped": "it was stopped",
    "context": "the conversation outgrew the model's context window",
    "repeat_reads": "it kept re-reading the same unchanged lines instead of making progress",
    "stuck": "it was going in circles: its last steps repeated what was already known",
    "cloud_limit": "it stopped to save the owner's paid-model tokens",
    "held": "the project was held by an earlier action whose outcome nobody had recorded",
}

# A request that only asks to carry on, possibly asking why it stopped. Short, and nothing else in it.
_CONTINUE = re.compile(
    r"""(?ix)^\W*
    (?:(?:ok(?:ay)?|yes|yeah|yep|sure|alright|now|so|and|then|please|pls|plz)\b[\s,!.]*)*
    (?:
        (?:please\s+)?(?:continue(?:\s+(?:from\s+)?where\s+you\s+(?:left\s+off|stopped))?|keep\s+going|keep\s+at\s+it|carry\s+on|go\s+on|resume|proceed|
           finish(?:\s+(?:it|up|that|the\s+job|the\s+work))?|go\s+ahead|pick\s+(?:it\s+)?up\s+where\s+you\s+left\s+off)
      | why\s+(?:did\s+|have\s+|has\s+)?(?:you\s+|u\s+|it\s+|echo\s+)?(?:stop|stopped|quit)
      | you\s+stopped
    )
    (?:\b|$)""")
_NOT_ABOUT_WORK = re.compile(r"(?i)\b(?:what|how)\s+does\s+continue\b|\bcontinue\s+(?:the\s+)?(?:conversation|chat|talking)\b")


# Who it is said to: the Continue button sends "@Plant Doctor continue where you left off."
_SAID_TO = re.compile(r"^@\S+(?:\s+(?!(?i:continue|keep|carry|go|resume|proceed|finish|pick|why|please|ok)\b)[A-Z(]\S*){0,3}\s+")
_REFUSED = re.compile(r"(?i)\b(?:no|not|never|don['’]?t|stop)\b")


def is_continuation(text: str) -> bool:
    """True for "continue", "keep going!", "why stopped? and continue": a request to carry on the last work."""
    request = " ".join(str(text or "").split())
    said_to = _SAID_TO.match(request)
    if said_to and not _REFUSED.search(said_to.group()):
        request = request[said_to.end():]
    if not request or len(request) > 80 or _NOT_ABOUT_WORK.search(request):
        return False
    remaining = request
    while match := _CONTINUE.match(remaining):
        remaining = remaining[match.end():].strip(" .,!?")
        if not remaining:
            return True
    return False


def _show(path: str, root: str) -> str:
    raw = str(path or "").strip()
    if not raw or not root:
        return raw
    try:
        return str(Path(raw).relative_to(Path(root)))
    except ValueError:
        return raw


def _command(text: str) -> str:
    first = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    return first if len(first) <= 90 else first[:87] + "…"


def _ok(run: dict[str, Any]) -> bool:
    outcome = run.get("outcome") or {}
    if isinstance(outcome, dict) and "success" in outcome:
        return bool(outcome.get("success"))
    return str(run.get("status") or "") in {"complete", "completed", "success"}


def stop_reason(turn: dict[str, Any]) -> str:
    """The turn's stop reason, from the chat run or its last reply ('' if neither says)."""
    execution = turn.get("execution") or {}
    chat_run = ((execution.get("metadata") or {}).get("chat_run") or {}) if isinstance(execution, dict) else {}
    reason = str(chat_run.get("stop_reason") or "")
    if not reason:
        for message in reversed(turn.get("messages") or []):
            if message.get("role") == "assistant" and message.get("stop_reason"):
                reason = str(message["stop_reason"])
                break
    return reason


def unfinished(turn: dict[str, Any]) -> str:
    """Why the turn stopped before its work was done, or '' when it finished (or there was no work)."""
    reason = _UNFINISHED.get(stop_reason(turn), "")
    if reason:
        return reason
    if str(turn.get("status") or "") == "failed" or turn.get("success") is False:
        error = " ".join(str(turn.get("error") or (turn.get("execution") or {}).get("error") or "").split())
        return f"it failed: {error[:160]}" if error else "it failed before finishing"
    return ""


def changes(turn: dict[str, Any], root: str = "") -> tuple[list[str], list[str]]:
    """('wrote a.py', …) and the commands that changed things, from a turn's successful tool runs."""
    from agent.learning.episodes import command_kind

    done: list[str] = []
    commands: list[str] = []
    for run in turn.get("tool_runs") or []:
        name = str(run.get("tool_name") or run.get("name") or "")
        if not _ok(run):
            continue
        args = run.get("canonical_arguments") or {}
        if name in _FILE_VERBS:
            path = _show(str(args.get("path") or args.get("filename") or args.get("src") or ""), root)
            if path:
                entry = f"{_FILE_VERBS[name]} {path}"
                if args.get("dst"):
                    entry += f" → {_show(str(args['dst']), root)}"
                if entry not in done:
                    done.append(entry)
        elif name in _TERMINALS:
            command = str(args.get("command") or args.get("cmd") or "")
            if command and command_kind(command) == "change":
                shown = _command(command)
                if shown and shown not in commands:
                    commands.append(shown)
    return done, commands


def turn_line(turn: dict[str, Any], root: str = "") -> str:
    """'[EchoSpeak's record of this turn: wrote …; ran `…`; it ended …]', or '' when there's nothing to record."""
    done, commands = changes(turn, root)
    ended = unfinished(turn)
    if not done and not commands and (not ended or stop_reason(turn) == "max_steps"):
        # A look-up that hit its step limit still answered from what it found (chat_run's grace answer): nothing
        # to carry on, and a note under every such answer would only crowd the history.
        return ""
    parts: list[str] = []
    if done:
        # Same verb runs together: "wrote a, b, c; edited d".
        grouped: dict[str, list[str]] = {}
        for entry in done:
            verb, _, rest = entry.partition(" ")
            if verb == "made":  # "made folder x"
                verb, rest = "made folder", rest.removeprefix("folder ")
            elif verb == "undid":
                verb, rest = "undid changes to", rest.removeprefix("changes to ")
            grouped.setdefault(verb, []).append(rest)
        for verb, paths in grouped.items():
            shown = paths[:10] + ([f"+{len(paths) - 10} more"] if len(paths) > 10 else [])
            parts.append(f"{verb} {', '.join(shown)}")
    if commands:
        parts.append("ran " + ", ".join(f"`{c}`" for c in commands[:3]) + (" and more" if len(commands) > 3 else ""))
    if ended:
        parts.append(ended)
    elif done or commands:
        parts.append("it finished with the reply above")
    return "[EchoSpeak's record of this turn: " + "; ".join(parts)[:900] + "]"


def objective_of(turns: list[dict[str, Any]]) -> str:
    """The request a run of "continue" turns goes back to: the newest one that wasn't itself a continuation."""
    for turn in reversed(turns[-6:]):
        query = str((turn.get("execution") or {}).get("query") or "")
        if not query:
            query = next((str(m.get("text") or "") for m in turn.get("messages") or [] if m.get("role") == "user"), "")
        if query and not is_continuation(query):
            return query.strip()
    return ""


def read_authority(turn: dict[str, Any]) -> str:
    """The read authority the turn recorded (agent/lean/runtime.py _read_authority); "" for older turns."""
    metadata = (turn.get("execution") or {}).get("metadata") or {}
    return str(metadata.get("read_authority") or "") if isinstance(metadata, dict) else ""


def carried_ranges(turn: dict[str, Any], root: str, project_id: str) -> list[tuple[Path, int, int]]:
    """(file, first, last) line ranges the turn displayed with file_read or a plain terminal read, newest first,
    merged per file; only files inside the project that aren't secrets (#248: a "continue" turn re-opened them)."""
    from agent.lean import downloads, file_access, quarantine, read_ledger, read_outline
    from agent.lean.secret_files import is_secret_path

    base = Path(root)
    if not base.is_absolute():
        return []
    # A document the quarantined reader covers (LEAN_QUARANTINE_FILES) is never re-read into the next prompt: that note
    # is EchoSpeak's own words and the next turn isn't marked, so its raw text would arrive unscreened (review of
    # 19c4ed7). carried_reads still names its line ranges, without content.
    screened = quarantine.files_on()
    found: dict[Path, list[tuple[int, int]]] = {}
    for run in reversed(turn.get("tool_runs") or []):
        if not _ok(run):
            continue
        recorded_project = run.get("project_id") or (turn.get("execution") or {}).get("project_id")
        if recorded_project and recorded_project != project_id:
            continue
        args = run.get("canonical_arguments") or {}
        output = str((run.get("outcome") or {}).get("output") or "")
        name = run.get("tool_name")
        if name == "file_read":
            parsed = read_outline.parse(output)
            if not parsed:
                continue
            target, first, last = Path(parsed[0]), parsed[2][0][0], parsed[2][-1][0]
        elif name in ("terminal", "terminal_run"):
            got = read_ledger.terminal_read(str(args.get("command") or ""))
            header = re.match(r"^\[ok · .* · (?P<cwd>/[^\]]*)\]", output)
            if got is None or header is None:
                continue
            target = Path(got[1]) if Path(got[1]).is_absolute() else Path(header.group("cwd")) / got[1]
            first, last = got[2], got[3]
            if first < 0:
                first, last = 0, 0  # "the end of the file": resolved below
        else:
            continue
        try:
            target = target.resolve()
        except (OSError, RuntimeError):
            continue
        if (not target.is_relative_to(base.resolve()) or is_secret_path(str(target)) or not target.is_file()
                or file_access.sensitive(target, [base]) or (screened and quarantine.is_document(str(target)))
                or downloads.holds(target, base)):   # outside text too, when the project is a folder above Downloads
            continue
        found.setdefault(target, []).append((first, last))
    out: list[tuple[Path, int, int]] = []
    for target, ranges in found.items():
        merged: list[tuple[int, int]] = []
        for first, last in sorted(ranges):
            last = last or 10 ** 9
            first = first or 1
            if merged and first <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], last))
            else:
                merged.append((first, last))
        out += [(target, a, b) for a, b in merged]
    return out


def carried_reads(turn: dict[str, Any], root: str, project_id: str) -> str:
    """Describe historical line coverage without opening files or importing their contents."""
    from agent.lean import read_outline
    from agent.lean.secret_files import is_secret_path

    base = Path(root)
    if not base.is_absolute():
        return ""
    entries = []
    for run in reversed(turn.get("tool_runs") or []):
        if run.get("tool_name") != "file_read" or not _ok(run):
            continue
        recorded_project = run.get("project_id") or (turn.get("execution") or {}).get("project_id")
        if recorded_project and recorded_project != project_id:
            continue
        args = run.get("canonical_arguments") or {}
        requested = Path(str(args.get("path") or args.get("file") or ""))
        parsed = read_outline.parse(str((run.get("outcome") or {}).get("output") or "")[:4000])
        if not parsed:
            continue
        path, total, numbered = parsed
        observed = Path(path)
        if observed != base / requested or not observed.is_relative_to(base):
            continue
        relative = observed.relative_to(base)
        if ".." in relative.parts or is_secret_path(path) or not re.fullmatch(r"[\w ./+-]{1,160}", str(relative)):
            continue
        first, last = numbered[0][0], numbered[-1][0]
        if not 1 <= first <= last <= total or last - first + 1 != len(numbered):
            continue
        entry = f"- {relative} (lines {first}-{last} of {total})"
        if entry not in entries:
            entries.append(entry)
        if len(entries) == 8:
            break
    return "\n".join(entries)
