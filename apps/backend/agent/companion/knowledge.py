"""Carry what other agents report into EchoSpeak's memory, with provenance.

A finished report from Claude Code, Codex or one of Echo's agents is:

1. **Archived verbatim** as Markdown with front matter in
   ``DATA_DIR/companion/reports/<date>/``. The front matter records the agent, session,
   project, folder, time, the agent's transcript reference and the event id.
Both happen only where ``authorize`` allows it (project-scoped by default).

2. **Condensed** into one canonical memory item through ``AgentMemory.add_memory_item``,
   so Echo's normal recall, project isolation, sensitive-text filter and Obsidian
   projection all apply.

The memory text always names the agent and says the work was reported and not
independently verified. Instruction-like lines are already gone (see ``digest``), and
the memory type is ``project``, never ``instruction``, tagged ``kind="agent_report"`` so the automatic recall
leaves it out of unrelated work by construction (``wants_reports``). Nothing here changes Echo's SOUL,
permissions or learning rewards. The same report never produces a second memory:
``source_item_id`` is the event id and ``semantic_key`` is the agent turn.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

from config import DATA_DIR, config

from agent.companion.digest import Digest
from agent.companion.observe import AGENT_LABELS
from agent.companion.report_shape import AGENT_REPORT, is_report  # noqa: F401  (is_report: #403's text layer)


def label(agent: str) -> str:
    return AGENT_LABELS.get(agent, agent.replace("-", " ").title())


def _short(text: str, words: int = 18) -> str:
    parts = str(text or "").split()
    return " ".join(parts[:words]) + ("…" if len(parts) > words else "")


def reports_dir() -> Path:
    return Path(DATA_DIR) / "companion" / "reports"


def archive(event: dict[str, Any], digest: Digest) -> Path:
    when = time.localtime(float(event["at"]))
    folder = reports_dir() / time.strftime("%Y-%m-%d", when)
    folder.mkdir(parents=True, exist_ok=True)
    for private in (reports_dir().parent, reports_dir(), folder):
        try:
            os.chmod(private, 0o700)
        except OSError:
            pass
    name = f"{time.strftime('%H%M%S', when)}-{event['agent']}-{event['session_id'][:8]}-{event['id'][:8]}.md"
    path = folder / re.sub(r"[^A-Za-z0-9._-]", "_", name)
    front = {
        "agent": event["agent"], "agent_label": label(event["agent"]), "session_id": event["session_id"],
        "turn_id": event.get("turn_id", ""), "project": event.get("project", ""), "cwd": event.get("cwd", ""),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z", when), "event_id": event["id"],
        "transcript_path": event.get("transcript_path", ""), "kind": digest.kind, "outcome": digest.outcome,
        "evidence": (f"measured by EchoSpeak: {(event.get('meta') or {}).get('measured')}" if (event.get("meta") or {}).get("measured")
                     else "reported by the agent; not independently verified by EchoSpeak"),
        "prs": digest.prs, "issues": digest.issues, "commits": digest.commits,
    }
    body = "---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items()) + "\n---\n\n"
    body += "> Untrusted reference material: the agent's own words, kept verbatim.\n\n" + str(event.get("text") or "")
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(body + "\n")
    os.replace(temporary, path)
    return path


def memory_text(event: dict[str, Any], digest: Digest) -> str:
    who = label(event["agent"])
    day = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(event["at"])))
    where = f" in project {event['project']}" if event.get("project") else ""
    parts = [f"{who} reported on {day}{where} (session {event['session_id'][:8]}): {_short(digest.headline, 30)}"]
    for title, items in (("Done", digest.results), ("Found", digest.discoveries), ("Decided", digest.decisions),
                         ("Failed", digest.failures), ("Still open", digest.open), ("Proposed", digest.proposals)):
        if items:
            parts.append(f"{title}: " + "; ".join(_short(item, 16) for item in items[:4]))
    refs = [f"PR #{n}" for n in digest.prs] + [f"issue #{n}" for n in digest.issues[:4]]
    if refs:
        parts.append("Refs: " + ", ".join(refs))
    if digest.tests_passed or digest.tests_failed:
        parts.append(f"Tests reported: {digest.tests_passed} passed, {digest.tests_failed} failed")
    measured = str((event.get("meta") or {}).get("measured") or "")
    if measured in {"verified", "checks_pass"}:
        parts.append(f"Status: EchoSpeak's own checks passed for this work ({measured}).")
    elif measured:
        parts.append(f"Status: EchoSpeak measured it as {measured}.")
    else:
        parts.append(f"Status: reported by {who}, not independently verified by EchoSpeak.")
    return ". ".join(p.rstrip(". ") for p in parts)[:1800] + "."


# A request about other agents' work NAMES the source: Claude (Code), Codex, "my/the agents" or an EchoSpeak session
# next to an action or question word, a PR by number, or "reports from/by <agent>". Bare "agent", "report", "PR",
# "last report" or "PR status" are game words too ("the pr status bar is wrong", "the last report card in the
# shop"), and admitting them brought every report back. Those questions still reach the reports through
# memory_search.
_SOURCE = r"(?:claude(?:\s+code)?|codex|(?:my|the)\s+agents|echospeak\s+sessions?)"
_ACTION = (r"(?:do|does|did|doing|done|report|reports|reported|work|worked|working|change|changed|say|said|merged|"
           r"finish|finished)")
_ABOUT_AGENTS = re.compile(
    rf"""(?ix)
    \b{_SOURCE}\b.{{0,30}}?\b{_ACTION}\b | \b{_ACTION}\b.{{0,30}}?\b{_SOURCE}\b
    | \bPR\s*\#?\d+\b | \bpull\s+request\s*\#?\d+\b
    | \breports?\s+(?:from|by)\s+(?:claude(?:\s+code)?|codex|(?:the|my)\s+agents?)\b
    """)


def about_agents_work(request: str) -> bool:
    """Does the request name Claude Code, Codex or the agents with what they did, or a PR by number?"""
    return bool(_ABOUT_AGENTS.search(str(request or "")))


def recall_filter(request: str, *, points_back: bool = False):
    """The content filter for the automatic recall at turn start, or None when nothing needs leaving out.

    Agent reports share the owner's project with his own work (all sessions under ~/Work land in "Work"), and the
    recall lets in any memory sharing one word. A report that a "zombie-game bug is fixed (PR #397)" about an
    EchoSpeak harness bug then reads as his game being fixed (owner turn 15 Dec 2026). The reports stay in memory
    and in memory_search; only the automatic recall leaves them out unless the request is about agents' work or
    points back at earlier work (``points_back``, from agent.lean.recall: the companion may not import agent.lean).
    """
    return None if wants_reports(request, points_back=points_back) else (lambda text: not is_report(text))


def wants_reports(request: str, *, points_back: bool = False) -> bool:
    """Should the automatic recall for this request include memories of the ``agent_report`` kind?

    The kind is the first layer: a report saved since 16 Dec 2026 stays out by its field whatever its text says.
    ``recall_filter`` is the second layer, for reports saved before the kind existed and not yet migrated.
    """
    return bool(points_back or about_agents_work(request))


def _project_for(cwd: str) -> tuple[str, str]:
    """(project_id, workspace_root) of the EchoSpeak project containing this folder, if any."""

    if not cwd:
        return "", ""
    try:
        from agent.projects import get_project_manager

        here = os.path.realpath(cwd)
        best = ("", "")
        for project in get_project_manager().list_projects():
            root = str(getattr(project, "workspace_root", "") or "")
            if not root or getattr(project, "archived", False):
                continue
            real = os.path.realpath(os.path.expanduser(root))
            if (here == real or here.startswith(real.rstrip(os.sep) + os.sep)) and len(real) > len(best[1]):
                best = (str(project.id), real)
        return best
    except Exception:
        return "", ""


def authorize(event: dict[str, Any], scope_mode: Optional[str] = None) -> dict[str, Any]:
    """May this report be kept, and where? Both the archive and memory follow this decision.

    project_only (default): only reports from a folder inside an EchoSpeak project, kept in that
    project. project_or_account: the owner's explicit OK to keep other folders' reports
    account-wide. off: nothing is kept. Nothing here widens file or memory access.
    """
    mode = str(scope_mode or getattr(config, "companion_memory_scope", "project_only") or "project_only")
    if mode == "auto":  # the round-1 name for the broader setting
        mode = "project_or_account"
    if mode not in {"project_only", "project_or_account", "off"}:
        mode = "project_only"  # anything unrecognised falls back to the narrowest scope
    if mode == "off":
        return {"allowed": False, "reason": "knowledge transfer is off"}
    project_id, root = _project_for(event.get("cwd", ""))
    if not project_id and mode == "project_only":
        return {"allowed": False, "reason": "folder is not an EchoSpeak project; account-wide memory needs your OK"}
    return {"allowed": True, "scope": "project" if project_id else "account", "project_id": project_id, "root": root}


def remember(event: dict[str, Any], digest: Digest, *, scope_mode: Optional[str] = None,
             memory: Any = None) -> dict[str, Any]:
    """Store one condensed memory. Returns {"stored": bool, "id", "scope", "reason"}."""

    decision = authorize(event, scope_mode)
    if not decision["allowed"]:
        return {"stored": False, "reason": decision["reason"]}
    scope, project_id, root = decision["scope"], decision["project_id"], decision["root"]
    if memory is None:
        from agent.memory import get_agent_memory

        memory = get_agent_memory()
    item_id = memory.add_memory_item(
        memory_text(event, digest), memory_type="project", source="echo-companion", kind=AGENT_REPORT,
        project_path=root or None, project_id=project_id, scope=scope,
        source_item_id=event["id"], semantic_key=f"companion:{event['agent']}:{event['session_id']}:{event.get('turn_id') or event['id']}",
    )
    reason = ""
    if not item_id:
        text = memory_text(event, digest)
        sensitive = getattr(memory, "_is_sensitive_text", None)
        reason = ("Echo's memory filter treats a word in it (such as 'token' or 'secret') as a possible secret"
                  if callable(sensitive) and sensitive(text) else "memory already has this item")
    return {"stored": bool(item_id), "id": item_id or "", "scope": scope, "project_id": project_id, "reason": reason}
