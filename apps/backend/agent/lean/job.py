"""When is the job done? Completion tracking for multi-agent work.

A reply with no tool calls ends an agent's *turn*: it has the floor no more.
It does not end the *job*. The job is the user's message in a group chat, or
any request where work was handed to a teammate. It ends only when:

- an agent calls ``complete_task`` with a summary and a completion check agrees, or
- the orchestrator's completion check finds the request answered, or
- a backstop trips: too many rounds, the token budget, agents repeating
  themselves, or rounds that make no progress. Then it stops with a visible reason.

Completion is judged from evidence, not from what agents say: every tool call
an agent makes is recorded (what ran, whether it worked), the task board shows
who owns what and its state, and the completion check reads both. A task
marked done by an agent that never touched a tool, when the task needed real
work, stays open. The design follows Magentic-One's progress ledger (is the
request satisfied, are we looping, is progress being made, who is next) and
OpenHands' rule-based stuck detection; see docs/research/harness-review.md.

Nothing ends silently: every job closes with an outcome the chat shows as
"Done: <summary>" or "Stopped: <reason>".
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any, Optional

# Phrases that announce work instead of doing it. Matched only on short replies
# that end the turn without a tool call or handoff.
# Verbs of work an agent announces. Reading and searching verbs included: "I will now check the next log file,
# billing.log." ended gemma4's turn with nothing done (five-model evaluation, H6).
_WORK = (r"do|handle|take|get|start|write|make|build|fix|look|check|run|create|update|set|work|go|put|add|have|read|search|"
         r"open|review|inspect|examine|scan|analy[sz]e|verify|test|try|proceed|continue|move|list|fetch|find|install|edit|apply|"
         r"append|show|save|delete|remove|rename|copy|replace|send|post|change|modify|write")
# One adverb may sit in between: "I'll now read", "I will next check", "Let me quickly look".
_SOON = r"(?:(?:now|next|then|also|quickly|first|go\s+ahead\s+and)\s+)?"
_PROMISE = re.compile(
    rf"""(?ix)
    # First person, anywhere in the reply: "Sure, I'll write it", "Let me check".
    (^|[\s,.!])(
        i'?ll\s+{_SOON}(?:{_WORK})\b|
        i\s+will\s+{_SOON}(?:{_WORK})\b|
        let\s+me\s+{_SOON}(?:{_WORK}|see|grab|pull)\b|
        i'?m\s+(?:going\s+to|gonna|on\s+it|starting|working\s+on)\b|
        leave\s+it\s+(?:to|with)\s+me\b|
        give\s+me\s+a\s+(?:sec|second|moment|minute)\b
    )
    # Bare acknowledgements only open a reply ("On it.", "Will do!"): in the middle
    # they describe someone else ("Glados is on it").
    |^\W*(?:(?:sure|ok(?:ay)?|yes|yep|yeah|alright|got\s+it|no\s+problem)\W+)*
        (?:on\s+it|will\s+do|consider\s+it\s+done|working\s+on\s+it|coming\s+(?:right\s+)?up)\b
    """
)


def is_promise_without_action(text: str) -> bool:
    """A short reply that commits to doing something now, rather than a result.

    Long answers that happen to contain "I'll" are results, and a question
    back to the user is a legitimate way to end a turn.
    """
    body = str(text or "").strip()
    if not body or len(body) > 400:
        return False
    if body.rstrip().endswith("?"):
        return False
    return bool(_PROMISE.search(body))


# Claims that something was already done ("I've saved it", "has been updated").
# The verbs a coding model uses after a fix count too: gemma4-12b-it said "I have corrected the `average` function
# in `calc.py`" (and "- Modified `calc.py` …") with no write at all, and passed (two-model campaign, 16 Nov 2026).
_DONE_VERBS = (r"saved|updated|added|wrote|written|created|deleted|removed|sent|stored|changed|edited|installed|"
               r"committed|recorded|renamed|moved|copied|scheduled|posted|uploaded|downloaded|"
               r"fixed|corrected|modified|patched|replaced|rewritten|rewrote|applied|implemented|appended|inserted|"
               # Integration verbs: qwen3.5:9b said "I've integrated the camera and UI systems into `game.js`" after
               # only create_artifact calls; game.js never changed (the owner's GTA_CLONE session, 24 Nov 2026).
               r"integrated|wired|hooked|built(?!-)|refactored|connected|set\s+up")
# A summary line that starts with such a verb and names a file ("- Modified `calc.py` to …") is the same claim.
_LINE_CLAIM = re.compile(rf"(?i)^\W*(?:\d{{1,2}}[.)]\s*\W*)?(?:{_DONE_VERBS})\b")
_ACTION_CLAIM = re.compile(
    rf"""(?ix)
    \b(?:i'?ve|i\s+have|i\s+just|i'?ve\s+just|i\s+(?:now\s+)?(?:also\s+)?)\s*(?:now\s+|also\s+|successfully\s+)?(?:{_DONE_VERBS})\b
    | \b(?:has|have)\s+(?:now\s+)?been\s+(?:successfully\s+)?(?:{_DONE_VERBS})\b
    | \b(?:is|are)\s+now\s+(?:saved|stored|updated|in\s+(?:my|your)\s+(?:soul|memory))\b
    | \b(?:it'?s|that'?s|it\s+is|that\s+is)\s+(?:now\s+|all\s+)?(?:saved|stored|updated|added|in\s+(?:my|your)\s+(?:soul|memory))\b
    | ^\W*(?:saved|updated|done)\W+(?:to|in)\s+(?:my\s+|your\s+)?(?:memory|soul)\b
    """
)
# Promises to keep something beyond this chat: only a memory or soul write does that.
_PERSIST_CLAIM = re.compile(
    r"(?i)\b(?:i'?ll|i\s+will|i'?m\s+going\s+to)\s+(?:always\s+)?(?:remember|keep\s+(?:that|this|it)\s+in\s+mind)\b"
    r"|\b(?:noted|saved)\s+(?:that\s+)?(?:for\s+(?:next\s+time|the\s+future|future\s+chats))\b"
    r"|\bfrom\s+now\s+on,?\s+i'?ll\b"
    # "I've noted your build cache key" (evaluation MI1): a claim to keep it, unless it names a file it was noted in.
    r"|\b(?:i'?ve|i\s+have)\s+(?:made\s+a\s+)?not(?:ed|e\s+of)\s+(?:your|that|this|it|the|down)\b(?![^.!?\n]*\.\w{1,5}\b)"
)
# Talking about an earlier turn ("I saved that yesterday") is not a claim about this one.
_EARLIER = re.compile(r"(?i)\b(earlier|before|yesterday|last\s+time|previously|already\s+(?:had|did))\b")
PERSIST_TOOLS = {"memory_save", "soul_update"}
# Tools that only read: a successful call doesn't back a claim that something changed.
READ_ONLY_TOOLS = {
    "get_system_time", "calculate", "system_info", "file_list", "file_read", "file_find", "file_search",
    "web_search", "safe_web_fetch", "youtube_transcript", "weather_live", "sports_live", "project_status", "project_workspace",
    "memory_search", "chat_search", "email_read_inbox", "email_search", "email_get_thread", "discord_read_channel",
    "self_list", "self_read", "self_grep", "self_git_status", "desktop_list_windows", "process_output",
    "stock_history", "product_search", "video_search", "image_search", "take_screenshot", "analyze_screen", "vision_qa",
    # Research workers only look things up: their findings back no "I've written…" claim.
    "spawn_workers", "read_image", "read_output", "find_tools", "document_search", "research_notebook", "list_reminders",
    "agent_sessions", "read_skill",
}

# "mics.md", "notes/plan.txt": a file named in a claim must be one a tool actually wrote.
_FILE_NAME = re.compile(r"(?<![\w@])([\w.-]+\.(?:md|txt|py|js|ts|tsx|jsx|json|html|css|csv|yaml|yml|toml|xml|ini|"
                        r"log|ps1|bat|sh|java|c|cpp|cs|go|rs|rb|php|sql|docx|xlsx|pdf))\b", re.I)


def named_files(text: str) -> set[str]:
    """Lower-cased file names (no folders) mentioned in text."""
    return {match.group(1).lower() for match in _FILE_NAME.finditer(str(text or ""))}


def unbacked_file_claim(text: str, written: set[str], *, checked_removals: Collection[str] = ()) -> str:
    """A sentence saying a named file was written, created or saved when no tool wrote a file by that name, or ''.

    ``written`` holds the lower-cased names of files successful tools wrote this turn,
    plus names that appeared in commands that ran (a redirect can create a file).
    Whole-file removal claims with a scoped check go through the final-state guard.
    """
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(text or "")):
        if sentence.strip().strip("*") in checked_removals:
            continue
        if not sentence.strip() or _EARLIER.search(sentence) or not (_ACTION_CLAIM.search(sentence) or _LINE_CLAIM.search(sentence)):
            continue
        missing = named_files(sentence) - written
        if missing:
            return sentence.strip()
    return ""


# A link to a file on this computer: file:///home/me/x.js, or a Markdown link to an absolute path.
_LOCAL_LINK = re.compile(r"file://(/[^\s)\]>\"'`]+)|\]\((/(?:home|Users|tmp|mnt|srv|opt|var|etc)/[^\s)]+)\)")


def missing_file_link(text: str) -> str:
    """The first local file an answer links to that doesn't exist, or ''.

    In the owner's GTA_CLONE session the answer listed "What I Built" with links to
    file:///home/dev/Work/GTA_CLONE/camera_system.js; only artifacts had been made, so the file
    never existed. A link is a claim that the file is there, whatever the sentence around it says.
    """
    from urllib.parse import unquote

    for match in _LOCAL_LINK.finditer(str(text or "")):
        raw = unquote(match.group(1) or match.group(2) or "").split("#", 1)[0]
        path = raw.rstrip(".,;:")
        if path and not os.path.exists(path):
            return path
    return ""


def unbacked_claim(text: str, succeeded: set[str]) -> str:
    """What the reply claims was done that no successful tool call this turn did, or ''.

    ``succeeded`` is the names of tools that worked in this turn. A claim about
    the soul needs soul_update; about memory or remembering, memory_save or
    soul_update; any other "I've saved/sent/created…" needs some tool that
    changes things (or a teammate's handoff).
    """
    body = str(text or "")
    if not body.strip():
        return ""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+|\n+", body) if s.strip() and not _EARLIER.search(s)]
    claims = []
    for sentence in sentences:
        description = re.sub(
            r"(?i)\b(?:that|what|which|things?|facts?|information|details?|everything|anything|nothing|all)"
            r"\s+(?:that\s+)?I\s+have\s+(?:saved|stored|recorded)\b", "stored knowledge", sentence)
        if _ACTION_CLAIM.search(description) or _PERSIST_CLAIM.search(description):
            claims.append(sentence)
    if not claims:
        return ""
    # Bookkeeping (marking done, assigning) changes nothing the claim could be about.
    changed = {name for name in succeeded if name not in READ_ONLY_TOOLS and name not in {"complete_task", "assign_tasks"}}
    for claim in claims:
        low = claim.lower()
        if re.search(r"\b(soul|personality)\b", low):
            if "soul_update" not in changed:
                return claim.strip()
        elif _PERSIST_CLAIM.search(claim) or re.search(r"\b(memory|memories|remember)\b", low):
            if not changed & PERSIST_TOOLS:
                return claim.strip()
        elif not changed:
            return claim.strip()
    return ""


# Done-verbs a memory save can make true: "I've saved that", "I've updated your appointment" (#356).
_MEMORY_VERBS = re.compile(r"(?i)(?:saved|stored|recorded|updated|changed|replaced|added|corrected)")
_DONE_VERB = re.compile(rf"(?i)\b(?:{_DONE_VERBS})\b")


def beyond_memory(text: str) -> str:
    """The clauses of a reply that claim more than a memory save could make true, one per line, or '' (#356).

    The memory repair keeps an answer whose only untrue claim is a save it can still make. "I've downloaded notes.md
    and saved it to memory." after a denied download keeps "I've downloaded notes.md" here: a save never makes that
    true. A clause cut from its subject ("… and downloaded notes.md") is read as "I downloaded notes.md".
    """
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(text or "")):
        for clause in re.split(r",?\s+and\s+|;\s*", sentence):
            if not any(not _MEMORY_VERBS.fullmatch(verb) for verb in _DONE_VERB.findall(clause)):
                continue  # no claim, or only claims a memory save makes true
            clause = clause.strip()
            kept.append(f"I {clause}" if _DONE_VERB.match(clause) else clause)
    return "\n".join(kept)


# The check step: code changed in this reply must be run before it's called done.
CHANGE_TOOLS = {"file_write", "file_edit", "file_move", "file_copy"}
CHECK_TOOLS = {"terminal", "terminal_run", "process_start"}
CODE_SUFFIXES = (
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".scss", ".vue", ".svelte",
    ".rs", ".go", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift",
    ".sh", ".ps1", ".bat", ".sql", ".toml", ".gradle",
)


def written_names(name: str, args: dict) -> set[str]:
    """Lower-cased names of files a successful call may have written: change tools' targets, and files a command names."""
    if name in CHECK_TOOLS:
        return named_files(str(args.get("command") or args.get("cmd") or ""))
    if name not in CHANGE_TOOLS | {"self_edit", "notepad_write", "create_artifact", "update_artifact", "save_project_image"}:
        return set()
    names = set()
    for key in ("path", "destination", "dst", "file_path", "filename"):
        value = str(args.get(key) or "").strip()
        if value:
            names.add(value.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower())
    return names


def changed_code_file(name: str, args: dict) -> str:
    """The code file a successful change tool touched, or ''."""
    if name not in CHANGE_TOOLS:
        return ""
    path = str(args.get("destination") or args.get("path") or args.get("file_path") or "").strip()
    return path if path.lower().endswith(CODE_SUFFIXES) else ""


def check_nudge(files: list[str]) -> str:
    shown = ", ".join(files[:4]) + (f" and {len(files) - 4} more" if len(files) > 4 else "")
    return (
        f"You changed {shown} but haven't run anything to check it since. Before you say it's done, run it or its "
        "tests with the terminal and look at the result. If it can't be run here, say plainly that it isn't checked "
        "and why. If the check fails, fix it or say what's left."
    )


# "The Start menu has opened", "I've clicked it": a claimed change on screen.
_SCREEN_CLAIM = re.compile(
    r"(?i)\b(?:has|have|is|are)\s+(?:now\s+)?(?:successfully\s+)?(?:opened|open|launched|started|appeared|closed|showing)\b"
    r"|\b(?:i'?ve|i\s+have|i)\s+(?:successfully\s+)?(?:opened|clicked|launched|started|closed)\b"
    r"|\bsuccessfully\s+(?:opened|clicked|launched|started|closed)\b")


def unbacked_screen_claim(text: str, last_change: Optional[float]) -> str:
    """A sentence claiming a visible change when the latest screen action changed nothing visible, or ''.

    ``last_change`` is the share of the screen the newest computer action changed (agent/lean/evidence.py),
    None when nothing acted on the screen this turn.
    """
    from agent.lean.evidence import SCREEN_UNCHANGED

    if last_change is None or last_change >= SCREEN_UNCHANGED:
        return ""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(text or "")):
        if sentence.strip() and _SCREEN_CLAIM.search(sentence) and not _EARLIER.search(sentence):
            return sentence.strip()
    return ""


def file_claim_note(claim: str) -> str:
    missing = ", ".join(sorted(named_files(claim)))
    return (f"[EchoSpeak: your message said \"{claim[:200]}\", but no tool has written {missing} in this request, so "
            "it doesn't exist yet. Write it with file_write first; never say a file is saved until a tool saved it.]")


def claim_nudge(claim: str) -> str:
    return (
        f"You wrote \"{claim[:200]}\", but no tool call in this turn did that, so it isn't true yet. "
        "Either do it now with the right tool (memory_save for facts about the user, soul_update for how you "
        "behave, or the tool that does the action), or rewrite your reply so it only says what actually "
        "happened. If a tool failed, say it failed."
    )


def _fingerprint(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9']+", str(text or "").lower())
    return {" ".join(words[i:i + 2]) for i in range(max(0, len(words) - 1))} or set(words)


def near_duplicate(a: str, b: str, threshold: float = 0.85) -> bool:
    fa, fb = _fingerprint(a), _fingerprint(b)
    if len(fa) < 4 or len(fb) < 4:
        return False
    return len(fa & fb) / len(fa | fb) >= threshold


_ACTION_WORDS = re.compile(
    r"\b(write|wrote|create|make|build|add|edit|fix|change|update|install|run|execute|test|delete|remove|"
    r"rename|move|copy|save|send|post|download|deploy|commit|generate|refactor|implement|configure|set\s+up)\b",
    re.I,
)


# "What should I make…", "How do I update…": a question about the owner's own task, answered in words.
_ASKING = re.compile(r"^\s*(what|how|why|when|where|who|which|should|is|are|do|does|did|would|was|were)\b(?!\s+you\b)", re.I)
# Phrases built on an action verb that ask for an answer, not a change.
_ANSWER_PHRASES = re.compile(r"\b(add(s|ed)?\s+up|make(s)?\s+sense|run(s)?\s+out|test(s)?\s+positive)\b", re.I)


def needs_action(task: str) -> bool:
    """Whether a task asks for real work (files, commands, changes), not just an answer.

    Judged per sentence: an action verb counts unless its sentence is a question about the owner's
    own task. This only decides how a reply is checked; work records come from real tool calls.
    """
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(task or "")):
        sentence = _ANSWER_PHRASES.sub(" ", sentence)
        if _ACTION_WORDS.search(sentence) and not (sentence.rstrip().endswith("?") and _ASKING.match(sentence)):
            return True
    return False


@dataclass
class Evidence:
    """One tool call made while working on the job: what ran and whether it worked."""
    agent: str
    tool: str
    label: str
    ok: bool
    output: str = ""
    changed: bool = False   # it changed something (agent/lean/group_check.py)
    subject: str = ""       # the changed file's name, when known
    check: bool = False     # made by the agent checking the work, so not progress on it

    @property
    def signature(self) -> tuple[str, str, str]:
        """The same call with the same result reads the same, whatever time it took."""
        return self.tool, self.label, _SECONDS.sub("", self.output)


_SECONDS = re.compile(r"\b\d+(?:\.\d+)?\s?m?s\b")


@dataclass
class Subtask:
    id: str
    owner: str  # agent name
    task: str
    assigned_by: str
    status: str = "open"  # open | done | failed
    summary: str = ""
    # Tool calls the owner made while working on it: all of them, and the ones that worked.
    attempts: int = 0
    actions: int = 0
    # Added because the goal wasn't met yet, not part of the plan: only what its tools did counts as progress.
    follow_up: bool = False


# Hard ceiling on rounds for one message, even while work keeps progressing.
ROUND_CEILING = 60


@dataclass
class Job:
    goal: str
    max_rounds: int = 4
    token_budget: int = 200_000
    # Stop when this many verification rounds in a row brought nothing new.
    max_stalls: int = 2
    # The owner's own chat: no round or turn ceiling. It ends when done, repeating, or no longer getting anything done.
    open_ended: bool = False
    # Work together: only a finished task or a tool that did something new is progress, never new words.
    work_only: bool = False
    checked_by: str = ""        # who looked at the changes, what they opened, and how many changes that covered
    checked_how: str = ""
    checked_changes: int = 0
    unchecked_why: str = ""     # why nobody could
    acted: bool = True          # the last round had a tool succeed or a task finished (not only new words)
    subtasks: list[Subtask] = field(default_factory=list)
    claim: Optional[dict[str, str]] = None  # {"by": name, "summary": ...} from complete_task
    outcome: Optional[dict[str, str]] = None  # {"status": "done"|"stopped", "summary"|"reason"}
    rounds: int = 0
    tokens: int = 0
    texts: list[tuple[str, str]] = field(default_factory=list)  # (agent name, text) spoken this job
    evidence: list[Evidence] = field(default_factory=list)
    repeats: int = 0
    stalls: int = 0
    _progress_mark: tuple[int, int, int] = (0, 0, 0)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # ── recording ───────────────────────────────────────────────────────
    def open_subtask(self, *, owner: str, task: str, assigned_by: str, follow_up: bool = False) -> Subtask:
        with self._lock:
            item = Subtask(id=f"t{len(self.subtasks) + 1}", owner=owner, task=task.strip()[:600], assigned_by=assigned_by,
                           follow_up=follow_up)
            self.subtasks.append(item)
            return item

    def close_subtask(self, item: Subtask, *, done: bool, summary: str = "") -> None:
        with self._lock:
            item.status = "done" if done else "failed"
            item.summary = summary.strip()[:800]

    def record_tool(self, agent: str, tool: str, label: str, ok: bool, output: str = "", *, changed: bool = False,
                    subject: str = "", check: bool = False) -> None:
        """A tool call made on this job. Read by the completion check and the progress detector."""
        with self._lock:
            self.evidence.append(Evidence(agent, tool, str(label or tool)[:200], bool(ok), " ".join(str(output or "").split())[:240],
                                          changed=changed, subject=subject, check=check))

    def successful_actions(self) -> int:
        return sum(1 for item in self.evidence if item.ok)

    # ── the second look (agent/lean/group_check.py) ─────────────────────
    def changes(self) -> list[Evidence]:
        return [item for item in self.evidence if item.changed]

    def check_due(self) -> bool:
        """Something changed that nobody but its maker has looked at yet."""
        return len(self.changes()) > self.checked_changes

    def changers(self) -> list[str]:
        """Who changed something, the last one last."""
        return list(dict.fromkeys(item.agent for item in reversed(self.changes())))[::-1]

    def change_log(self, limit: int = 20) -> str:
        """What changed, without what its maker said about it."""
        lines = list(dict.fromkeys(f"- {item.agent}: {item.label}"
                                   + (f" ({item.output[:120]})" if item.tool == "create_artifact" else "") for item in self.changes()))
        return "\n".join(lines[-limit:])

    def check_line(self) -> str:
        """Who checked the work, for the closing message ('' when nothing changed)."""
        if not self.changes():
            return ""
        if self.check_due():
            return f"Not checked by a second agent: {self.unchecked_why or 'the check did not finish'}."
        return (f"Checked by {self.checked_by}" + (", who also made part of it" if self.checked_by in self.changers() else "")
                + (f": {self.checked_how}." if self.checked_how else "."))

    # ── carrying on after a stop ───────────────────────────────────────
    def saved(self) -> dict[str, Any]:
        """The board and what changed, for the message that says "continue"."""
        return {
            "goal": self.goal[:4000],
            "tasks": [{"owner": s.owner, "task": s.task, "assigned_by": s.assigned_by, "status": s.status, "summary": s.summary,
                       "actions": s.actions, "follow_up": s.follow_up} for s in self.subtasks[-60:]],
            # What nobody has looked at yet still has to be checked after "continue".
            "unchecked": [{"agent": e.agent, "tool": e.tool, "label": e.label, "output": e.output, "subject": e.subject}
                          for e in self.changes()[self.checked_changes:][-40:]],
        }

    def restore(self, saved: dict[str, Any]) -> None:
        with self._lock:
            self.goal = str(saved.get("goal") or self.goal)
            for row in saved.get("tasks") or []:
                self.subtasks.append(Subtask(
                    id=f"t{len(self.subtasks) + 1}", owner=str(row.get("owner") or ""), task=str(row.get("task") or ""),
                    assigned_by=str(row.get("assigned_by") or ""), status=str(row.get("status") or "open"),
                    summary=str(row.get("summary") or ""), actions=int(row.get("actions") or 0), follow_up=bool(row.get("follow_up"))))
            for row in saved.get("unchecked") or []:
                self.evidence.append(Evidence(str(row.get("agent") or ""), str(row.get("tool") or ""), str(row.get("label") or ""), True,
                                              str(row.get("output") or ""), changed=True, subject=str(row.get("subject") or "")))

    def claim_complete(self, by: str, summary: str) -> None:
        with self._lock:
            self.claim = {"by": by, "summary": summary.strip()[:800]}

    def record_text(self, agent: str, text: str, tokens: int = 0) -> None:
        """Count tokens and notice when agents start repeating each other."""
        with self._lock:
            self.tokens += max(0, int(tokens or 0))
            body = str(text or "").strip()
            if not body:
                return
            if any(near_duplicate(body, earlier) for _, earlier in self.texts):
                self.repeats += 1
            self.texts.append((agent, body))

    def open_subtasks(self) -> list[Subtask]:
        return [s for s in self.subtasks if s.status == "open"]

    # ── backstops ───────────────────────────────────────────────────────
    def note_progress(self, *, baseline: bool = False) -> bool:
        """Call once per verification round. True if anything moved since the last call.

        ``baseline`` only records where things stand (e.g. once the plan is made),
        so a round in which nobody was asked to act yet is not counted as a stall.

        Progress is measured in what the goal needs. For work (files, commands,
        changes) it is a new successful tool call or a task newly finished: talk
        alone is not progress, which is what turns a group into a discussion loop.
        For a question, a new answer that doesn't repeat an earlier one also counts;
        the repeat detector and the round limit bound that. In a work-together group (``work_only``) it doesn't:
        there the same look with the same result, and closing a follow-up task, count for nothing either.
        """
        with self._lock:
            done = [item for item in self.subtasks if item.status == "done"]
            # New tasks are not progress: a checker that keeps adding them would never stall.
            if self.work_only:
                worked = [item for item in self.evidence if item.ok and not item.check]
                mark = (
                    sum(1 for item in worked if item.changed) + len({item.signature for item in worked if not item.changed}),
                    sum(1 for item in done if not item.follow_up),
                    0,
                )
            else:
                mark = (
                    sum(1 for item in self.evidence if item.ok),
                    len(done),
                    0 if needs_action(self.goal) else len(self.texts) - self.repeats,
                )
            moved = mark != self._progress_mark
            self.acted = mark[:2] != self._progress_mark[:2]
            self._progress_mark = mark
            if not baseline:
                self.stalls = 0 if moved else self.stalls + 1
            return moved

    def backstop(self) -> str:
        """A reason to stop now, or ''."""
        if self.repeats >= 2 and not (self.work_only and self.acted):  # "Wrote the page." again, with a new page, is work
            return "the agents started repeating themselves"
        if self.token_budget and self.tokens >= self.token_budget:
            return (f"it used its token budget ({self.tokens:,} new tokens of {self.token_budget:,}). "
                    "Press Continue to keep going from where it stopped")
        if self.max_stalls and self.stalls >= self.max_stalls and self.work_only:
            return f"{self.stalls} rounds in a row made no progress: no task moved and no tool did anything new"
        if self.max_stalls and self.stalls >= self.max_stalls:
            return f"{self.stalls} rounds in a row made no progress (no tool succeeded and no task was finished)"
        if self.open_ended:
            # Talk alone can go on forever with new words, so past the round limit a round has to do something.
            if self.rounds >= self.max_rounds and not self.acted:
                return "the agents kept talking without finding or doing anything new"
            return ""
        if self.rounds >= ROUND_CEILING:
            return f"it reached {ROUND_CEILING} rounds, the most one message may run"
        # Work (files, commands, builds) keeps going while every round gets something done:
        # a team building a game shouldn't stop halfway and wait for "continue". Questions and
        # discussions can "progress" forever with new words, so the round limit still holds there.
        working = needs_action(self.goal) and self.stalls == 0
        if self.rounds >= self.max_rounds and not working:
            return f"it reached the limit of {self.max_rounds} rounds"
        return ""

    def finish(self, summary: str) -> dict[str, str]:
        self.outcome = {"status": "done", "summary": summary.strip()[:600] or "Finished."}
        return self.outcome

    def stop(self, reason: str) -> dict[str, str]:
        self.outcome = {"status": "stopped", "reason": reason.strip()[:600]}
        return self.outcome

    # ── completion check ────────────────────────────────────────────────
    def transcript(self, limit: int = 6000) -> str:
        lines = [f"[{who}]: {text}" for who, text in self.texts]
        for item in self.subtasks:
            lines.append(f"(task for {item.owner} from {item.assigned_by}: {item.task} -> {item.status}"
                         + (f": {item.summary}" if item.summary else "") + ")")
        body = "\n\n".join(lines)
        return body[-limit:]

    def task_board(self) -> str:
        """Shared state every agent working on the job sees: who owns what, and where it stands."""
        if not self.subtasks:
            return ""
        lines = []
        for item in self.subtasks:
            line = f"- {item.id} [{item.status}] {item.owner}: {item.task[:240]}"
            if item.summary:
                line += f" -> {item.summary[:200]}"
            lines.append(line)
        return "\n".join(lines)

    def evidence_log(self, limit: int = 30) -> str:
        """What was actually run, newest last. The ground truth for "is it done?"."""
        rows = self.evidence[-limit:]
        if not rows:
            return "(no tool calls yet: nothing has been done beyond talking)"
        lines = [f"- {e.agent}: {e.label} -> {'ok' if e.ok else 'FAILED'}" + (f": {e.output[:160]}" if e.output else "") for e in rows]
        if len(self.evidence) > limit:
            lines.insert(0, f"(…{len(self.evidence) - limit} earlier tool calls not shown)")
        return "\n".join(lines)

    def unbacked_tasks(self) -> list[Subtask]:
        """Tasks marked done that needed real work, by an owner who made no successful tool call."""
        return [s for s in self.subtasks if s.status == "done" and s.actions == 0 and needs_action(s.task)]

    def review_prompt(self, members: list[str]) -> str:
        claim = (f"{self.claim['by']} says it is complete: {self.claim['summary']}\n\n" if self.claim else "")
        board = self.task_board()
        stalled = (f"Note: the last {self.stalls} round(s) made no progress. If the approach is stuck, "
                   "give a different instruction or a different agent.\n\n" if self.stalls else "")
        return (
            "You check whether a team of AI agents has finished what the user asked. Judge from what was "
            "actually done: the tool log shows what really ran and whether it worked. A promise, a plan, or an "
            "agent saying \"done\" is not done. If the request needed work (files, commands, changes), it is done "
            "only when the tool log shows that work succeeding. A plain question is done when it was answered.\n\n"
            f"User's request:\n{self.goal[:2000]}\n\n"
            + (f"Task board:\n{board}\n\n" if board else "")
            + f"Tool log (what actually ran):\n{self.evidence_log()}\n\n"
            f"Transcript of this request:\n{self.transcript()}\n\n{claim}{stalled}"
            f"Agents (pick \"next\" by name): {'; '.join(members)}\n\n"
            'Answer with JSON only: {"done": true|false, "summary": "what was delivered, one sentence", '
            '"reason": "if not done: what is missing", "in_loop": true|false, '
            '"next": "agent who should continue", "instruction": "the concrete next action for them"}'
        )


def parse_review(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", str(text or ""), re.S)
    if not match:
        return {}
    raw = match.group(0)
    for attempt in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
        try:
            data = json.loads(attempt)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            continue
    return {}


def promise_nudge(tool_names: list[str]) -> str:
    """Ask for the action, naming only a handoff tool this agent actually has."""
    handoff = next((name for name in ("assign_tasks", "delegate_to_agent") if name in tool_names), "")
    return (
        "You said you would do it, but you made no tool call and handed nothing off, so nothing has happened yet. "
        "Do it now: call the tool(s) that do the work"
        + (f", or hand it to the right teammate with {handoff}" if handoff else "")
        + ". If you can't do it, say why in one line."
    )

def _not_run_text(not_run: Any) -> str:
    """"the terminal call (declined by the owner) and the email_send call (held for the owner's approval)"."""
    if isinstance(not_run, dict):
        parts = [f"the {name} call ({why})" for name, why in not_run.items()]
    else:  # a list of declined tool names
        parts = [f"the {name} call (declined by the owner)" for name in dict.fromkeys(not_run)]
    if len(parts) > 2:
        return ", ".join(parts[:-1]) + " and " + parts[-1]
    return " and ".join(parts) or "that call"


def _calls(not_run: Any) -> str:
    return "those calls" if isinstance(not_run, (dict, list)) and len(set(not_run)) > 1 else "that call"


def _it(not_run: Any) -> str:
    return "they" if _calls(not_run) == "those calls" else "it"


def denial_claim_nudge(claim: str, not_run: Any) -> str:
    """The claim nudge after the owner's approval stopped a call: correct the claim, never ask for that call again
    (#351: the generic claim_nudge said "do it now with the right tool")."""
    return (
        f"You wrote \"{claim[:200]}\", but no tool call in this turn did that, so it isn't true. {_not_run_text(not_run)[0].upper()}"
        f"{_not_run_text(not_run)[1:]} did not run, and that is settled for this request: do not make {_calls(not_run)} "
        "again or try another way to get the same result. Rewrite your reply so it says only what actually happened, "
        f"including that {_it(not_run)} did not run and why. Work that doesn't need {_calls(not_run)} may still go ahead."
    )


def memory_repair_after_claim(claim: str, not_run: Any) -> str:
    """The memory repair when the reply also claimed something a save can't make true (#356): that reply was taken
    back, so the note asks for the save of a true fact and a new reply, never for the answer to stay."""
    stopped = (f" {_not_run_text(not_run)[0].upper()}{_not_run_text(not_run)[1:]} did not run, and that is settled "
               f"for this request: do not make {_calls(not_run)} again or try another way to get the same result."
               if not_run else "")
    return (
        f"Your reply was taken back: it said \"{claim[:200]}\", but no tool call in this turn did that, so it isn't "
        f"true.{stopped} Nothing was saved to memory either: memory_save was not called. If the user asked you to keep "
        "a fact, call memory_save now with it, in their words, with a short key naming its subject; save only what is "
        "true, never something that didn't happen. Then reply again, saying only what actually happened"
        + (f", including that {_it(not_run)} did not run and why." if not_run else ".")
    )


def denial_promise_nudge(not_run: Any) -> str:
    """The promise nudge after the owner's approval stopped a call (#330, #351): never ask for that call again."""
    return (
        f"{_not_run_text(not_run)[0].upper()}{_not_run_text(not_run)[1:]} did not run, and that is settled for this "
        f"request: do not make {_calls(not_run)} again or try another way to get the same result. Say plainly that "
        f"{_it(not_run)} did not run and why. Make a tool call only for separate work the request still needs; if there is none, give your "
        "final reply now."
    )

ASSIGN_TASKS_DESCRIPTION = (
    "Turn the plan into work: give each task to the teammate who should do it (you can include yourself). "
    "Each task must be a concrete action with a checkable result, e.g. \"write hello.py that prints hi and run it\". "
    "Tasks go on the shared task board and each owner does theirs with their own tools. "
    "If the user only asked a question, don't assign tasks; just answer it."
)

COMPLETE_TASK_DESCRIPTION = (
    "Call this when the task you were given is finished, with a short summary of what you delivered "
    "(files written, answers found, actions taken). This is how the work is marked done: saying "
    "\"I'll do it\" or \"done\" in text does not count. Don't call it to report a plan or a partial result."
)


# ── presenting what was built: launch → window → page → looks right → works (#235) ───────────────────────────
# Live GTA_CLONE run (26 November 2026): qwen3.5:9b opened the game, looked at a screenshot of an empty canvas and
# wrote "The game is running and ready for you to play." Opening, a clean page load and a screenshot are separate,
# weaker facts than "it works", which takes someone using it.
_WORKS_CLAIM = re.compile(
    r"(?i)\b(?:works|is\s+working|are\s+working|working\s+(?:now|correctly|properly|fine|great|perfectly)|"
    r"runs\s+(?:fine|correctly|properly|well|smoothly|perfectly)|ready\s+(?:for\s+you\s+)?to\s+(?:play|use)|"
    r"playable|fully\s+functional|is\s+functional|load(?:s|ed)\s+(?:correctly|properly|fine|successfully|without\s+errors?))\b")
_HEDGED = re.compile(r"(?i)\b(?:not|never|no\s+longer|unverified|whether|until|once|if|should|might|may|try)\b|n['’]t\b")


class Presented:
    """What this turn's evidence shows about something opened for the user."""

    def __init__(self) -> None:
        self.opened = self.window = self.looked = self.used = False
        self.page: Optional[bool] = None       # None: not checked; True: loaded clean; False: errors

    def observe(self, name: str, ok: bool, output: str, screen_changed: Optional[float] = None) -> None:
        text = str(output or "")
        if name == "open_application":
            if ok and not text.lstrip().startswith("Error") and ("Opened " in text or "Launched " in text):
                self.opened, self.looked, self.used = True, False, False
                self.window = "verified in the window list" in text
                self.page = (False if "3. Page loaded: NO" in text else
                             True if "3. Page loaded: yes" in text else None)
        elif not self.opened or not ok:
            return
        elif name in {"take_screenshot", "vision_qa"}:
            self.looked = True
        elif name == "computer_action" and screen_changed is not None:
            from agent.lean.evidence import SCREEN_UNCHANGED

            self.used = self.used or screen_changed >= SCREEN_UNCHANGED   # input reached it and the screen changed

    def unbacked(self, text: str) -> str:
        """The sentence claiming it works, or ''.

        Nothing this harness observes backs "it works" for something it opened: a launch, a clean load, a
        screenshot and even a screen change after input (owner, 26 November 2026: "screen changes alone are not
        proof") each show less than the outcome the user asked for. Such a reply goes back once to say which
        levels were verified; the user's confirmation is what verifies it works.
        """
        if not self.opened:
            return ""
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(text or "")):
            if sentence.strip() and _WORKS_CLAIM.search(sentence) and not _HEDGED.search(sentence):
                return sentence.strip()
        return ""

    def note(self, claim: str) -> str:
        page = {None: "not checked", True: "loaded with no errors", False: "FAILED: it has errors"}[self.page]
        return (f"You wrote \"{claim[:200]}\". What this turn shows: launch requested; window "
                f"{'verified' if self.window else 'not verified'}; page {page}; looked at with a screenshot: "
                f"{'yes' if self.looked else 'no'}; responded to input (the screen changed after it): "
                f"{'yes' if self.used else 'no'}. None of that shows it works as the user asked. Reply again saying "
                "exactly which of these you verified and what the screenshot showed, fix what failed if you can, "
                "and ask the user to try it.")
