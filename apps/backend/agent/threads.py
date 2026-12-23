"""
Thread persistence manager for multi-turn conversations.

Saves thread metadata (title, created, last_active, message_count, source)
to a JSON file. Threads are lightweight wrappers — the actual conversation
history lives in the durable Session store and the memory system.
"""

from __future__ import annotations
from agent.atomic_replace import replace as atomic_replace

import json
import hashlib
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional, Dict, List
from threading import Lock

from loguru import logger


@dataclass
class ThreadInfo:
    """Metadata for a conversation thread."""
    thread_id: str
    title: str = ""
    created_at: float = 0.0
    last_active_at: float = 0.0
    message_count: int = 0
    source: str = "web"  # web, discord, telegram, whatsapp, heartbeat, api
    workspace_id: str = ""
    pinned: bool = False
    archived: bool = False
    # Opaque creation identity used only to collapse transport retries.
    idempotency_key: str = ""
    creation_fingerprint: str = ""
    title_revision: int = 0
    auto_title_pending: bool = False
    auto_title_input_hash: str = ""
    # The surface and harness are independent of the selected model provider.
    # Old sessions remain native Chat sessions when these fields are absent.
    surface: str = "chat"
    agent_runtime: str = "echo"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ThreadInfo":
        # Only pass known fields
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        filtered = {k: v for k, v in data.items() if k in known}
        return cls(**filtered)


class ThreadManager:
    """Persistent thread metadata manager.

    Stores thread metadata in a JSON file at ``data/threads.json``.
    Thread IDs are passed to the agent via ``process_query(thread_id=...)``,
    which routes to the correct durable Session and memory partition.
    """

    def __init__(self, persist_path: Optional[Path] = None):
        if persist_path is None:
            try:
                from config import DATA_DIR
                persist_path = DATA_DIR / "threads.json"
            except ImportError:
                persist_path = Path("data/threads.json")
        self._path = persist_path
        self._lock = Lock()
        self._threads: Dict[str, ThreadInfo] = {}
        self._load()

    # ── Persistence ─────────────────────────────────────────────

    def _load(self) -> None:
        """Load threads from disk."""
        try:
            if self._path.exists():
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for tid, data in raw.items():
                        try:
                            self._threads[tid] = ThreadInfo.from_dict(data)
                        except Exception as exc:
                            self._fail_corrupt_threads(exc)
                logger.debug(f"Loaded {len(self._threads)} threads from {self._path}")
        except Exception as exc:
            if isinstance(exc, RuntimeError):
                raise
            self._fail_corrupt_threads(exc)

    def _fail_corrupt_threads(self, error: Exception) -> None:
        quarantine = self._path.parent / "corrupt-state" / f"threads-{int(time.time())}-{uuid.uuid4().hex[:8]}"
        note = "quarantine copy could not be created"
        try:
            quarantine.mkdir(parents=True, exist_ok=False)
            copy = quarantine / self._path.name
            if self._path.exists():
                shutil.copy2(self._path, copy)
            recovery = quarantine / "RECOVERY.txt"
            recovery.write_text(
                "EchoSpeak Session recovery\n\n"
                f"Authoritative file: {self._path}\nQuarantine copy: {copy}\nError: {error}\n\n"
                "Keep EchoSpeak stopped, repair or restore the authoritative JSON, then restart. "
                "The original file was not changed.\n",
                encoding="utf-8",
            )
            note = f"quarantine copy: {copy}; recovery guide: {recovery}"
        except Exception as quarantine_error:
            note = f"quarantine failed: {quarantine_error}"
        raise RuntimeError(
            f"Session registry is unreadable at {self._path}; the authoritative file was not overwritten; {note}. ({error})"
        ) from error

    def _save(self, *, strict: bool = False) -> None:
        """Persist threads to disk."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            data = {tid: t.to_dict() for tid, t in self._threads.items()}
            temp = self._path.with_suffix(self._path.suffix + ".tmp")
            with temp.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            atomic_replace(temp, self._path)
        except Exception as exc:
            if strict:
                raise
            logger.warning(f"Failed to save threads: {exc}")

    # ── CRUD ────────────────────────────────────────────────────

    def create_thread(
        self,
        title: str = "",
        source: str = "web",
        workspace_id: str = "",
        thread_id: Optional[str] = None,
        idempotency_key: str = "",
        idempotency_context: str = "",
        surface: str = "chat",
        agent_runtime: str = "echo",
    ) -> ThreadInfo:
        """Create a new conversation thread."""
        if surface not in {"chat", "code"} or agent_runtime != "echo":
            raise ValueError("Only the native Echo runtime can create EchoSpeak conversation threads")
        with self._lock:
            creation_key = str(idempotency_key or "").strip()
            creation_fingerprint = hashlib.sha256(
                json.dumps(
                    {
                        "title": (title or "New Session").strip() or "New Session",
                        "source": source,
                        "workspace_id": workspace_id,
                        "context": str(idempotency_context or ""),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            if creation_key:
                existing = next(
                    (
                        item for item in self._threads.values()
                        if item.idempotency_key == creation_key and item.source == source
                    ),
                    None,
                )
                if existing is not None:
                    if existing.surface != surface or existing.agent_runtime != agent_runtime:
                        raise ValueError("idempotency key was reused for a different surface or agent runtime")
                    if existing.creation_fingerprint and existing.creation_fingerprint != creation_fingerprint:
                        raise ValueError("idempotency key was reused with different Session creation parameters")
                    logger.info("Thread creation replay collapsed: {}", existing.thread_id)
                    return existing
            tid = thread_id or str(uuid.uuid4())
            now = time.time()
            thread = ThreadInfo(
                thread_id=tid,
                title=(title or "New Session").strip() or "New Session",
                created_at=now,
                last_active_at=now,
                message_count=0,
                source=source,
                workspace_id=workspace_id,
                idempotency_key=creation_key,
                creation_fingerprint=creation_fingerprint if creation_key else "",
                surface=surface,
                agent_runtime=agent_runtime,
            )
            self._threads[tid] = thread
            self._save()
            logger.info(f"Thread created: {tid} ({title})")
            return thread

    def add_missing(self, found: List[ThreadInfo]) -> int:
        """List conversations that are saved but have no entry here. An entry that exists is never changed."""
        with self._lock:
            new = {thread.thread_id: thread for thread in found if thread.thread_id not in self._threads}
            if new:
                self._threads.update(new)
                self._save()
                logger.info("Listed {} saved conversation(s) that had no entry", len(new))
            return len(new)

    def get_thread(self, thread_id: str) -> Optional[ThreadInfo]:
        """Get thread info by ID."""
        with self._lock:
            return self._threads.get(thread_id)

    def list_threads(
        self,
        include_archived: bool = False,
        source: Optional[str] = None,
        limit: int = 50,
    ) -> List[ThreadInfo]:
        """List threads, sorted by last_active descending."""
        with self._lock:
            threads = list(self._threads.values())

        if not include_archived:
            threads = [t for t in threads if not t.archived]
        if source:
            threads = [t for t in threads if t.source == source]

        threads.sort(key=lambda t: t.last_active_at, reverse=True)
        return threads[:limit]

    def touch_thread(self, thread_id: str, increment_messages: bool = True) -> None:
        """Update last_active timestamp and optionally increment message count."""
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread:
                thread.last_active_at = time.time()
                if increment_messages:
                    thread.message_count += 1
                self._save()

    def record_user_message(self, thread_id: str, message: str) -> Optional[ThreadInfo]:
        """Touch a Session and derive its initial title without another model call."""
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None:
                return None
            if thread.message_count == 0 and self._is_placeholder_title(thread.title):
                thread.title = self._title_from_message(message)
                thread.auto_title_pending = True
                thread.auto_title_input_hash = hashlib.sha256(message.encode()).hexdigest()
            thread.message_count += 1
            thread.last_active_at = time.time()
            self._save()
            return ThreadInfo.from_dict(thread.to_dict())

    def finish_auto_title(self, thread_id: str, title: Optional[str], revision: int) -> bool:
        with self._lock:
            thread = self._threads.get(thread_id)
            if not thread or not thread.auto_title_pending or thread.title_revision != revision:
                return False
            if title:
                thread.title = title[:100]
            thread.auto_title_pending = False
            self._save()
            return True

    @staticmethod
    def _is_placeholder_title(title: str) -> bool:
        value = str(title or "").strip()
        return not value or bool(re.fullmatch(r"(?:new|default)?\s*(?:session|thread)(?:\s+\d+)?", value, re.I))

    @staticmethod
    def _title_from_message(message: str) -> str:
        text = re.sub(r"[`#>*_]+", " ", str(message or ""))
        text = re.sub(r"\s+", " ", text).strip(" .,:;-\t\r\n")
        text = re.sub(r"^(?:(?:hi|hey|hello)[,!]?\s+)?(?:please\s+)?(?:can|could|would)\s+you\s+", "", text, flags=re.I)
        text = re.sub(r"^(?:please\s+)?(?:help me|tell me|explain|research|write|create|build|make)(?:\s+(?:about|with|how to))?\s+", "", text, flags=re.I)
        if not text:
            return "New Session"
        words = text.split()
        title = " ".join(words[:9])
        if len(title) > 64:
            title = title[:64].rsplit(" ", 1)[0] or title[:64]
        return title + ("…" if len(words) > 9 or len(text) > len(title) else "")

    def update_thread(
        self,
        thread_id: str,
        title: Optional[str] = None,
        pinned: Optional[bool] = None,
        archived: Optional[bool] = None,
    ) -> Optional[ThreadInfo]:
        """Update thread metadata."""
        with self._lock:
            thread = self._threads.get(thread_id)
            if not thread:
                return None
            if title is not None:
                thread.title = title
                thread.title_revision += 1
                thread.auto_title_pending = False
            if pinned is not None:
                thread.pinned = pinned
            if archived is not None:
                thread.archived = archived
            self._save()
            return thread

    def delete_thread(self, thread_id: str) -> bool:
        """Delete a thread by ID."""
        with self._lock:
            if thread_id in self._threads:
                record = self._threads.pop(thread_id)
                try:
                    self._save(strict=True)
                except Exception:
                    self._threads[thread_id] = record
                    raise
                logger.info(f"Thread deleted: {thread_id}")
                return True
            return False

    def get_or_create(
        self,
        thread_id: Optional[str] = None,
        title: str = "",
        source: str = "web",
        workspace_id: str = "",
    ) -> ThreadInfo:
        """Get existing thread or create a new one."""
        if thread_id:
            existing = self.get_thread(thread_id)
            if existing:
                return existing
        return self.create_thread(
            title=title,
            source=source,
            workspace_id=workspace_id,
            thread_id=thread_id,
        )


# ── Singleton ───────────────────────────────────────────────────────

_thread_manager: Optional[ThreadManager] = None


def get_thread_manager() -> ThreadManager:
    """Get or create the global ThreadManager instance."""
    global _thread_manager
    if _thread_manager is None:
        _thread_manager = ThreadManager()
    return _thread_manager
