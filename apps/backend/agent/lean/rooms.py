"""Rooms: direct chats with one agent, and group chats with several.

A room is backed by an ordinary EchoSpeak Session (thread), so history,
tool runs, and reload all use the existing durable records.
"""

from __future__ import annotations
from agent.atomic_replace import replace as atomic_replace

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from config import DATA_DIR

_STORE_PATH = Path(DATA_DIR) / "lean" / "rooms.json"


# How many turns members on a paid model get per message in a "Work together" group, until the owner picks another number.
DEFAULT_TURNS = 15


class Room(BaseModel):
    id: str
    name: str
    kind: str = "group"  # group | direct
    agent_ids: list[str] = Field(default_factory=list)
    thread_id: str
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    last_message_at: float = 0.0
    last_preview: str = ""
    # "reply": the chosen agent(s) answer once. "discussion" (shown as "Work
    # together"): the team discusses, assigns tasks, does them and keeps going
    # until the goal is verified done. max_messages limits the turns of members on a paid model.
    mode: str = "reply"
    max_messages: int = DEFAULT_TURNS


ROOM_MODES = {"reply", "discussion"}


def _clean_mode(mode: Optional[str]) -> str:
    value = str(mode or "reply").strip().lower()
    return value if value in ROOM_MODES else "reply"


def _clean_cap(value: Any) -> int:
    """Turn budget for a work-together room: 15–60. Values of 12 or less are the old
    discussion "stop after N messages" cap, so they get the default instead."""
    try:
        cap = int(value)
    except (TypeError, ValueError):
        return DEFAULT_TURNS
    return DEFAULT_TURNS if cap <= 12 else min(60, cap)


class RoomStore:
    def __init__(self, path: Path = _STORE_PATH) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._rooms: dict[str, Room] = {}
        if path.exists():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                for row in saved.get("rooms") or []:
                    room = Room(**row)
                    # Until 23 December 2026 (version 1) every room was saved with 30, chosen or not.
                    if int(saved.get("version") or 1) < 2 and room.max_messages == 30:
                        room.max_messages = DEFAULT_TURNS
                    self._rooms[room.id] = room
            except Exception:
                self._rooms = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"version": 2, "rooms": [r.model_dump() for r in self._rooms.values()]}, indent=2, ensure_ascii=False), encoding="utf-8")
        atomic_replace(temp, self.path)

    def list(self) -> list[Room]:
        with self._lock:
            rooms = [room.model_copy() for room in self._rooms.values()]
        rooms.sort(key=lambda r: max(r.last_message_at, r.updated_at), reverse=True)
        return rooms

    def get(self, room_id: str) -> Optional[Room]:
        with self._lock:
            room = self._rooms.get(room_id)
            return room.model_copy() if room else None

    def by_thread(self, thread_id: str) -> Optional[Room]:
        with self._lock:
            for room in self._rooms.values():
                if room.thread_id == thread_id:
                    return room.model_copy()
        return None

    def create(self, *, name: str, agent_ids: list[str], kind: str = "group", mode: str = "reply", max_messages: int = DEFAULT_TURNS) -> Room:
        from agent.threads import get_thread_manager

        agent_ids = [a for a in dict.fromkeys(str(x).strip() for x in agent_ids) if a]
        if not agent_ids:
            raise ValueError("A room needs at least one agent")
        kind = "direct" if kind == "direct" or len(agent_ids) == 1 and kind != "group" else "group"
        title = (name or "").strip()[:60] or "Group chat"
        thread = get_thread_manager().create_thread(title=title, source="room")
        room = Room(
            id=f"room_{uuid.uuid4().hex[:10]}", name=title, kind=kind, agent_ids=agent_ids, thread_id=thread.thread_id,
            mode=_clean_mode(mode), max_messages=_clean_cap(max_messages),
        )
        with self._lock:
            self._rooms[room.id] = room
            self._save()
        return room.model_copy()

    def direct(self, agent_id: str, name: str) -> Room:
        """The conversation where an agent messages the owner (check-ins, notes from other agents).

        An agent can have many conversations with the owner. This is the oldest one that was used, so its own
        messages keep landing in one place and never in a new chat the owner opened and left empty. It is
        created the first time it's needed.
        """
        with self._lock:
            own = [room for room in self._rooms.values() if room.kind == "direct" and room.agent_ids == [agent_id]]
            found = min(own, key=lambda room: (not room.last_message_at, room.created_at), default=None)
            if found is not None:
                return found.model_copy()
            return self.create(name=name, agent_ids=[agent_id], kind="direct")

    def answer_with(self, thread_id: str, agent_id: str, name: str = "") -> Optional[Room]:
        """Choose who answers in a conversation that already exists: one agent, or "" for the owner's own chat.

        The caller checks that nothing was said there yet (api/routes/lean.py). The conversation itself, its
        project and its settings stay as they are; only who answers changes.
        """
        with self._lock:
            before = dict(self._rooms)
            room = next((r for r in before.values() if r.thread_id == thread_id), None)
            if room is not None and room.kind != "direct":
                raise ValueError("A group chat's members are changed in the group")
            if not agent_id:
                if room is None:
                    return None
                del self._rooms[room.id]
            elif room is not None:
                room = room.model_copy(update={"agent_ids": [agent_id], "name": name[:60] or room.name, "updated_at": time.time()})
                self._rooms[room.id] = room
            else:
                room = Room(id=f"room_{uuid.uuid4().hex[:10]}", name=name[:60] or agent_id, kind="direct",
                            agent_ids=[agent_id], thread_id=thread_id)
                self._rooms[room.id] = room
            try:
                self._save()
            except Exception:
                self._rooms = before
                raise
            return room.model_copy() if agent_id else None

    def update(
        self,
        room_id: str,
        *,
        name: Optional[str] = None,
        agent_ids: Optional[list[str]] = None,
        mode: Optional[str] = None,
        max_messages: Optional[int] = None,
    ) -> Room:
        with self._lock:
            room = self._rooms.get(room_id)
            if room is None:
                raise KeyError(room_id)
            updates: dict[str, Any] = {"updated_at": time.time()}
            if name is not None and name.strip():
                updates["name"] = name.strip()[:60]
            if agent_ids is not None:
                ids = [a for a in dict.fromkeys(str(x).strip() for x in agent_ids) if a]
                if not ids:
                    raise ValueError("A room needs at least one agent")
                updates["agent_ids"] = ids
            if mode is not None:
                updates["mode"] = _clean_mode(mode)
            if max_messages is not None:
                updates["max_messages"] = _clean_cap(max_messages)
            room = room.model_copy(update=updates)
            self._rooms[room_id] = room
            self._save()
            return room.model_copy()

    def touch(self, room_id: str, preview: str) -> None:
        with self._lock:
            room = self._rooms.get(room_id)
            if room is None:
                return
            room.last_message_at = time.time()
            room.last_preview = re.sub(r"\s+", " ", preview or "").strip()[:140]
            self._save()

    def remove_for_session(self, thread_id: str) -> bool:
        with self._lock:
            room = next((r for r in self._rooms.values() if r.thread_id == thread_id), None)
            if room is None:
                return False
            del self._rooms[room.id]
            try:
                self._save()
            except Exception:
                self._rooms[room.id] = room
                raise
            return True


_STORE: Optional[RoomStore] = None
_STORE_LOCK = threading.Lock()


def get_room_store() -> RoomStore:
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = RoomStore()
        return _STORE


_MENTION = re.compile(r"(?<![\w@])@([A-Za-z][\w-]{0,39})")
# Plain-language ways of addressing the whole group, treated like @all. "Everyone" only when it speaks to the
# group: "write an email to everyone on the list" is a job for one agent, not a call to all of them.
_ALL = r"(?:everyone|everybody)"
_REPLY = (r"(?:answer|reply|respond|say|give|share|introduce|vote|pick|tell|weigh\s+in|chime\s+in|help|think|agree|explain|"
          r"suggest|check|look)")
_START = r"(?:^|[.!?\n][ \t]*)"
_EVERYONE = re.compile(
    r"\b(?:each of you|all of you|every one of you|you all|y'?all|both of you|all three of you)\b"
    # "Everyone, quick vote", "Everyone please answer", "Everyone what do you think?"
    rf"|{_START}{_ALL}(?=\s*(?:[,:;!?.\u2013\u2014-]|$)|\s+(?:please\s+)?(?:what|how|should|{_REPLY})\b)"
    # "Hi everyone!", "Hey everyone what do you think", not "hello to everyone" or "thanks everyone on the list"
    rf"|\b(?:hi|hey|hello|ok|okay|alright|thanks|thank you|welcome|morning|afternoon|evening)\s+{_ALL}\b"
    r"(?!\s+(?:who|on|in|at|from|for)\b)"
    # "What do you think, everyone?"
    rf"|,\s*{_ALL}[\s.!?]*$"
    # "What does everyone think?", "Can everyone introduce themselves?", "I want everyone to weigh in"
    rf"|\b(?:does|do|would|did)\s+{_ALL}(?:\s+here)?\s+(?:think|say|suggest|recommend|prefer)\b"
    rf"|\b(?:can|could|will|would|should|let|please)\s+{_ALL}(?:\s+(?:here|please))?\s+{_REPLY}\b"
    rf"|\b(?:want|need|like)\s+{_ALL}(?:\s+here)?\s+to\s+{_REPLY}\b"
    # "How is everyone doing?", "What's everyone's opinion?"
    rf"|\b(?:how|what)(?:['\u2019]s|\s+is|\s+are)\s+{_ALL}\b(?!\s+(?:who|on|in|at|from|for|else)\b)",
    re.IGNORECASE,
)


def mentioned_agents(message: str, candidates: list[Any]) -> list[Any]:
    """The agents a message calls with @, by whole name or id. Names can be several words ("@Plant Doctor", "@Bob (QA)"):
    the longest one wins at each @, so that never also calls an agent named Plant."""
    labels = sorted(((label.casefold(), agent.id) for agent in candidates for label in (agent.name.strip(), agent.id) if label),
                    key=lambda row: -len(row[0]))
    text = (message or "").casefold()
    found: set[str] = set()
    everyone = other = False
    for at in re.finditer(r"(?<![\w@])@", text):
        rest = text[at.end():]
        # A name ends where it ends: "@Jarvis" is not a call to an agent named Jar.
        called = next((agent_id for label, agent_id in labels
                       if rest.startswith(label) and not re.match(r"[\w-]", rest[len(label):])), "")
        if called:
            found.add(called)
        elif word := _MENTION.match(text, at.start()):
            everyone = everyone or word.group(1) in {"all", "everyone", "team"}
            other = True
    if everyone:
        return list(candidates)
    if found or other:
        return [agent for agent in candidates if agent.id in found]
    return list(candidates) if len(candidates) > 1 and _EVERYONE.search(message or "") else []
