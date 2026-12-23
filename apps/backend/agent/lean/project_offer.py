"""Chat without a project, asked for work in a folder: offer to work there (owner decision on #187, 25 November 2026).

The owner's GTA_CLONE session (24 November) ran in a conversation without a project, so unified mode gave it Chat:
no file or terminal tools. Asked to continue developing ~/Work/GTA_CLONE, Echo wrote the code into artifacts and
then said it had integrated it. The owner asked that a coding request reaching Chat without project access be
offered an appropriate project attachment instead.

``use_project_folder`` is that offer. It is offered only to Chat turns in unified mode (the conversation has no
project), and it **always** shows the approval card, in every approval mode: trusting a folder with file and
terminal access is the owner's decision, like a folder grant. Nothing happens unless the owner approves.

On approval the folder is attached as a trusted project. The switch itself happens when the turn ends
(``apply_pending``): the project is activated for the conversation through the same path as the attach API, and
a follow-up turn that continues the request is queued, so the work resumes with file and terminal tools. A turn
can't change its own tools part-way, and a project's scope change (tool root, approvals, preview) shouldn't move
under a running turn.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

NAME = "use_project_folder"
REASON = "this lets Echo change files and run commands in that folder from now on in this conversation"
REASON_NEW = ("this creates the folder, which doesn't exist yet, and lets Echo change files and run commands in it "
              "from now on in this conversation")
_lock = threading.Lock()
_pending: dict[str, dict[str, Any]] = {}

DESCRIPTION = (
    "Ask the owner to let you work in a folder on this computer: it becomes this conversation's trusted project, "
    "with file and terminal tools, and the work continues there automatically. Use it when the user wants code or "
    "files built, fixed or changed in a folder (\"continue development on GTA_CLONE\"), instead of writing the work "
    "into artifacts. Give the folder's full path. A folder that doesn't exist yet is fine: say where it should be "
    "and it is created when the owner approves. The owner approves or declines on a card.")
PARAMETERS = {"type": "object", "properties": {
    "path": {"type": "string", "description": "The folder to work in, e.g. /home/me/Work/GTA_CLONE or ~/Work/GTA_CLONE."},
    "why": {"type": "string", "description": "One short sentence on what you'll do there."},
}, "required": ["path"]}


@dataclass(frozen=True)
class Offer:
    """What a requested folder can be: an existing folder, a new one to create on approval, or neither (problem)."""
    path: Optional[Path] = None
    create: bool = False
    problem: str = ""


def _allowed_instead(name: str) -> Path:
    from agent.lean import file_access

    return file_access.allowed_instead(name)


def offer(raw: str) -> Offer:
    """Decide, before any card is shown, what the folder the model asked for can be.

    A folder that doesn't exist yet is offered for creation when the user could create it themselves: its nearest
    existing parent is a folder they can write to, outside the system's own places and outside credentials and
    other programs' data. Nothing is created here; that happens only after the owner approves the card.
    """
    text = str(raw or "").strip().strip("`\"'")
    if not text:
        return Offer(problem="Give the folder's full path.")
    path = Path(os.path.expanduser(text))
    if not path.is_absolute():
        return Offer(problem=f"Give the full path of {text!r} (for example ~/Work/{text}), after checking where it is.")
    from agent.lean import file_access

    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError):
        return Offer(problem=f"{text} isn't a usable path.")
    exists = resolved.exists()
    if exists and not resolved.is_dir():
        return Offer(problem=f"{text} is a file, not a folder.")
    why = file_access.sensitive(resolved)
    if why or resolved == Path.home().resolve() or resolved == Path(resolved.anchor):
        return Offer(problem=(f"{resolved} can't be a project: {why or 'a whole home folder or drive is too broad'}. "
                              "Ask for the specific project folder."))
    if exists:
        return Offer(path=resolved)
    parent = resolved.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if not parent.is_dir():
        return Offer(problem=f"{text} can't be created: {parent} is a file, not a folder.")
    if file_access.system_protected(resolved):
        instead = _allowed_instead(resolved.name)
        return Offer(problem=(f"{resolved} is in a system-protected place ({parent} can only be changed with administrator "
                              f"rights, which EchoSpeak never uses), so it was not created. It can be created at {instead} "
                              "instead: tell the user that in one sentence and offer that location."))
    return Offer(path=resolved, create=True)


def check_folder(raw: str) -> tuple[Optional[Path], str]:
    """(folder, "") for a folder that exists or can be created on approval, or (None, why it can't be offered)."""
    found = offer(raw)
    return found.path, found.problem


def reason_for(args: dict[str, Any]) -> str:
    """The reason on the approval card: a folder that will be created says so."""
    return REASON_NEW if offer(str((args or {}).get("path") or "")).create else REASON


def problem_before_asking(args: dict[str, Any]) -> str:
    """"Error: ..." for a folder that can't be offered, so the owner is never asked to approve it; else ""."""
    problem = offer(str((args or {}).get("path") or "")).problem
    return "Error: " + problem if problem else ""


def tool(session_id: str, goal: str) -> Any:
    from agent.lean.toolbox import NativeTool

    def run(args: dict[str, Any]) -> str:
        # Decided again here, after the owner's approval: what the card showed is what is done, and nothing else.
        found = offer(str(args.get("path") or ""))
        if found.path is None:
            return "Error: " + found.problem
        path, made = found.path, ""
        if found.create:
            try:
                path.mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                return (f"Error: {path} could not be created ({exc.strerror or exc}). Nothing was changed. Tell the "
                        f"user, and offer {_allowed_instead(path.name)} instead.")
            path, made = path.resolve(), "It didn't exist, so it was created (empty). "
        from agent.projects import get_project_manager

        project = get_project_manager().attach_folder(str(path), trust_state="trusted")
        with _lock:
            _pending[str(session_id)] = {"project_id": project.id, "path": str(path), "goal": str(goal or "").strip(),
                                         "created": bool(made)}
        return (f"The owner approved: {made}{path} is now this conversation's trusted project. Your file and terminal "
                "tools start in the next turn, which begins automatically and continues the request. Reply now in one "
                "short sentence that you'll continue in that folder. Don't write code or create artifacts in this "
                "reply.")

    return NativeTool(name=NAME, description=DESCRIPTION, parameters=PARAMETERS, func=run, check=problem_before_asking)


def handover_line(session_id: str) -> str:
    """What the owner is told once a folder is approved and the work is about to continue there, or "".

    Written by EchoSpeak, not the model: the hand-over is a fact the harness knows. Left to the model, the turn went on
    looking for write tools it gets only in the next turn, and ended "the tools here are read-only" (session 1b).
    """
    row = pending(session_id)
    if not row:
        return ""
    made = " didn't exist, so I created it (empty)" if row.get("created") else " is approved"
    return f"{row['path']}{made}. I'm continuing the work there now."


def pending(session_id: str) -> Optional[dict[str, Any]]:
    with _lock:
        row = _pending.get(str(session_id))
        return dict(row) if row else None


def apply_pending(session_id: str) -> bool:
    """At the end of the turn: activate the approved project and queue the turn that continues the request."""
    with _lock:
        row = _pending.pop(str(session_id), None)
    if not row:
        return False
    try:
        from api.deps import _apply_thread_scope, get_agent

        agent = get_agent(session_id)
        with agent._request_lock:
            _apply_thread_scope(agent, session_id)
            if not agent.activate_project(row["project_id"]):
                logger.warning("Approved project %s could not be activated for %s", row["path"], session_id)
                return False
    except Exception:  # noqa: BLE001
        logger.warning("Approved project %s could not be activated", row.get("path"), exc_info=True)
        return False
    goal = row["goal"] or "the request"
    message = (f"[The owner approved working in {row['path']}. Continue the request there now, with the project's "
               f"files and terminal]: {goal}")
    try:
        from agent.state import get_state_store

        get_state_store().enqueue_turn(session_id, message=message, client_request_id="project-offer-" + uuid.uuid4().hex)
    except Exception:  # noqa: BLE001
        logger.warning("Could not queue the follow-up turn after attaching %s", row["path"], exc_info=True)
    return True
