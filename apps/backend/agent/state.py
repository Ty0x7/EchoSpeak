from __future__ import annotations

import atexit
import json
import os
import random
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path
from threading import RLock
from typing import Any, Optional

from loguru import logger
from pydantic import BaseModel, Field, model_validator

from agent.whole_text import whole_text

try:
    from config import DATA_DIR
except Exception:
    DATA_DIR = Path("data")

PHASE3_DIR = DATA_DIR / "phase3"
_PROCESS_LOCK_HANDLE = None
_PROCESS_LOCK_PATH: Optional[Path] = None
# Path-scoped write locks so concurrent file targets never share a fixed .tmp name race.
_PATH_WRITE_LOCKS: dict[str, threading.RLock] = {}
_PATH_WRITE_LOCKS_GUARD = threading.Lock()
APPROVALS_PATH = PHASE3_DIR / "approvals.json"
EXECUTIONS_PATH = PHASE3_DIR / "executions.json"
THREAD_STATE_PATH = PHASE3_DIR / "thread_state.json"
TRACE_DIR = PHASE3_DIR / "traces"

# Record kinds stored in state.db, and the item types the chat search indexes.
_RECORD_KINDS = ("approvals", "executions", "thread_state", "items", "tool_runs")
_SEARCHABLE_ITEMS = frozenset({"user_message", "assistant_message"})
_EVENTS_KEPT = 2000
# The record itself can't be stored, whatever the state of the disk, so saving it again can't help.
_UNSTORABLE = (ValueError, TypeError, OverflowError, sqlite3.DataError, sqlite3.IntegrityError)
_EXECUTION_TERMINAL_STATUS = {
    "complete": "complete", "completed": "complete", "failed": "failed",
    "cancelled": "cancelled", "canceled": "cancelled", "superseded": "superseded",
}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS records (
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    body TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);
CREATE INDEX IF NOT EXISTS records_session ON records(kind, session_id, created_at);
CREATE TABLE IF NOT EXISTS deleted_sessions (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS message_search USING fts5(
    text, item_id UNINDEXED, session_id UNINDEXED, turn_id UNINDEXED,
    role UNINDEXED, agent UNINDEXED, created_at UNINDEXED,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""

EXECUTION_STATES = frozenset({
    "ready",
    "needs_clarification",
    "needs_permission",
    "in_progress",
    "partially_complete",
    "blocked",
    "failed",
    "retryable",
    "cancelled",
    "complete",
})

ITEM_STATUSES = frozenset({
    "pending", "started", "streaming", "awaiting_approval", "complete",
    "partial", "blocked", "failed", "cancelled", "superseded",
})


class RuntimeItem(BaseModel):
    """Typed, turn-owned activity. Payload stays structured until presentation."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    project_id: str = ""
    session_id: str = "default"
    turn_id: str
    item_type: str
    status: str = "pending"
    payload: dict[str, Any] = Field(default_factory=dict)
    tool_run_id: str = ""
    model_id: str = ""
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ToolRunRecord(BaseModel):
    """Durable identity and terminal truth for one exact tool invocation."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    project_id: str = ""
    session_id: str = "default"
    turn_id: str
    item_id: str = ""
    tool_name: str
    action_id: str = ""
    approval_id: str = ""
    status: str = "started"
    execution_status: str = ""
    result_state: str = ""
    canonical_arguments: dict[str, Any] = Field(default_factory=dict)
    canonical_arguments_hash: str = ""
    outcome: dict[str, Any] = Field(default_factory=dict)
    verification: dict[str, Any] = Field(default_factory=dict)
    retry_of: str = ""
    requirement_id: str = ""
    attempt_id: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    completed_at: Optional[float] = None


class RuntimeEvent(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    project_id: str = ""
    session_id: str = "default"
    turn_id: str = ""
    item_id: str = ""
    tool_run_id: str = ""
    model_id: str = ""
    event_type: str
    status: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: float = Field(default_factory=time.time)


class ApprovalRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    thread_id: str = "default"
    session_id: str = "default"
    project_id: str = ""
    original_turn_id: str = ""
    tool_run_id: str = ""
    execution_id: Optional[str] = None
    # Immutable semantic lineage. Approval authority is still revalidated from
    # current runtime state; these fields identify the one TaskRun ledger that
    # must receive the eventual ToolOutcome.
    task_run_id: str = ""
    requirement_id: str = ""
    attempt_id: str = ""
    task_run_revision: int = 0
    model_binding_revision: int = 0
    status: str = "pending"
    tool: str
    kwargs: dict[str, Any] = Field(default_factory=dict)
    original_input: str = ""
    preview: str = ""
    summary: str = ""
    risk_level: str = "safe"
    policy_flags: list[str] = Field(default_factory=list)
    session_permissions: dict[str, bool] = Field(default_factory=dict)
    dry_run_available: bool = False
    source: str = "web"
    workspace_id: str = ""
    active_project_id: str = ""
    plan_state: Optional[dict[str, Any]] = None
    execution_context: dict[str, Any] = Field(default_factory=dict)
    action_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    plan_id: str = ""
    canonical_arguments_hash: str = ""
    required_capabilities: list[str] = Field(default_factory=list)
    permission_level: str = "modify"
    constraints: list[str] = Field(default_factory=list)
    policy_snapshot: dict[str, Any] = Field(default_factory=dict)
    # Optimistic-concurrency guard for filesystem mutations. This captures all
    # relevant source/destination identities and is rechecked before execution.
    source_precondition: dict[str, Any] = Field(default_factory=dict)
    retry_count: int = 0
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    decided_at: Optional[float] = None
    outcome_summary: str = ""


class ExecutionRecord(BaseModel):
    """One user Turn; the established name is retained for migration compatibility."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    kind: str = "query"
    thread_id: str = "default"
    session_id: str = "default"
    project_id: str = ""
    source: str = "web"
    status: str = "running"
    query: str = ""
    workspace_id: str = ""
    active_project_id: str = ""
    runtime_provider: str = ""
    model_id: str = ""
    model_snapshot: dict[str, Any] = Field(default_factory=dict)
    context_budget: dict[str, Any] = Field(default_factory=dict)
    intent: str = ""
    mode: str = "chat"
    phase: str = ""
    constraints: list[str] = Field(default_factory=list)
    verification: dict[str, Any] = Field(default_factory=dict)
    terminal_status: str = "started"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    completed_at: Optional[float] = None
    success: Optional[bool] = None
    response_preview: str = ""
    error: str = ""
    approvals: list[str] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)
    tool_latencies_ms: list[dict[str, Any]] = Field(default_factory=list)
    trace_id: Optional[str] = None
    evaluation: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Canonical semantic projection. Persist only typed structural output and
    # hashes; never model chain-of-thought or raw hidden reasoning.
    turn_interpretation: dict[str, Any] = Field(default_factory=dict)
    task_run_id: str = ""
    agent_decisions: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def is_terminal(self) -> bool:
        return (self.status in _EXECUTION_TERMINAL_STATUS or
                self.terminal_status in _EXECUTION_TERMINAL_STATUS)


class SessionModelBinding(BaseModel):
    """Durable selected-model authority for one Session.

    Global configuration supplies defaults and provider credentials only. Once
    created, this binding controls the exact provider/model used by the Session.
    """

    session_id: str
    provider_id: str
    model_id: str
    provider_configuration_id: str = "global-default"
    binding_revision: int = 1
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)

    @model_validator(mode="after")
    def validate_identity(self) -> "SessionModelBinding":
        self.session_id = str(self.session_id or "").strip()
        self.provider_id = str(self.provider_id or "").strip()
        self.model_id = str(self.model_id or "").strip()
        self.provider_configuration_id = str(
            self.provider_configuration_id or "global-default"
        ).strip()[:160]
        if not self.session_id or not self.provider_id or not self.model_id:
            raise ValueError("Session model binding requires session, provider, and model")
        if int(self.binding_revision or 0) < 1:
            raise ValueError("Session model binding revision must be positive")
        return self


class ToolResult(BaseModel):
    """Typed information returned by one governed tool execution.

    ToolOutcome remains the durable execution owner. This nested envelope
    separates machine-usable data/provenance from the legacy presentation
    string without creating another lifecycle or completion authority.
    """

    schema_version: int = 1
    data: dict[str, Any] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    observed_at: Optional[float] = None
    error_code: str = ""
    retryable: bool = False
    semantic_fingerprint: str = ""
    requirement_id: str = ""
    attempt_id: str = ""

    @model_validator(mode="after")
    def bound_result(self) -> "ToolResult":
        self.sources = [
            dict(item) for item in self.sources if isinstance(item, dict)
        ][:32]
        self.error_code = str(self.error_code or "")[:160]
        self.semantic_fingerprint = str(self.semantic_fingerprint or "")[:256]
        self.requirement_id = str(self.requirement_id or "")[:200]
        self.attempt_id = str(self.attempt_id or "")[:200]
        return self


class ToolOutcome(BaseModel):
    """Normalized result from the single runtime tool-authority boundary."""

    tool_name: str
    run_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    action_id: str = ""
    execution_id: str = ""
    project_id: str = ""
    session_id: str = "default"
    turn_id: str = ""
    success: bool = False
    status: str = "failed"
    execution_status: str = "error"
    result_state: str = ""
    output: str = ""
    error_code: str = ""
    error_message: str = ""
    retryable: bool = False
    policy_block: bool = False
    verification: dict[str, Any] = Field(default_factory=dict)
    provider: str = ""
    observed_at: Optional[float] = None
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    requirement_id: str = ""
    attempt_id: str = ""
    result: Optional[ToolResult] = None
    evidence_ids: list[str] = Field(default_factory=list)
    started_at: float = Field(default_factory=time.time)
    completed_at: float = Field(default_factory=time.time)

    @model_validator(mode="after")
    def normalize_status_axes(self) -> "ToolOutcome":
        from agent.retrieval_contracts import ExecutionStatus, ResultState, infer_result_state

        allowed_execution = {item.value for item in ExecutionStatus}
        allowed_result = {item.value for item in ResultState}
        legacy = str(self.status or "").casefold()
        if self.execution_status not in allowed_execution or (
            self.execution_status == ExecutionStatus.ERROR.value and self.success
        ):
            self.execution_status = (
                ExecutionStatus.SUCCESS.value if self.success
                else ExecutionStatus.CANCELLED.value if legacy in {"cancelled", "canceled", "interrupted"}
                else ExecutionStatus.BLOCKED.value if self.policy_block or legacy in {"blocked", "policy_block", "approval_required"}
                else ExecutionStatus.ERROR.value
            )
        if self.result_state not in allowed_result:
            self.result_state = infer_result_state(
                self.tool_name, self.output or self.error_message, success=self.success
            ).value
        if self.result is not None:
            if (
                self.requirement_id
                and self.result.requirement_id
                and self.requirement_id != self.result.requirement_id
            ):
                raise ValueError("ToolResult requirement identity conflicts with ToolOutcome")
            if (
                self.attempt_id
                and self.result.attempt_id
                and self.attempt_id != self.result.attempt_id
            ):
                raise ValueError("ToolResult attempt identity conflicts with ToolOutcome")
            self.requirement_id = self.requirement_id or self.result.requirement_id
            self.attempt_id = self.attempt_id or self.result.attempt_id
            self.error_code = self.error_code or self.result.error_code
            self.retryable = bool(self.retryable or self.result.retryable)
            self.observed_at = self.observed_at or self.result.observed_at
        else:
            verification = dict(self.verification or {})
            data = verification.get("structured_values")
            if not isinstance(data, dict):
                data = {}
            raw_sources = verification.get("sources")
            if not isinstance(raw_sources, list):
                raw_sources = verification.get("provenance")
            if isinstance(raw_sources, dict):
                raw_sources = [raw_sources]
            sources = [
                dict(item) for item in list(raw_sources or [])
                if isinstance(item, dict)
            ]
            query_plan = dict(verification.get("query_plan") or {})
            semantic_fingerprint = str(
                verification.get("semantic_fingerprint")
                or query_plan.get("query_plan_id")
                or ""
            )
            self.result = ToolResult(
                data=data,
                sources=sources,
                observed_at=self.observed_at,
                error_code=self.error_code,
                retryable=self.retryable,
                semantic_fingerprint=semantic_fingerprint,
                requirement_id=self.requirement_id,
                attempt_id=self.attempt_id,
            )
        return self

    def user_text(self) -> str:
        return self.output or self.error_message or self.status.replace("_", " ")


class ProjectLedgerEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: float = Field(default_factory=time.time)
    thread_id: str = "default"
    session_id: str = "default"
    project_id: str = ""
    project_path: str = ""
    objective: str = ""
    category: str = "action"
    summary: str = ""
    tool: str = ""
    workflow: str = ""
    status: str = "complete"
    success: Optional[bool] = None
    verified: bool = False
    execution_id: str = ""
    provenance: dict[str, Any] = Field(default_factory=dict)
    unresolved: str = ""


class ThreadSessionState(BaseModel):
    """Authoritative durable execution context for one conversation thread."""

    thread_id: str
    session_id: str = ""
    title: str = ""
    workspace_id: str = ""
    active_project_id: str = ""
    workspace_root: str = ""
    project_path: str = ""
    # Canonical semantic ownership is reference-only at Session scope.
    foreground_task_id: str = ""
    suspended_task_ids: list[str] = Field(default_factory=list)
    pending_approval_ids: list[str] = Field(default_factory=list)
    source_metadata: dict[str, Any] = Field(default_factory=dict)
    # The agent's checklist for its current or last request (agent/lean/task_list.py), so "continue" picks it up.
    task_list: dict[str, Any] = Field(default_factory=dict)
    semantic_schema_version: int = 0
    semantic_state_migrated_at: float = 0.0
    legacy_semantic_state: dict[str, Any] = Field(default_factory=dict)
    # Deprecated compatibility fields below are cleared during the TaskRun
    # migration and must not control a canonical post-8.0 Turn.
    objective: str = ""
    current_subject: str = ""
    mode: str = "chat"
    phase: str = ""
    required_capabilities: list[str] = Field(default_factory=list)
    available_capabilities: list[str] = Field(default_factory=list)
    allowed_tool_names: list[str] = Field(default_factory=list)
    permissions: dict[str, bool] = Field(default_factory=dict)
    constraints: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    completed_actions: list[dict[str, Any]] = Field(default_factory=list)
    pending_actions: list[dict[str, Any]] = Field(default_factory=list)
    failed_actions: list[dict[str, Any]] = Field(default_factory=list)
    plan_steps: list[dict[str, Any]] = Field(default_factory=list)
    retry_target: dict[str, Any] = Field(default_factory=dict)
    last_tool_outcome: dict[str, Any] = Field(default_factory=dict)
    operation_details: dict[str, Any] = Field(default_factory=dict)
    continuity_notice: str = ""
    execution_status: str = "ready"
    safest_next_action: str = ""
    current_execution_id: str = ""
    active_turn_id: str = ""
    selected_model_id: str = ""
    model_binding: Optional[SessionModelBinding] = None
    model_profile: dict[str, Any] = Field(default_factory=dict)
    context_budget: dict[str, Any] = Field(default_factory=dict)
    unfinished_workflow: dict[str, Any] = Field(default_factory=dict)
    # Read-compatible v7 projection only. Canonical continuation now belongs to
    # TaskRun arbitration and is never resumed from this dictionary.
    active_continuation: dict[str, Any] = Field(default_factory=dict)
    # Assistant-offered next action awaiting user confirmation (not an approval gate).
    # Shape: origin_execution_id, kind, action, subject, status, assistant_text, created_at
    pending_offered_action: dict[str, Any] = Field(default_factory=dict)
    # Last assistant checkable claim for verify/double-check follow-ups (not offered actions).
    # Shape: text, subject, origin_execution_id, provisional, created_at
    last_assistant_claim: dict[str, Any] = Field(default_factory=dict)
    # User-authored follow-ups waiting to enter the ordinary canonical Chat
    # pipeline. Session owns this input queue; it is not a TaskRun scheduler.
    queued_turns: list[dict[str, Any]] = Field(default_factory=list)
    # Set by Stop, cleared by the owner's next message or "Run next": queued follow-ups
    # never start by themselves after a Stop, even after a reconnect or restart.
    queue_paused: bool = False
    # Claims whose follow-up went back to the queue, so a repeated put-back can't queue it twice.
    returned_claims: list[str] = Field(default_factory=list)
    # Owner inbox choice, tied to the exact Code activity it acknowledged.
    code_inbox: dict[str, str] = Field(default_factory=dict)
    pending_approval_id: str = ""
    last_execution_id: str = ""
    last_trace_id: str = ""
    runtime_provider: str = ""
    intent: str = ""
    verification: dict[str, Any] = Field(default_factory=dict)
    terminal_status: str = "started"
    ledger: list[ProjectLedgerEntry] = Field(default_factory=list)
    updated_at: float = Field(default_factory=time.time)


def _acquire_phase3_process_lock(root: Path) -> None:
    """Enforce a single backend writer for durable phase3 JSON (desktop single-process rule).

    Atomic rename alone does not prevent two processes from last-writer-wins clobbering
    thread_state / tool_runs. Hold an exclusive lock file for the process lifetime.
    """
    global _PROCESS_LOCK_HANDLE, _PROCESS_LOCK_PATH
    if _PROCESS_LOCK_HANDLE is not None:
        return
    lock_path = Path(root) / ".echospeak_state.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            handle.write("0")
            handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        handle.seek(0)
        handle.truncate()
        handle.write(f"pid={os.getpid()}\nstarted={time.time()}\n")
        handle.flush()
        _PROCESS_LOCK_HANDLE = handle
        _PROCESS_LOCK_PATH = lock_path

        def _release() -> None:
            global _PROCESS_LOCK_HANDLE
            try:
                if _PROCESS_LOCK_HANDLE is not None:
                    if os.name == "nt":
                        import msvcrt

                        _PROCESS_LOCK_HANDLE.seek(0)
                        msvcrt.locking(_PROCESS_LOCK_HANDLE.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(_PROCESS_LOCK_HANDLE.fileno(), fcntl.LOCK_UN)
                    _PROCESS_LOCK_HANDLE.close()
            except Exception:
                pass
            _PROCESS_LOCK_HANDLE = None

        atexit.register(_release)
    except Exception as exc:
        try:
            handle.close()
        except Exception:
            pass
        # Fail closed for multi-writer: second process must not share durable maps.
        raise RuntimeError(
            f"EchoSpeak durable state is already locked by another process ({lock_path}). "
            f"Run a single backend instance. ({exc})"
        ) from exc


class StateStore:
    def __init__(self, root: Optional[Path] = None) -> None:
        self._lock = RLock()
        self.root = Path(root or PHASE3_DIR)
        self.approvals_path = self.root / "approvals.json"
        self.executions_path = self.root / "executions.json"
        self.thread_state_path = self.root / "thread_state.json"
        self.trace_dir = self.root / "traces"
        self.items_path = self.root / "items.json"
        self.tool_runs_path = self.root / "tool_runs.json"
        self.events_path = self.root / "events.json"
        self.schema_path = self.root / "runtime_schema.json"
        self.quarantine_path = self.root / "quarantine.json"
        self.root.mkdir(parents=True, exist_ok=True)
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        # Skip lock in pytest / explicit multi-writer test harnesses.
        if not os.environ.get("ECHOSPEAK_ALLOW_MULTI_WRITER"):
            try:
                _acquire_phase3_process_lock(self.root)
            except RuntimeError:
                # Re-raise clearly for operators; tests set ECHOSPEAK_ALLOW_MULTI_WRITER.
                if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
                    pass
                else:
                    raise
        self._backup_legacy_state_once()
        self._approvals: dict[str, ApprovalRecord] = {}
        self._executions: dict[str, ExecutionRecord] = {}
        self._thread_state: dict[str, ThreadSessionState] = {}
        self._items: dict[str, RuntimeItem] = {}
        self._tool_runs: dict[str, ToolRunRecord] = {}
        self._events: list[RuntimeEvent] = []
        self._quarantine: list[dict[str, Any]] = []
        # SQLite holds the records; the dicts above are the in-memory working set.
        self.db_path = self.root / "state.db"
        self._db_lock = threading.RLock()
        self._db: Optional[sqlite3.Connection] = None
        # Last JSON written per (kind, id), so a persist only touches changed rows.
        self._saved: dict[str, dict[str, str]] = {kind: {} for kind in _RECORD_KINDS}
        # Per (kind, id), the JSON of a write that didn't land ("" for a removal). The next save that works
        # writes these records (see _retry_unsaved). Like the maps above, only touched while holding self._lock.
        self._unsaved: dict[tuple[str, str], str] = {}
        # Records that can't be written as JSON. Logged once; a general save passes over them until they can.
        self._set_aside: set[tuple[str, str]] = set()
        self._events_saved = 0
        self._open_db()
        self._deleted_sessions = {row[0] for row in self._db.execute("SELECT id FROM deleted_sessions")}
        self._load_all()
        from agent.coordination import Coordinator
        self.coordination = Coordinator(self)

    def _backup_legacy_state_once(self) -> None:
        """Back up durable records before the first ownership-schema migration."""
        if self.schema_path.exists():
            return
        candidates = [self.root / name for name in ("approvals.json", "executions.json", "thread_state.json")]
        existing = [path for path in candidates if path.exists()]
        if existing:
            backup = self.root / "migration-backups" / str(int(time.time()))
            backup.mkdir(parents=True, exist_ok=True)
            for path in existing:
                shutil.copy2(path, backup / path.name)
        self.schema_path.write_text(
            json.dumps({"version": 2, "migrated_at": time.time()}, indent=2) + "\n",
            encoding="utf-8",
        )

    def _read_json(self, path: Path) -> Any:
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._fail_corrupt_state(path, exc, kind="parse/read")

    def _fail_corrupt_state(self, path: Path, error: Exception, *, kind: str) -> None:
        """Preserve one bad authority file, write recovery guidance, then stop."""
        quarantine_dir = self.root / "corrupt-state" / f"{int(time.time())}-{uuid.uuid4().hex[:8]}"
        quarantine_copy = quarantine_dir / path.name
        diagnostic = quarantine_dir / "RECOVERY.txt"
        quarantine_note = "quarantine copy could not be created"
        try:
            quarantine_dir.mkdir(parents=True, exist_ok=False)
            shutil.copy2(path, quarantine_copy)
            diagnostic.write_text(
                "EchoSpeak durable-state recovery\n\n"
                f"Authoritative file: {path}\nQuarantine copy: {quarantine_copy}\n"
                f"Failure class: {kind}\nError: {error}\n\nManual recovery:\n"
                "1. Keep the backend stopped.\n"
                "2. Repair the authoritative file as valid schema-compatible JSON, or restore the matching file from migration-backups.\n"
                "3. Keep this quarantine directory until the recovered state has been inspected.\n"
                "4. Restart one backend instance.\n",
                encoding="utf-8",
            )
            quarantine_note = f"quarantine copy: {quarantine_copy}; recovery guide: {diagnostic}"
        except Exception as quarantine_exc:
            quarantine_note = f"quarantine failed: {quarantine_exc}"
        raise RuntimeError(
            f"EchoSpeak durable state is unreadable: {path}. "
            f"The authoritative file was not overwritten; {quarantine_note}. "
            f"Restore or repair it before restarting. ({error})"
        ) from error

    def _require_mapping(self, path: Path, payload: Any) -> dict[str, Any]:
        if isinstance(payload, dict):
            return payload
        self._fail_corrupt_state(path, ValueError("authoritative JSON root must be an object"), kind="schema")
        raise AssertionError("unreachable")

    @staticmethod
    def _path_write_lock(path: Path) -> threading.RLock:
        key = str(path.resolve()) if path.exists() or path.parent.exists() else str(path)
        with _PATH_WRITE_LOCKS_GUARD:
            lock = _PATH_WRITE_LOCKS.get(key)
            if lock is None:
                lock = threading.RLock()
                _PATH_WRITE_LOCKS[key] = lock
            return lock

    def _write_json(self, path: Path, payload: Any) -> None:
        """Windows-safe atomic JSON replace with unique temps and bounded retry.

        Fixed ``.json.tmp`` names lose races under concurrent writers and Windows
        scanners. Keep the previous valid destination if replacement fails.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        serialized = whole_text(json.dumps(payload, indent=2, ensure_ascii=False)) + "\n"
        store_id = id(self)
        max_attempts = 8
        last_error: Optional[Exception] = None
        with self._path_write_lock(path):
            for attempt in range(1, max_attempts + 1):
                temp = path.with_name(
                    f".{path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.{uuid.uuid4().hex[:8]}.tmp"
                )
                try:
                    with temp.open("w", encoding="utf-8", newline="\n") as handle:
                        handle.write(serialized)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temp, path)
                    if attempt > 1:
                        logger.info(
                            "Durable JSON replace recovered path={} pid={} thread={} store={} attempt={}",
                            path,
                            os.getpid(),
                            threading.get_ident(),
                            store_id,
                            attempt,
                        )
                    return
                except PermissionError as exc:
                    last_error = exc
                    logger.warning(
                        "Durable JSON replace sharing violation path={} pid={} thread={} store={} "
                        "attempt={}/{} reason={}",
                        path,
                        os.getpid(),
                        threading.get_ident(),
                        store_id,
                        attempt,
                        max_attempts,
                        exc,
                    )
                    time.sleep(min(0.05 * (2 ** (attempt - 1)), 0.8) + random.uniform(0.0, 0.05))
                except OSError as exc:
                    last_error = exc
                    # WinError 5 / 32 / 33 (access denied / sharing / lock violation)
                    winerr = getattr(exc, "winerror", None)
                    if winerr in {5, 32, 33} or getattr(exc, "errno", None) in {13, 11}:
                        logger.warning(
                            "Durable JSON replace OS retry path={} pid={} thread={} store={} "
                            "attempt={}/{} winerror={} errno={} reason={}",
                            path,
                            os.getpid(),
                            threading.get_ident(),
                            store_id,
                            attempt,
                            max_attempts,
                            winerr,
                            getattr(exc, "errno", None),
                            exc,
                        )
                        time.sleep(min(0.05 * (2 ** (attempt - 1)), 0.8) + random.uniform(0.0, 0.05))
                    else:
                        raise
                finally:
                    if temp.exists():
                        try:
                            temp.unlink()
                        except OSError:
                            pass
            # Leave previous valid file intact; surface failure so the turn cannot
            # silently claim durable progress that never landed.
            raise RuntimeError(
                f"Failed to persist durable state to {path} after {max_attempts} attempts "
                f"(pid={os.getpid()} thread={threading.get_ident()} store={store_id}): {last_error}"
            ) from last_error

    # ── SQLite storage ──────────────────────────────────────────────────
    def _open_db(self) -> None:
        try:
            db = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.executescript(_SCHEMA)
            db.execute("SELECT count(*) FROM records").fetchone()
        except sqlite3.DatabaseError as exc:
            self._fail_corrupt_state(self.db_path, exc, kind="SQLite open")
            raise
        self._db = db

    def _meta(self, key: str) -> str:
        with self._db_lock:
            row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row else ""

    def _db_raw(self) -> dict[str, Any]:
        raw: dict[str, Any] = {kind: {} for kind in _RECORD_KINDS}
        with self._db_lock:
            for kind, record_id, body in self._db.execute("SELECT kind, id, body FROM records"):
                if kind in raw:
                    raw[kind][record_id] = json.loads(body)
            raw["events"] = [json.loads(body) for (body,) in self._db.execute("SELECT body FROM events ORDER BY seq")]
        return raw

    def _json_raw(self) -> dict[str, Any]:
        paths = {
            "approvals": self.approvals_path,
            "executions": self.executions_path,
            "thread_state": self.thread_state_path,
            "items": self.items_path,
            "tool_runs": self.tool_runs_path,
        }
        raw: dict[str, Any] = {kind: self._require_mapping(path, self._read_json(path)) for kind, path in paths.items()}
        events_raw = self._read_json(self.events_path)
        if self.events_path.exists() and not isinstance(events_raw, list):
            self._fail_corrupt_state(
                self.events_path,
                ValueError("authoritative event JSON root must be an array"),
                kind="RuntimeEvent schema",
            )
        raw["events"] = events_raw if isinstance(events_raw, list) else []
        return raw

    def _persist_records(self, kind: str, mapping: dict[str, Any], ids: Optional[list[str]] = None) -> None:
        """Write the records that changed since the last persist (only ``ids`` if given), then what an
        earlier failed write left behind."""
        saved = self._saved[kind]
        keys = list(ids) if ids is not None else list(mapping.keys())
        upserts: list[tuple[str, str, str, float, str]] = []
        unwritable: Optional[Exception] = None
        for key in keys:
            record = mapping.get(key)
            if record is None:
                continue
            try:
                row = self._record_row(kind, key, record)
            except _UNSTORABLE as exc:
                if (kind, key) not in self._set_aside:
                    self._set_aside.add((kind, key))
                    logger.warning("State record {} {!r} can't be saved ({}) and is set aside", kind, key, type(exc).__name__)
                    unwritable = exc
                elif ids is not None:
                    unwritable = exc
                continue
            self._set_aside.discard((kind, key))
            # A general save leaves a record that failed as it is now to _retry_unsaved, so it can't fail this one.
            if saved.get(key) == row[4] or (ids is None and self._unsaved.get((kind, key)) == row[4]):
                continue
            upserts.append(row)
        removed = [key for key in saved if key not in mapping] if ids is None else []
        if upserts or removed:
            self._write_records(kind, upserts, removed)
        if self._unsaved:
            self._retry_unsaved()
        if unwritable is not None:
            raise unwritable  # after the others are safe

    @staticmethod
    def _body(record: BaseModel) -> str:
        """A record or event as the JSON that is saved. Half a character in its text is replaced here, and in
        the record itself, so the running app shows what a restart will."""
        raw = json.dumps(record.model_dump(), ensure_ascii=False)
        body = whole_text(raw)
        if body != raw:
            clean = type(record)(**json.loads(body))
            for field in type(record).model_fields:
                setattr(record, field, getattr(clean, field))
        return body

    @classmethod
    def _record_row(cls, kind: str, key: str, record: Any) -> tuple[str, str, str, float, str]:
        body = cls._body(record)
        owner = str(getattr(record, "session_id", "") or getattr(record, "thread_id", "") or "")
        return (kind, key, owner, float(getattr(record, "created_at", 0.0) or 0.0), body)

    def _write_records(self, kind: str, upserts: list[tuple[str, str, str, float, str]], removed: list[str]) -> None:
        """One transaction. The records count as saved only once it has committed."""
        saved = self._saved[kind]
        self._unsaved.update({(kind, row[1]): row[4] for row in upserts})
        self._unsaved.update({(kind, key): "" for key in removed})
        with self._db_lock, self._db:
            self._db.executemany(
                "INSERT INTO records(kind, id, session_id, created_at, body) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(kind, id) DO UPDATE SET session_id = excluded.session_id, body = excluded.body",
                upserts,
            )
            for key in removed:
                self._db.execute("DELETE FROM records WHERE kind = ? AND id = ?", (kind, key))
            if kind == "items":
                self._index_messages([row[1] for row in upserts], removed)
        for row in upserts:
            saved[row[1]] = row[4]
            self._unsaved.pop((kind, row[1]), None)
        for key in removed:
            saved.pop(key, None)
            self._unsaved.pop((kind, key), None)

    def _retry_unsaved(self) -> None:
        """Write the records an earlier failure left behind, of every kind, as they are now.

        Called after a save that worked. One transaction each, and never an error for the caller, whose own
        records are safe: a record that fails again goes to the back of the line for the next save.
        """
        maps = self._record_maps()
        for kind, key in list(self._unsaved):
            self._unsaved.pop((kind, key), None)
            saved, record, row = self._saved[kind], maps[kind].get(key), None
            try:
                if record is not None:
                    row = self._record_row(kind, key, record)
                    if saved.get(key) != row[4]:
                        self._write_records(kind, [row], [])
                elif key in saved:
                    self._write_records(kind, [], [key])
            except _UNSTORABLE as exc:
                self._unsaved.pop((kind, key), None)
                if row is not None:
                    saved[key] = row[4]  # not tried again until it changes
                logger.warning("State record {} {!r} can't be saved ({}) and is set aside", kind, key, type(exc).__name__)
            except sqlite3.Error as exc:
                logger.debug("State record {} {} still not saved: {}", kind, key, exc)
                return

    def _index_messages(self, changed: list[str], removed: list[str]) -> None:
        """Keep the full-text index of chat messages in step with the items table."""
        for key in [*changed, *removed]:
            self._db.execute("DELETE FROM message_search WHERE item_id = ?", (key,))
        for key in changed:
            item = self._items.get(key)
            if item is None or item.item_type not in _SEARCHABLE_ITEMS:
                continue
            text = str((item.payload or {}).get("text") or "").strip()
            if not text:
                continue
            role = "user" if item.item_type == "user_message" else "assistant"
            agent = str((item.payload or {}).get("agent_name") or "")
            self._db.execute(
                "INSERT INTO message_search(text, item_id, session_id, turn_id, role, agent, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (text, key, item.session_id, item.turn_id, role, agent, item.created_at),
            )

    def _persist_events(self) -> None:
        new = self._events[self._events_saved:]
        if not new:
            return
        with self._db_lock, self._db:
            for event in new:
                try:
                    self._db.execute("INSERT INTO events(body) VALUES (?)", (self._body(event),))
                except _UNSTORABLE as exc:
                    logger.warning("State event {} {!r} can't be saved ({}) and is set aside",
                                   event.event_type, event.id, type(exc).__name__)
            self._db.execute(
                "DELETE FROM events WHERE seq <= (SELECT seq FROM events ORDER BY seq DESC LIMIT 1 OFFSET ?)",
                (_EVENTS_KEPT,),
            )
        self._events_saved = len(self._events)
        if len(self._events) > _EVENTS_KEPT * 2:
            self._events = self._events[-_EVENTS_KEPT:]
            self._events_saved = len(self._events)

    def search_messages(self, query: str, *, limit: int = 20, session_id: str = "", any_term: bool = False) -> list[dict[str, Any]]:
        """Full-text search over every saved chat message, best matches first.

        By default every word must match; ``any_term`` ranks messages matching any of them.
        """
        terms = re.findall(r"\w+", str(query or ""), flags=re.UNICODE)
        if not terms:
            return []
        if any_term:
            match = " OR ".join(f'"{term}"' for term in terms)
        else:
            # Quote each word and prefix-match the last one, so typing "deplo" finds "deploy".
            match = " ".join([*(f'"{term}"' for term in terms[:-1]), f'"{terms[-1]}"*'])
        sql = (
            "SELECT item_id, session_id, turn_id, role, agent, created_at, "
            "snippet(message_search, 0, '[', ']', ' … ', 12) FROM message_search WHERE message_search MATCH ?"
        )
        params: list[Any] = [match]
        if session_id:
            sql += " AND session_id = ?"
            params.append(session_id)
        sql += " ORDER BY rank LIMIT ?"
        params.append(max(1, min(int(limit or 20), 100)))
        try:
            with self._db_lock:
                rows = self._db.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            logger.debug("Message search failed for {!r}: {}", query, exc)
            return []
        return [
            {"item_id": r[0], "session_id": r[1], "turn_id": r[2], "role": r[3], "agent": r[4],
             "created_at": r[5], "snippet": r[6]}
            for r in rows
        ]

    def _load_all(self) -> None:
        imported = self._meta("imported_json") == "1"
        raw = self._db_raw() if imported else self._json_raw()
        if self._deleted_sessions:
            for kind in _RECORD_KINDS:
                raw[kind] = {key: value for key, value in raw[kind].items()
                             if value.get("session_id") not in self._deleted_sessions
                             and value.get("thread_id") not in self._deleted_sessions}
            raw["events"] = [value for value in raw["events"] if value.get("session_id") not in self._deleted_sessions]
        source = self.db_path if imported else None
        approvals_raw = raw["approvals"]
        for approval_id, data in approvals_raw.items():
            try:
                record = ApprovalRecord(**data)
                if record.id != approval_id:
                    raise ValueError("ApprovalRecord id does not match its authority key")
                self._approvals[approval_id] = record
            except Exception as exc:
                self._fail_corrupt_state(source or self.approvals_path, exc, kind=f"ApprovalRecord schema ({approval_id})")
        executions_raw = raw["executions"]
        for execution_id, data in executions_raw.items():
            try:
                record = ExecutionRecord(**data)
                if record.id != execution_id:
                    raise ValueError("ExecutionRecord id does not match its authority key")
                self._executions[execution_id] = record
            except Exception as exc:
                self._fail_corrupt_state(source or self.executions_path, exc, kind=f"ExecutionRecord schema ({execution_id})")
        thread_raw = raw["thread_state"]
        for thread_id, data in thread_raw.items():
            try:
                state = ThreadSessionState(**data)
                if state.thread_id != thread_id:
                    raise ValueError("ThreadSessionState id does not match its authority key")
                self._thread_state[thread_id] = state
            except Exception as exc:
                self._fail_corrupt_state(source or self.thread_state_path, exc, kind=f"ThreadSessionState schema ({thread_id})")
        items_raw = raw["items"]
        for key, data in items_raw.items():
            try:
                record = RuntimeItem(**data)
                if record.id != key:
                    raise ValueError("RuntimeItem id does not match its authority key")
                self._items[key] = record
            except Exception as exc:
                self._fail_corrupt_state(source or self.items_path, exc, kind=f"RuntimeItem schema ({key})")
        tool_runs_raw = raw["tool_runs"]
        for key, data in tool_runs_raw.items():
            try:
                record = ToolRunRecord(**data)
                if record.id != key:
                    raise ValueError("ToolRunRecord id does not match its authority key")
                self._tool_runs[key] = record
            except Exception as exc:
                self._fail_corrupt_state(source or self.tool_runs_path, exc, kind=f"ToolRunRecord schema ({key})")
        for data in raw["events"]:
            try:
                self._events.append(RuntimeEvent(**data))
            except Exception as exc:
                self._fail_corrupt_state(source or self.events_path, exc, kind="RuntimeEvent schema")
        if imported:
            for kind in _RECORD_KINDS:
                self._saved[kind] = {key: json.dumps(value, ensure_ascii=False) for key, value in raw[kind].items()}
            self._events_saved = len(self._events)
        else:
            # First start on SQLite: copy the JSON records in once. The JSON
            # files stay where they are as a fallback copy.
            for kind, mapping in self._record_maps().items():
                self._persist_records(kind, mapping)
            self._persist_events()
            with self._db_lock, self._db:
                self._db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('imported_json', '1')")
            if any(raw[kind] for kind in _RECORD_KINDS):
                logger.info("Moved durable state from JSON files to {}", self.db_path)
        self._clear_legacy_implicit_self_scope()

    def _record_maps(self) -> dict[str, dict[str, Any]]:
        return {
            "approvals": self._approvals,
            "executions": self._executions,
            "thread_state": self._thread_state,
            "items": self._items,
            "tool_runs": self._tool_runs,
        }

    def _clear_legacy_implicit_self_scope(self) -> None:
        """Remove the old FILE_TOOL_ROOT-as-Project leak without touching real Projects."""
        try:
            repo_root = Path(__file__).resolve().parents[3]
        except Exception:
            return
        changed = False
        approvals_changed = False
        for state in self._thread_state.values():
            if state.active_project_id:
                continue
            raw_path = str(state.project_path or state.workspace_root or "").strip()
            if not raw_path:
                continue
            try:
                is_self_root = Path(raw_path).expanduser().resolve() == repo_root
            except Exception:
                is_self_root = False
            if not is_self_root:
                continue
            approval_id = str(state.pending_approval_id or "").strip()
            approval = self._approvals.get(approval_id) if approval_id else None
            if approval is not None and approval.status == "pending":
                approval.status = "canceled"
                approval.outcome_summary = "Canceled during migration: Session had an implicit EchoSpeak repository scope"
                approval.updated_at = approval.decided_at = time.time()
                approvals_changed = True
            state.project_path = ""
            state.workspace_root = ""
            state.pending_approval_id = ""
            state.pending_actions = []
            state.retry_target = {}
            state.unfinished_workflow = {}
            state.execution_status = "ready"
            state.safest_next_action = ""
            state.updated_at = time.time()
            changed = True
        if approvals_changed:
            self._persist_approvals()
        if changed:
            self._persist_thread_state()

    def _persist_approvals(self) -> None:
        self._persist_records("approvals", self._approvals)

    def _persist_executions(self) -> None:
        self._persist_records("executions", self._executions)

    def _persist_thread_state(self) -> None:
        self._persist_records("thread_state", self._thread_state)

    def _persist_runtime_activity(self, *, item_ids: Optional[list[str]] = None,
                                  tool_run_ids: Optional[list[str]] = None) -> None:
        self._persist_records("items", self._items, item_ids)
        self._persist_records("tool_runs", self._tool_runs, tool_run_ids)
        self._persist_events()

    def add_item(self, *, turn_id: str, item_type: str, status: str = "pending",
                 payload: Optional[dict[str, Any]] = None, session_id: str = "default",
                 project_id: str = "", tool_run_id: str = "", model_id: str = "", item_id: str = "") -> RuntimeItem:
        if status not in ITEM_STATUSES:
            status = "failed"
        item = RuntimeItem(turn_id=turn_id, item_type=item_type, status=status, payload=payload or {},
                           session_id=session_id or "default", project_id=project_id,
                           tool_run_id=tool_run_id, model_id=model_id)
        with self._lock:
            self._require_live_session(session_id)
            if item_id:
                existing = self._items.get(item_id)
                if existing:
                    if existing.session_id != session_id or existing.turn_id != turn_id:
                        raise PermissionError("Item identity belongs to another turn")
                    return RuntimeItem(**existing.model_dump())
                item.id = item_id
            self._items[item.id] = item
            self._events.append(RuntimeEvent(project_id=project_id, session_id=item.session_id,
                                             turn_id=turn_id, item_id=item.id, tool_run_id=tool_run_id,
                                             model_id=model_id, event_type=f"item.{item_type}",
                                             status=status, payload=item.payload))
            self._persist_runtime_activity(item_ids=[item.id], tool_run_ids=[])
        return RuntimeItem(**item.model_dump())

    def discard_turn(self, turn_id: str) -> bool:
        """Remove one finished turn and what it recorded (an Echo check-in that had nothing to say).

        Only finished turns go; the chat's search index follows the removed items.
        """
        with self._lock:
            record = self._executions.get(turn_id)
            if record is None or record.status not in {"completed", "failed", "canceled", "superseded"}:
                return False
            self._executions.pop(turn_id, None)
            # Noted before the first write, so a failure there doesn't leave the other removals undone.
            self._unsaved["executions", turn_id] = ""
            for key in [key for key, item in self._items.items() if item.turn_id == turn_id]:
                self._items.pop(key, None)
                self._unsaved["items", key] = ""
            for key in [key for key, run in self._tool_runs.items() if run.turn_id == turn_id]:
                self._tool_runs.pop(key, None)
                self._unsaved["tool_runs", key] = ""
            state = self._thread_state.get(record.thread_id)
            if state is not None and turn_id in {state.current_execution_id, state.active_turn_id}:
                state.current_execution_id = state.active_turn_id = ""
                self._persist_records("thread_state", self._thread_state, [record.thread_id])
            self._persist_records("executions", self._executions)
            self._persist_records("items", self._items)
            self._persist_records("tool_runs", self._tool_runs)
        return True

    # Terminal ToolRun statuses — once set, finish_tool_run is idempotent.
    TOOL_RUN_TERMINAL = frozenset({
        "complete", "completed", "success", "failed", "error",
        "blocked", "cancelled", "canceled", "interrupted",
        "approval_required", "policy_block",
    })

    def create_tool_run(self, *, turn_id: str, tool_name: str, session_id: str = "default",
                        project_id: str = "", run_id: str = "", item_id: str = "",
                        canonical_arguments: Optional[dict[str, Any]] = None,
                        canonical_arguments_hash: str = "", action_id: str = "",
                        approval_id: str = "", retry_of: str = "",
                        requirement_id: str = "", attempt_id: str = "") -> ToolRunRecord:
        rid = str(run_id or "").strip() or str(uuid.uuid4())
        with self._lock:
            self._require_live_session(session_id)
            existing = self._tool_runs.get(rid)
            if existing is not None:
                # Never re-open a terminal ToolRun (trailing start after end).
                if str(existing.status or "").lower() in self.TOOL_RUN_TERMINAL:
                    return ToolRunRecord(**existing.model_dump())
                # Already started: keep first record identity.
                return ToolRunRecord(**existing.model_dump())
            record = ToolRunRecord(id=rid, turn_id=turn_id, tool_name=tool_name,
                                   session_id=session_id or "default", project_id=project_id, item_id=item_id,
                                   canonical_arguments=canonical_arguments or {},
                                   canonical_arguments_hash=canonical_arguments_hash, action_id=action_id,
                                   approval_id=approval_id, retry_of=retry_of,
                                   requirement_id=requirement_id, attempt_id=attempt_id)
            self._tool_runs[record.id] = record
            self._events.append(RuntimeEvent(project_id=project_id, session_id=record.session_id,
                                             turn_id=turn_id, item_id=item_id, tool_run_id=record.id,
                                             event_type="tool_run.started", status="started",
                                             payload={"tool_name": tool_name}))
            self._persist_runtime_activity(item_ids=[], tool_run_ids=[record.id])
            return ToolRunRecord(**record.model_dump())

    def finish_tool_run(self, run_id: str, outcome: ToolOutcome | dict[str, Any]) -> Optional[ToolRunRecord]:
        """Apply terminal outcome once. Trailing events are ignored (no success→failed flip)."""
        with self._lock:
            record = self._tool_runs.get(str(run_id or "").strip())
            if record is None:
                return None
            already = str(record.status or "").lower()
            if already in self.TOOL_RUN_TERMINAL:
                # Idempotent: keep first terminal truth. Never let a later callback
                # demote a successful ToolRun or open a second terminal story.
                return ToolRunRecord(**record.model_dump())
            payload = outcome.model_dump() if isinstance(outcome, ToolOutcome) else dict(outcome or {})
            new_status = str(payload.get("status") or ("complete" if payload.get("success") else "failed")).lower()
            if new_status in {"completed", "success"}:
                new_status = "complete"
            record.outcome = payload
            record.verification = dict(payload.get("verification") or {})
            record.requirement_id = str(payload.get("requirement_id") or record.requirement_id or "")
            record.attempt_id = str(payload.get("attempt_id") or record.attempt_id or "")
            record.evidence_ids = list(dict.fromkeys(
                str(item) for item in payload.get("evidence_ids", record.evidence_ids) if str(item).strip()
            ))
            record.execution_status = str(payload.get("execution_status") or "")
            record.result_state = str(payload.get("result_state") or "")
            record.status = new_status
            record.updated_at = record.completed_at = time.time()
            self._events.append(RuntimeEvent(project_id=record.project_id, session_id=record.session_id,
                                             turn_id=record.turn_id, item_id=record.item_id,
                                             tool_run_id=record.id, event_type="tool_run.finished",
                                             status=record.status, payload=payload))
            self._persist_runtime_activity(item_ids=[], tool_run_ids=[record.id])
            return ToolRunRecord(**record.model_dump())

    def get_tool_run(self, run_id: str) -> Optional[ToolRunRecord]:
        """Return one durable ToolRun by stable id, regardless of owning Turn."""
        with self._lock:
            record = self._tool_runs.get(str(run_id or "").strip())
            return ToolRunRecord(**record.model_dump()) if record is not None else None

    def attach_tool_verification(self, run_id: str, verification: dict[str, Any]) -> Optional[ToolRunRecord]:
        """Attach post-action verification without changing terminal outcome truth."""
        with self._lock:
            record = self._tool_runs.get(str(run_id or "").strip())
            if record is None:
                return None
            record.verification = {**dict(record.verification or {}), **dict(verification or {})}
            record.updated_at = time.time()
            self._tool_runs[record.id] = record
            self._events.append(
                RuntimeEvent(
                    project_id=record.project_id,
                    session_id=record.session_id,
                    turn_id=record.turn_id,
                    item_id=record.item_id,
                    tool_run_id=record.id,
                    event_type="tool_run.verified",
                    status="complete" if bool(record.verification.get("verified")) else "failed",
                    payload=dict(record.verification),
                )
            )
            self._persist_runtime_activity(item_ids=[], tool_run_ids=[record.id])
            return ToolRunRecord(**record.model_dump())

    def list_items(self, turn_id: str) -> list[RuntimeItem]:
        with self._lock:
            return [RuntimeItem(**item.model_dump()) for item in self._items.values() if item.turn_id == turn_id]

    def list_tool_runs(self, turn_id: str) -> list[ToolRunRecord]:
        with self._lock:
            return [ToolRunRecord(**run.model_dump()) for run in self._tool_runs.values() if run.turn_id == turn_id]

    def cancel_open_tool_runs(self, turn_id: str, reason: str = "Turn cancelled") -> list[ToolRunRecord]:
        """Terminalize only the exact Turn's open ToolRuns as cancelled."""
        with self._lock:
            run_ids = [
                run.id
                for run in self._tool_runs.values()
                if run.turn_id == str(turn_id or "")
                and str(run.status or "").lower() not in self.TOOL_RUN_TERMINAL
            ]
        cancelled: list[ToolRunRecord] = []
        for run_id in run_ids:
            record = self.get_tool_run(run_id)
            if record is None:
                continue
            finished = self.finish_tool_run(
                run_id,
                ToolOutcome(
                    tool_name=record.tool_name,
                    run_id=run_id,
                    execution_id=record.turn_id,
                    project_id=record.project_id,
                    session_id=record.session_id,
                    turn_id=record.turn_id,
                    success=False,
                    status="cancelled",
                    execution_status="cancelled",
                    result_state="no_data",
                    error_code="turn_cancelled",
                    error_message=str(reason or "Turn cancelled")[:500],
                    retryable=False,
                ),
            )
            if finished is not None:
                cancelled.append(finished)
        return cancelled

    def list_tool_runs_for_session(self, session_id: str, limit: int = 120) -> list[ToolRunRecord]:
        """ToolRuns for one Session only (never bleed across sessions)."""
        return self.query_tool_runs(session_id=session_id, limit=limit)

    def query_tool_runs(
        self,
        *,
        session_id: str = "",
        execution_id: str = "",
        project_id: str = "",
        limit: int = 120,
    ) -> list[ToolRunRecord]:
        """Canonical ToolRun query for Session / Execution / Project hydration.

        Preserves parent/child identity (retry_of, action_id), terminal status,
        errors, approvals, and verification for refresh/restart.
        """
        session_key = str(session_id or "").strip()
        exec_key = str(execution_id or "").strip()
        project_key = str(project_id or "").strip()
        with self._lock:
            turn_ids: set[str] = set()
            if session_key:
                turn_ids = {
                    ex.id
                    for ex in self._executions.values()
                    if str(ex.thread_id or "") == session_key
                    or str(getattr(ex, "session_id", "") or "") == session_key
                }
            items: list[ToolRunRecord] = []
            seen: set[str] = set()
            for run in self._tool_runs.values():
                if exec_key and str(run.turn_id or "") != exec_key:
                    continue
                if project_key:
                    run_project = str(run.project_id or "").strip()
                    if run_project and run_project != project_key:
                        continue
                    if not run_project:
                        # Resolve via execution when ToolRun lacks project pin
                        ex = self._executions.get(str(run.turn_id or ""))
                        ex_project = str(getattr(ex, "project_id", "") or getattr(ex, "active_project_id", "") or "")
                        if ex_project and ex_project != project_key:
                            continue
                if session_key:
                    run_session = str(run.session_id or "").strip()
                    if run_session and run_session != session_key and str(run.turn_id or "") not in turn_ids:
                        continue
                    if not run_session and str(run.turn_id or "") not in turn_ids:
                        continue
                if run.id in seen:
                    continue
                items.append(ToolRunRecord(**run.model_dump()))
                seen.add(run.id)
        items.sort(key=lambda r: float(r.created_at or 0), reverse=True)
        return items[: max(1, int(limit or 120))]

    def project_tool_run(self, run: ToolRunRecord) -> dict[str, Any]:
        """Safe ToolRun projection for API/history (redacted args, truncated outcomes)."""
        payload = run.model_dump()
        payload["canonical_arguments"] = self._redact_tool_arguments(dict(run.canonical_arguments or {}))
        outcome = dict(payload.get("outcome") or {})
        out_text = str(outcome.get("output") or "")
        if len(out_text) > 4000:
            outcome["output"] = out_text[:4000] + "…"
        err_text = str(outcome.get("error_message") or "")
        if len(err_text) > 1000:
            outcome["error_message"] = err_text[:1000] + "…"
        payload["outcome"] = outcome
        # Parent/child and linkage fields for UI correlation
        payload["parent_tool_run_id"] = str(run.retry_of or "")
        payload["has_children"] = any(
            str(other.retry_of or "") == run.id for other in self._tool_runs.values()
        )
        return payload

    def runtime_projection(self, session_id: str) -> dict[str, Any]:
        state = self.get_thread_state(session_id)
        current_id = state.active_turn_id or state.current_execution_id
        current = self.get_execution(current_id) if current_id else None
        historical = [turn for turn in self.list_executions(session_id, limit=50) if turn.id != current_id]
        return {
            "current_turn": ({**current.model_dump(), "items": [i.model_dump() for i in self.list_items(current.id)],
                              "tool_runs": [r.model_dump() for r in self.list_tool_runs(current.id)]} if current else None),
            "session_summary": state.model_dump(),
            "project_summary": {"project_id": state.active_project_id, "workspace_root": state.workspace_root,
                                "project_path": state.project_path},
            "model_summary": {"model_id": state.selected_model_id, "provider": state.runtime_provider,
                              "profile": state.model_profile, "context_budget": state.context_budget},
            "historical_turns": [turn.model_dump() for turn in historical],
        }

    @staticmethod
    def _redact_tool_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
        """Display-safe tool args — never leak secrets into history hydration."""
        sensitive = (
            "password", "secret", "token", "api_key", "apikey", "authorization",
            "auth", "credential", "private_key", "access_key", "cookie",
        )
        out: dict[str, Any] = {}
        for key, value in dict(arguments or {}).items():
            low = str(key or "").strip().lower()
            if any(token in low for token in sensitive):
                out[key] = "[redacted]"
            elif isinstance(value, str) and len(value) > 2000:
                out[key] = value[:2000] + "…"
            else:
                out[key] = value
        return out

    def _research_from_tool_run(self, run: ToolRunRecord) -> Optional[dict[str, Any]]:
        """Best-effort research projection from durable ToolRun outcome (no prose parse of final message)."""
        name = str(run.tool_name or "").strip().lower()
        if name not in {"web_search", "sports_live", "browse_task"}:
            return None
        outcome = dict(run.outcome or {})
        output = str(outcome.get("output") or "")
        args = dict(run.canonical_arguments or {})
        query = str(args.get("q") or args.get("query") or args.get("input") or "").strip()
        evidence: list[dict[str, Any]] = []
        # Prefer structured evidence stored on the outcome when present.
        raw_evidence = outcome.get("evidence") or outcome.get("sources") or []
        if isinstance(raw_evidence, list):
            for index, item in enumerate(raw_evidence[:24]):
                if not isinstance(item, dict):
                    continue
                evidence.append({
                    "id": str(item.get("id") or f"{run.id}-ev-{index + 1}"),
                    "kind": str(item.get("kind") or "search_result"),
                    "position": int(item.get("position") or index + 1),
                    "query": str(item.get("query") or query),
                    "title": str(item.get("title") or "Source")[:240],
                    "url": str(item.get("url") or "")[:500],
                    "domain": str(item.get("domain") or "")[:120],
                    "summary": str(item.get("summary") or item.get("snippet") or "")[:500],
                    "snippet": str(item.get("snippet") or item.get("summary") or "")[:500],
                    "content": str(item.get("content") or item.get("snippet") or "")[:500],
                    "page_title": str(item.get("page_title") or "")[:240],
                    "published_raw": str(item.get("published_raw") or ""),
                    "published_at": item.get("published_at"),
                    "recency_bucket": str(item.get("recency_bucket") or "unknown"),
                })
        # Lightweight URL scrape from grounded output when structured evidence missing.
        if not evidence and output:
            import re as _re
            urls = _re.findall(r"https?://[^\s\]\)\"']+", output)[:12]
            for index, url in enumerate(urls):
                domain = ""
                try:
                    from urllib.parse import urlparse
                    domain = (urlparse(url).hostname or "").replace("www.", "")
                except Exception:
                    domain = ""
                evidence.append({
                    "id": f"{run.id}-url-{index + 1}",
                    "kind": "search_result",
                    "position": index + 1,
                    "query": query,
                    "title": domain or url[:80],
                    "url": url[:500],
                    "domain": domain,
                    "summary": "",
                    "snippet": "",
                    "content": "",
                    "page_title": "",
                    "published_raw": "",
                    "published_at": None,
                    "recency_bucket": "unknown",
                })
        if not query and not evidence:
            return None
        return {
            "id": f"research-{run.id}",
            "tool": run.tool_name,
            "at": float(run.completed_at or run.updated_at or run.created_at or 0),
            "query": query,
            "mode": "general",
            "recency_intent": False,
            "evidence_count": len(evidence),
            "evidence": evidence,
        }

    def turn_projection(self, turn_id: str) -> Optional[dict[str, Any]]:
        """Complete durable projection for one Turn (execution_id)."""
        execution = self.get_execution(turn_id)
        if execution is None:
            return None
        items = self.list_items(execution.id)
        tool_runs = self.list_tool_runs(execution.id)
        tool_runs.sort(key=lambda r: float(r.created_at or 0))
        items.sort(key=lambda i: float(i.created_at or 0))

        approvals = [
            a.model_dump()
            for a in self.list_approvals(execution.thread_id, limit=100)
            if str(a.execution_id or "") == execution.id
            or str(a.original_turn_id or "") == execution.id
            or str(a.tool_run_id or "") in {r.id for r in tool_runs}
        ]

        safe_runs: list[dict[str, Any]] = []
        research_runs: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []
        terminal_runs: list[dict[str, Any]] = []
        for run in tool_runs:
            payload = run.model_dump()
            payload["canonical_arguments"] = self._redact_tool_arguments(dict(run.canonical_arguments or {}))
            # Truncate large outcomes for history transport; keep status + summary.
            outcome = dict(payload.get("outcome") or {})
            out_text = str(outcome.get("output") or "")
            if len(out_text) > 4000:
                outcome["output"] = out_text[:4000] + "…"
            err_text = str(outcome.get("error_message") or "")
            if len(err_text) > 1000:
                outcome["error_message"] = err_text[:1000] + "…"
            payload["outcome"] = outcome
            safe_runs.append(payload)

            research = self._research_from_tool_run(run)
            if research:
                research_runs.append(research)

            tname = str(run.tool_name or "")
            args = dict(payload.get("canonical_arguments") or {})
            if tname in {"file_read", "file_write", "file_list", "file_mkdir", "file_delete", "file_move", "file_copy", "artifact_write"}:
                files.append({
                    "tool_run_id": run.id,
                    "tool": tname,
                    "path": str(args.get("path") or args.get("filename") or args.get("src") or ""),
                    "destination": str(args.get("dst") or ""),
                    "status": run.status,
                    "success": bool((run.outcome or {}).get("success")) if run.outcome else run.status in {"complete", "success"},
                    "at": float(run.completed_at or run.updated_at or run.created_at or 0),
                })
            if tname == "terminal_run":
                terminal_runs.append({
                    "tool_run_id": run.id,
                    "command": str(args.get("command") or "")[:500],
                    "cwd": str(args.get("cwd") or ""),
                    "status": run.status,
                    "output_preview": str((run.outcome or {}).get("output") or "")[:1500],
                    "error": str((run.outcome or {}).get("error_message") or ""),
                    "at": float(run.completed_at or run.updated_at or run.created_at or 0),
                })

        # Messages from durable items, with execution fields as fallback.
        messages: list[dict[str, Any]] = []
        for item in items:
            if item.item_type == "user_message":
                text = str((item.payload or {}).get("text") or execution.query or "").strip()
                if text:
                    messages.append({
                        "role": "user",
                        "text": text,
                        "at": float(item.created_at or execution.created_at or 0),
                        "item_id": item.id,
                        "execution_id": execution.id,
                    })
            elif item.item_type == "assistant_message":
                text = str((item.payload or {}).get("text") or "").strip()
                # A lean message closed at a handoff can hold only tool cards.
                handoff_part = bool((item.payload or {}).get("agent_id") and (item.payload or {}).get("timeline"))
                if text or handoff_part:
                    messages.append({
                        "role": "assistant",
                        "text": text,
                        "at": float(item.created_at or execution.completed_at or execution.updated_at or 0),
                        "item_id": item.id,
                        "execution_id": execution.id,
                        "backend_success": (item.payload or {}).get("backend_success"),
                        "error": str((item.payload or {}).get("error") or ""),
                    })
                    if (item.payload or {}).get("agent_id"):
                        # Lean runtime: which agent spoke and what it did on the way.
                        messages[-1].update({
                            "agent_id": str(item.payload.get("agent_id") or ""),
                            "agent_name": str(item.payload.get("agent_name") or ""),
                            "provider": str(item.payload.get("provider") or ""),
                            "message_id": str(item.payload.get("message_id") or ""),
                            "timeline": list(item.payload.get("timeline") or []),
                            "delegated_by": item.payload.get("delegated_by") or None,
                            "agent_role": str(item.payload.get("role") or ""),
                            "stop_reason": str(item.payload.get("stop_reason") or ""),
                        })
        # Older turns kept no user item, so their query stands in. A check-in's prompt is Echo's own
        # context, marked hidden_prompt, and never shown as something the owner said.
        if not any(m["role"] == "user" for m in messages) and execution.query and not (execution.metadata or {}).get("hidden_prompt"):
            messages.insert(0, {
                "role": "user",
                "text": execution.query,
                "at": float(execution.created_at or 0),
                "item_id": "",
                "execution_id": execution.id,
            })
        if not any(m["role"] == "assistant" for m in messages) and str(execution.response_preview or "").strip():
            messages.append({
                "role": "assistant",
                "text": str(execution.response_preview or "").strip(),
                "at": float(execution.completed_at or execution.updated_at or 0),
                "item_id": "",
                "execution_id": execution.id,
                "backend_success": execution.success,
                "error": str(execution.error or ""),
            })

        verification_items = [i.model_dump() for i in items if i.item_type == "verification"]
        memory_records = [
            {"item_id": i.id, "status": i.status, **dict(i.payload or {})}
            for i in items if i.item_type == "memory_write"
        ]
        mutators = {"file_write", "file_delete", "file_move", "file_copy", "file_mkdir", "artifact_write", "checkpoint_undo"}
        successful_mutations = [
            run.id for run in tool_runs
            if run.tool_name in mutators and bool((run.outcome or {}).get("success"))
        ]
        blocked_mutations = [
            run.id for run in tool_runs
            if run.tool_name in mutators and not bool((run.outcome or {}).get("success"))
            and str(run.status or "") not in {"started", "pending", "running"}
        ]
        thread_state = self.get_thread_state(execution.thread_id)
        retry_target = dict(thread_state.retry_target or {})
        if str(retry_target.get("execution_id") or "") != execution.id:
            retry_target = {}
        offered_action = dict(thread_state.pending_offered_action or {})
        if str(offered_action.get("origin_execution_id") or offered_action.get("execution_id") or "") != execution.id:
            offered_action = {}
        state_owns_execution = str(thread_state.last_execution_id or thread_state.current_execution_id or "") == execution.id
        execution_projection = {
            "execution_id": execution.id,
            "status": str(execution.status or ""),
            "requested_targets": [
                str(value)
                for approval in approvals if isinstance(approval, dict)
                for value in (
                    (approval.get("kwargs") or {}).get("path")
                    or (approval.get("kwargs") or {}).get("src")
                    or (approval.get("kwargs") or {}).get("filename"),
                    (approval.get("kwargs") or {}).get("dst"),
                )
                if str(value or "").strip()
            ],
            "supporting_reads": [run.id for run in tool_runs if run.tool_name in {"file_read", "file_list"}],
            "proposed_mutations": [str(approval.get("id") or "") for approval in approvals if str(approval.get("tool") or "") in mutators],
            "successful_mutations": successful_mutations,
            "blocked_mutations": blocked_mutations,
            "files_actually_changed": [item for item in files if item.get("success") and item.get("tool") in mutators],
            "retry_target": retry_target,
            "offered_action": offered_action,
            "memory_records": memory_records,
            "unresolved_blockers": [item for item in blocked_mutations],
            "next_action": str(thread_state.safest_next_action or "") if state_owns_execution else "",
        }
        verification = dict(execution.verification or {})
        if verification_items and not verification:
            verification = dict((verification_items[-1].get("payload") or {}))

        # Normalize terminal status for interrupted in-progress turns after browser refresh.
        terminal = str(execution.terminal_status or execution.status or "")
        status = str(execution.status or "")
        open_tools = [r for r in tool_runs if str(r.status or "") in {"started", "pending", "running"}]
        if status in {"running", "in_progress", "started"} and open_tools:
            progress_status = "interrupted"
        elif status in {"running", "in_progress", "started"} and not open_tools and execution.completed_at:
            progress_status = "complete"
        else:
            progress_status = terminal or status or "complete"

        return {
            "execution": execution.model_dump(),
            "execution_id": execution.id,
            "request_id": execution.request_id,
            "status": status,
            "terminal_status": terminal,
            "progress_status": progress_status,
            "created_at": execution.created_at,
            "completed_at": execution.completed_at,
            "messages": messages,
            "items": [i.model_dump() for i in items],
            "tool_runs": safe_runs,
            "research_runs": research_runs,
            "approvals": approvals,
            "verification": verification,
            "progress": {
                "status": progress_status,
                "tools_used": list(execution.tools_used or []),
                "tool_latencies_ms": list(execution.tool_latencies_ms or []),
                "open_tool_runs": len(open_tools),
            },
            "files": files,
            "terminal_runs": terminal_runs,
            "memory_records": memory_records,
            "execution_projection": execution_projection,
            "error": str(execution.error or ""),
            "success": execution.success,
        }

    def session_timeline(self, session_id: str, limit: int = 80) -> dict[str, Any]:
        """Authoritative Session → Turns timeline for page-refresh hydration."""
        key = str(session_id or "default").strip() or "default"
        state = self.get_thread_state(key)
        # list_executions is newest-first; reverse for chronological chat order.
        executions = list(reversed(self.list_executions(key, limit=max(1, int(limit or 80)))))
        turns: list[dict[str, Any]] = []
        for execution in executions:
            projection = self.turn_projection(execution.id)
            if projection:
                turns.append(projection)
        return {
            "session": state.model_dump(),
            "session_id": key,
            "turns": turns,
            "count": len(turns),
        }

    def session_deleted(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self._deleted_sessions

    def _require_live_session(self, session_id: str) -> None:
        if session_id in self._deleted_sessions:
            raise KeyError("Conversation was deleted")

    def delete_session(self, session_id: str) -> None:
        """Delete the canonical records and search rows in one SQLite transaction."""
        if not session_id or session_id == "default":
            raise ValueError("An explicit conversation is required")
        with self._lock:
            maps = self._record_maps()
            ids = {
                kind: [key for key, record in mapping.items()
                       if session_id in (getattr(record, "session_id", ""), getattr(record, "thread_id", ""))]
                for kind, mapping in maps.items()
            }
            for key in ids["executions"]:
                trace = self._executions[key].trace_id
                if trace and re.fullmatch(r"[A-Za-z0-9_.-]{1,200}", trace):
                    (self.trace_dir / f"{trace}.json").unlink(missing_ok=True)
            self._persist_events()
            with self._db_lock, self._db:
                self._db.execute("INSERT OR IGNORE INTO deleted_sessions(id) VALUES (?)", (session_id,))
                self._db.execute("DELETE FROM records WHERE session_id = ?", (session_id,))
                self._db.executemany("DELETE FROM records WHERE kind = ? AND id = ?",
                                     [(kind, key) for kind, keys in ids.items() for key in keys])
                self._db.execute("DELETE FROM message_search WHERE session_id = ?", (session_id,))
                self._db.execute("DELETE FROM events WHERE json_extract(body, '$.session_id') = ?", (session_id,))
            self._deleted_sessions.add(session_id)
            for kind, keys in ids.items():
                for key in keys:
                    maps[kind].pop(key, None)
                    self._saved[kind].pop(key, None)
            self._events = [event for event in self._events if event.session_id != session_id]
            self._events_saved = len(self._events)
        try:  # its saved place on a local model server (agent/lean/slot_state.py), best effort
            from agent.lean import slot_state
            slot_state.forget_session(session_id)
        except Exception:
            pass

    def get_thread_state(self, thread_id: Optional[str]) -> ThreadSessionState:
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            state = self._thread_state.get(key)
            if state is None:
                state = ThreadSessionState(thread_id=key, session_id=key)
                if key not in self._deleted_sessions:
                    self._thread_state[key] = state
                    self._persist_records("thread_state", self._thread_state, [key])
            return ThreadSessionState(**state.model_dump())

    def peek_thread_state(self, thread_id: Optional[str]) -> Optional[ThreadSessionState]:
        """The thread's state if there is one; unlike get_thread_state, never creates or saves a record."""
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            state = self._thread_state.get(key)
            return ThreadSessionState(**state.model_dump()) if state is not None else None

    def update_thread_state(self, thread_id: Optional[str], **updates: Any) -> ThreadSessionState:
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            self._require_live_session(key)
            state = self._thread_state.get(key) or ThreadSessionState(thread_id=key)
            for field, value in updates.items():
                if not hasattr(state, field):
                    continue
                if field == "execution_status" and str(value or "") not in EXECUTION_STATES:
                    value = "blocked"
                setattr(state, field, value or "" if isinstance(getattr(state, field), str) else value)
            state.required_capabilities = list(dict.fromkeys(state.required_capabilities or []))[:24]
            state.available_capabilities = list(dict.fromkeys(state.available_capabilities or []))[:64]
            state.allowed_tool_names = list(dict.fromkeys(state.allowed_tool_names or []))[:128]
            state.constraints = list(dict.fromkeys(state.constraints or []))[:24]
            state.decisions = list(dict.fromkeys(state.decisions or []))[:24]
            state.completed_actions = list(state.completed_actions or [])[-40:]
            state.pending_actions = list(state.pending_actions or [])[-40:]
            state.failed_actions = list(state.failed_actions or [])[-40:]
            state.plan_steps = list(state.plan_steps or [])[-80:]
            state.ledger = list(state.ledger or [])[-120:]
            state.updated_at = time.time()
            self._thread_state[key] = state
            self._persist_records("thread_state", self._thread_state, [key])
            return ThreadSessionState(**state.model_dump())

    def enqueue_turn(
        self,
        thread_id: Optional[str],
        *,
        message: str,
        client_request_id: str,
        claim_id: str = "",
    ) -> dict[str, Any]:
        """Add a follow-up. With the ``claim_id`` of a claim that couldn't start, it goes back to the front, once."""
        key = str(thread_id or "default").strip() or "default"
        text = str(message or "").strip()
        request_id = str(client_request_id or "").strip()
        if not text or not request_id:
            raise ValueError("Queued Turn requires message and client_request_id")
        with self._lock:
            self._require_live_session(key)
            state = self._thread_state.get(key) or ThreadSessionState(
                thread_id=key, session_id=key
            )
            existing = next(
                (
                    dict(item) for item in state.queued_turns
                    if str(item.get("client_request_id") or "") == request_id
                ),
                None,
            )
            if existing is not None:
                return existing
            item = {
                "message": text[:50000],
                "client_request_id": request_id[:128],
                "created_at": time.time(),
            }
            pending = list(state.queued_turns or [])
            if claim_id:
                if claim_id in state.returned_claims:
                    return dict(item)  # it did go back, and another client has claimed it since
                state.returned_claims = [*state.returned_claims, claim_id][-100:]
            state.queued_turns = [item, *pending] if claim_id else [*pending, item]
            state.updated_at = time.time()
            self._thread_state[key] = state
            self._persist_thread_state()
            return dict(item)

    def list_queued_turns(self, thread_id: Optional[str]) -> list[dict[str, Any]]:
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            state = self._thread_state.get(key) or ThreadSessionState(
                thread_id=key, session_id=key
            )
            return [dict(item) for item in list(state.queued_turns or [])]

    def update_queued_turn(self, thread_id: Optional[str], client_request_id: str, *, message: Optional[str] = None,
                           remove: bool = False) -> Optional[dict[str, Any]]:
        """Edit or remove a follow-up that hasn't started. None when it's gone (already claimed)."""
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            state = self._thread_state.get(key)
            if state is None:
                return None
            pending = [dict(item) for item in list(state.queued_turns or [])]
            index = next((i for i, item in enumerate(pending)
                          if str(item.get("client_request_id") or "") == str(client_request_id or "")), None)
            if index is None:
                return None
            item = pending[index]
            if remove:
                pending.pop(index)
            else:
                text = str(message or "").strip()
                if not text:
                    raise ValueError("A queued message can't be empty; remove it instead.")
                item["message"] = text[:50000]
                pending[index] = item
            state.queued_turns = pending
            state.updated_at = time.time()
            self._thread_state[key] = state
            self._persist_thread_state()
            return item

    def set_queue_paused(self, thread_id: Optional[str], paused: bool) -> None:
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            state = self._thread_state.get(key)
            if state is None or bool(state.queue_paused) == bool(paused):
                return
            state.queue_paused = bool(paused)
            state.updated_at = time.time()
            self._thread_state[key] = state
            self._persist_thread_state()

    def queue_paused(self, thread_id: Optional[str]) -> bool:
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            state = self._thread_state.get(key)
            return bool(state.queue_paused) if state is not None else False

    def claim_queued_turn(self, thread_id: Optional[str], *, force: bool = False) -> Optional[dict[str, Any]]:
        """Atomically remove and return the oldest queued follow-up (none while paused, unless forced).

        Its ``claim_id`` lets ``enqueue_turn`` put it back if it can't start."""
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            self._require_live_session(key)
            state = self._thread_state.get(key) or ThreadSessionState(
                thread_id=key, session_id=key
            )
            if state.queue_paused and not force:
                return None
            pending = list(state.queued_turns or [])
            if force:
                state.queue_paused = False
            if not pending:
                if force:
                    self._thread_state[key] = state
                    self._persist_thread_state()
                return None
            item = dict(pending.pop(0))
            state.queued_turns = pending
            state.updated_at = time.time()
            self._thread_state[key] = state
            self._persist_thread_state()
            return {**item, "claim_id": uuid.uuid4().hex}

    def ensure_session_model_binding(
        self,
        session_id: str,
        *,
        provider_id: str,
        model_id: str,
        provider_configuration_id: str = "global-default",
    ) -> SessionModelBinding:
        """Lazily bind an existing Session to its current configured default."""

        key = str(session_id or "default").strip() or "default"
        with self._lock:
            self._require_live_session(key)
            state = self._thread_state.get(key) or ThreadSessionState(
                thread_id=key, session_id=key
            )
            if state.model_binding is None:
                state.model_binding = SessionModelBinding(
                    session_id=key,
                    provider_id=provider_id,
                    model_id=model_id,
                    provider_configuration_id=provider_configuration_id,
                )
                state.runtime_provider = state.model_binding.provider_id
                state.selected_model_id = state.model_binding.model_id
                state.updated_at = time.time()
                self._thread_state[key] = state
                self._persist_thread_state()
            return state.model_binding.model_copy(deep=True)

    def update_session_model_binding(
        self,
        session_id: str,
        *,
        provider_id: str,
        model_id: str,
        expected_revision: int,
        provider_configuration_id: str = "global-default",
    ) -> SessionModelBinding:
        """CAS-update only one Session's selected model."""

        key = str(session_id or "default").strip() or "default"
        with self._lock:
            self._require_live_session(key)
            state = self._thread_state.get(key) or ThreadSessionState(
                thread_id=key, session_id=key
            )
            current = state.model_binding
            if current is None:
                raise ValueError("Session model binding has not been initialized")
            if current.binding_revision != int(expected_revision):
                raise RuntimeError(
                    f"Session model binding changed from revision {expected_revision} "
                    f"to {current.binding_revision}"
                )
            binding = SessionModelBinding(
                session_id=key,
                provider_id=provider_id,
                model_id=model_id,
                provider_configuration_id=provider_configuration_id,
                binding_revision=current.binding_revision + 1,
                created_at=current.created_at,
                updated_at=time.time(),
            )
            state.model_binding = binding
            state.runtime_provider = binding.provider_id
            state.selected_model_id = binding.model_id
            state.updated_at = time.time()
            self._thread_state[key] = state
            self._persist_thread_state()
            return binding.model_copy(deep=True)

    def retarget_default_bindings(
        self,
        *,
        old_provider_id: str,
        old_model_id: str,
        new_provider_id: str,
        new_model_id: str,
    ) -> list[str]:
        """Move Sessions that were still on the old default to the new default.

        A Session the user deliberately pointed somewhere else keeps its choice.
        Returns the Session ids that changed.
        """

        old_models = {str(old_model_id or ""), "default", ""}
        changed: list[str] = []
        with self._lock:
            for key, state in self._thread_state.items():
                current = state.model_binding
                if current is None or current.provider_configuration_id != "global-default":
                    continue
                if current.provider_id != old_provider_id or current.model_id not in old_models:
                    continue
                if current.provider_id == new_provider_id and current.model_id == new_model_id:
                    continue
                binding = SessionModelBinding(
                    session_id=key,
                    provider_id=new_provider_id,
                    model_id=new_model_id,
                    provider_configuration_id=current.provider_configuration_id,
                    binding_revision=current.binding_revision + 1,
                    created_at=current.created_at,
                    updated_at=time.time(),
                )
                state.model_binding = binding
                state.runtime_provider = binding.provider_id
                state.selected_model_id = binding.model_id
                state.updated_at = time.time()
                changed.append(key)
            if changed:
                self._persist_thread_state()
        return changed

    def code_inbox_snapshot(self, thread_id: str, *, waiting: Optional[bool] = None) -> dict[str, Any]:
        """Read Code status without creating state or loading a transcript."""
        from agent.code_inbox import native_snapshot
        with self._lock:
            if waiting is None:
                waiting = any(row["session_id"] == thread_id and row["status"] == "pending"
                              for row in self.coordination.view("approvals"))
            state = self._thread_state.get(thread_id)
            execution_id = (state.active_turn_id or state.current_execution_id or state.last_execution_id) if state else ""
            approval = self._approvals.get(state.pending_approval_id) if state else None
            waiting = waiting or bool(approval and approval.status == "pending")
            return native_snapshot(state, self._executions.get(execution_id), waiting=waiting)

    def update_code_inbox(self, thread_id: str, action: str, activity: str, *, waiting: bool = False, snooze_seconds: int = 0, automatic: bool = False) -> dict[str, Any]:
        from agent.code_inbox import triage_choice
        with self._lock:
            snapshot = self.code_inbox_snapshot(thread_id, waiting=True if waiting else None)
            if automatic and snapshot["state"] != "ready_to_review":
                raise ValueError("A newer owner choice or work state prevents automatic settlement")
            choice = triage_choice(snapshot, action, activity, snooze_seconds)
            self.update_thread_state(thread_id, code_inbox=choice)
            return self.code_inbox_snapshot(thread_id, waiting=True if waiting else None)

    def list_thread_states(self) -> list[ThreadSessionState]:
        """Return Session state snapshots for UI projections and maintenance."""
        with self._lock:
            return [ThreadSessionState(**state.model_dump()) for state in self._thread_state.values()]

    def detach_project(self, project_id: str) -> int:
        """Clear a deleted Project from every Session while preserving Session history.

        Also cancels pending approvals and clears retry targets for those Sessions.
        Callers should still stop preview processes (see agent.activate_project).
        """
        target = str(project_id or "").strip()
        if not target:
            return 0
        changed = 0
        affected: list[str] = []
        with self._lock:
            for state in self._thread_state.values():
                if state.active_project_id != target:
                    continue
                if state.pending_approval_id:
                    approval = self._approvals.get(state.pending_approval_id)
                    if approval is not None and approval.status == "pending":
                        approval.status = "canceled"
                        approval.outcome_summary = "Invalidated because the Project was deleted"
                        approval.updated_at = approval.decided_at = time.time()
                        self._approvals[approval.id] = approval
                state.active_project_id = ""
                state.workspace_root = ""
                state.project_path = ""
                state.pending_approval_id = ""
                state.pending_actions = []
                state.retry_target = {}
                state.objective = ""
                state.updated_at = time.time()
                affected.append(state.thread_id)
                changed += 1
            if changed:
                self._unsaved.update({("thread_state", key): "" for key in affected})  # also if the approvals fail
                self._persist_approvals()
                self._persist_thread_state()
        # Outside lock: stop previews for each affected Session.
        for tid in affected:
            try:
                from agent.project_preview import stop_preview_for_scope_change

                stop_preview_for_scope_change(
                    tid,
                    reason="Project was deleted",
                    detached_project_id=target,
                    state_store=self,
                )
            except Exception:
                pass
        return changed

    def add_ledger_entry(self, thread_id: Optional[str], **payload: Any) -> ProjectLedgerEntry:
        key = str(thread_id or "default").strip() or "default"
        with self._lock:
            state = self._thread_state.get(key) or ThreadSessionState(thread_id=key)
            entry = ProjectLedgerEntry(thread_id=key, **payload)
            state.ledger = [*(state.ledger or []), entry][-120:]
            state.updated_at = time.time()
            self._thread_state[key] = state
            self._persist_thread_state()
            return ProjectLedgerEntry(**entry.model_dump())

    def create_execution(self, **payload: Any) -> ExecutionRecord:
        record_user_message = bool(payload.pop("record_user_message", True))
        user_message = payload.pop("user_message", None)
        payload.setdefault("session_id", payload.get("thread_id") or "default")
        payload.setdefault("project_id", payload.get("active_project_id") or "")
        record = ExecutionRecord(**payload)
        with self._lock:
            self._require_live_session(record.thread_id)
            state = self._thread_state.get(record.thread_id) or ThreadSessionState(
                thread_id=record.thread_id, session_id=record.thread_id
            )
            previous = self._executions.get(state.active_turn_id or state.current_execution_id)
            if previous and not previous.is_terminal:
                previous.status = "superseded"
                previous.terminal_status = "superseded"
                previous.completed_at = previous.updated_at = time.time()
            self._executions[record.id] = record
            self._persist_executions()
            # Fresh Turn: wipe transient execution residue so prior blocked tools,
            # unfinished workflows, retries, and last outcomes cannot leak.
            # Explicit continue/retry/confirm re-attaches intentional state after create.
            self.update_thread_state(
                record.thread_id,
                last_execution_id=record.id,
                runtime_provider=record.runtime_provider,
                workspace_id=record.workspace_id,
                active_project_id=record.active_project_id,
                current_execution_id=record.id,
                active_turn_id=record.id,
                execution_status="in_progress",
                selected_model_id=record.model_id,
                model_profile=record.model_snapshot,
                context_budget=record.context_budget,
                completed_actions=[],
                failed_actions=[],
                operation_details={},
                plan_steps=[],
                last_tool_outcome={},
                unfinished_workflow={},
                retry_target={},
                verification={},
                continuity_notice="",
                safest_next_action="",
            )
            message = record.query if user_message is None else user_message
            if record_user_message and str(message or "").strip():
                self.add_item(turn_id=record.id, item_type="user_message", status="complete",
                              payload={"text": message}, session_id=record.session_id,
                              project_id=record.project_id, model_id=record.model_id)
        return ExecutionRecord(**record.model_dump())

    def update_execution(self, execution_id: str, **updates: Any) -> Optional[ExecutionRecord]:
        project_thread = bool(updates.pop("project_thread", True))
        with self._lock:
            record = self._executions.get(execution_id)
            if record is None:
                return None
            for field, value in updates.items():
                if hasattr(record, field):
                    setattr(record, field, value)
            record.updated_at = time.time()
            if record.status in {"completed", "failed", "canceled"} and record.completed_at is None:
                record.completed_at = time.time()
            if record.status in _EXECUTION_TERMINAL_STATUS:
                record.terminal_status = _EXECUTION_TERMINAL_STATUS[record.status]
            self._executions[execution_id] = record
            self._persist_executions()
            if project_thread:
                self.update_thread_state(
                    record.thread_id,
                    last_execution_id=record.id,
                    last_trace_id=record.trace_id or "",
                    pending_approval_id=updates.get("clear_pending_approval", "") if "clear_pending_approval" in updates else self._thread_state.get(record.thread_id, ThreadSessionState(thread_id=record.thread_id)).pending_approval_id,
                )
            return ExecutionRecord(**record.model_dump())

    def interrupt_running_executions(self) -> int:
        """At start-up, close the turns a crash or kill left "running": nothing runs them any more, and none is started
        again. Returns how many there were."""
        from agent.lean.stop import RESTARTED_REASON

        with self._lock:
            left = [r for r in self._executions.values() if r.status == "running"]
        for record in left:
            self.cancel_open_tool_runs(record.id, RESTARTED_REASON)
            self.update_execution(
                record.id, project_thread=False, status="canceled", phase="interrupted", success=False,
                completed_at=record.updated_at, error=f"{RESTARTED_REASON}. Nothing was run again.",
                metadata={**dict(record.metadata or {}), "outcome": {"status": "stopped", "reason": RESTARTED_REASON}},
            )
            state = self.get_thread_state(record.thread_id)
            if record.id in {state.current_execution_id, state.active_turn_id}:
                self.update_thread_state(record.thread_id, execution_status="cancelled", current_execution_id="", active_turn_id="")
        return len(left)

    def get_execution(self, execution_id: str) -> Optional[ExecutionRecord]:
        with self._lock:
            record = self._executions.get(execution_id)
            return ExecutionRecord(**record.model_dump()) if record else None

    def list_executions(self, thread_id: Optional[str] = None, limit: int = 50) -> list[ExecutionRecord]:
        key = str(thread_id or "").strip()
        with self._lock:
            items = list(self._executions.values())
        if key:
            items = [item for item in items if item.thread_id == key]
        # Newest first. Turns stamped in the same clock tick keep the order they were added in.
        order = {id(item): index for index, item in enumerate(items)}
        items.sort(key=lambda item: (item.created_at, order[id(item)]), reverse=True)
        return [ExecutionRecord(**item.model_dump()) for item in items[:limit]]

    def create_approval(self, **payload: Any) -> ApprovalRecord:
        record = ApprovalRecord(**payload)
        with self._lock:
            self._require_live_session(record.thread_id)
            self._approvals[record.id] = record
            self._persist_approvals()
            self.update_thread_state(record.thread_id, pending_approval_id=record.id)
            if record.execution_id and record.execution_id in self._executions:
                execution = self._executions[record.execution_id]
                execution.status = "pending_approval"
                execution.approvals = [*execution.approvals, record.id]
                execution.updated_at = time.time()
                self._executions[execution.id] = execution
                self._persist_executions()
        return ApprovalRecord(**record.model_dump())

    def update_approval(
        self,
        approval_id: str,
        *,
        status: str,
        outcome_summary: str = "",
        tool_run_id: str = "",
    ) -> Optional[ApprovalRecord]:
        with self._lock:
            record = self._approvals.get(approval_id)
            if record is None:
                return None
            record.status = status
            record.outcome_summary = outcome_summary
            if tool_run_id:
                record.tool_run_id = str(tool_run_id)
            record.updated_at = time.time()
            record.decided_at = time.time()
            self._approvals[approval_id] = record
            self._persist_approvals()
            thread_state = self._thread_state.get(record.thread_id) or ThreadSessionState(thread_id=record.thread_id)
            if thread_state.pending_approval_id == approval_id:
                thread_state.pending_approval_id = ""
                thread_state.pending_actions = [
                    item for item in (thread_state.pending_actions or [])
                    if str(item.get("tool") or "") != record.tool
                ]
                if status in {"approved", "auto_approved"}:
                    thread_state.execution_status = "in_progress"
                    thread_state.safest_next_action = f"Execute approved {record.tool} action"
                elif status in {"canceled", "rejected"}:
                    thread_state.execution_status = "cancelled"
                    thread_state.safest_next_action = "Re-plan or choose a safe alternative"
                elif status == "blocked":
                    thread_state.execution_status = "blocked"
                    thread_state.safest_next_action = "Resolve the policy or configuration block"
                elif status == "failed":
                    thread_state.execution_status = "failed"
                    thread_state.safest_next_action = "Resolve the action failure before retrying"
                thread_state.updated_at = time.time()
                self._thread_state[record.thread_id] = thread_state
                self._persist_thread_state()
            if record.execution_id and record.execution_id in self._executions:
                execution = self._executions[record.execution_id]
                if status in {"approved", "auto_approved"}:
                    execution.status = "running"
                elif status in {"canceled", "rejected"}:
                    execution.status = "canceled"
                    execution.success = False
                    execution.error = outcome_summary or "Approval canceled"
                    execution.completed_at = time.time()
                elif status in {"blocked", "failed"}:
                    execution.status = "failed"
                    execution.success = False
                    execution.error = outcome_summary or f"Approval {status}"
                    execution.completed_at = time.time()
                execution.updated_at = time.time()
                self._executions[execution.id] = execution
                self._persist_executions()
            return ApprovalRecord(**record.model_dump())

    def bind_approval_task_checkpoint(
        self,
        approval_id: str,
        *,
        task_run_id: str,
        requirement_id: str,
        attempt_id: str,
        task_run_revision: int,
    ) -> ApprovalRecord:
        """Advance only the CAS checkpoint for an already-bound pending approval."""

        with self._lock:
            record = self._approvals.get(str(approval_id or ""))
            if record is None or record.status != "pending":
                raise ValueError("Approval is no longer pending")
            if (
                record.task_run_id != str(task_run_id or "")
                or record.requirement_id != str(requirement_id or "")
                or record.attempt_id != str(attempt_id or "")
            ):
                raise ValueError("Approval TaskRun lineage cannot be changed")
            if int(task_run_revision or 0) <= int(record.task_run_revision or 0):
                raise ValueError("Approval TaskRun checkpoint must advance")
            record.task_run_revision = int(task_run_revision)
            record.updated_at = time.time()
            self._approvals[record.id] = record
            self._persist_approvals()
            return ApprovalRecord(**record.model_dump())

    def claim_pending_approval(self, approval_id: str, *, status: str = "consuming") -> Optional[ApprovalRecord]:
        """Atomically claim the Session's exact pending approval without clearing it.

        The pending pointer remains owned by this ApprovalRecord until the
        action reaches a terminal approved/failed/canceled state. Concurrent
        consumers therefore cannot both cross the mutation boundary, while a
        failure can still terminalize the owning Session truthfully.
        """
        key = str(approval_id or "").strip()
        with self._lock:
            record = self._approvals.get(key)
            if record is None or record.status != "pending":
                return None
            thread_state = self._thread_state.get(record.thread_id) or ThreadSessionState(
                thread_id=record.thread_id
            )
            if thread_state.pending_approval_id != key:
                return None
            record.status = str(status or "consuming")
            record.outcome_summary = "Approval claimed for exact action consumption"
            record.updated_at = time.time()
            record.decided_at = time.time()
            self._approvals[key] = record
            thread_state.execution_status = "in_progress"
            thread_state.safest_next_action = f"Finish claimed {record.tool} action"
            thread_state.updated_at = time.time()
            self._thread_state[record.thread_id] = thread_state
            self._unsaved["thread_state", record.thread_id] = ""  # also if the approval's own write fails
            self._persist_approvals()
            self._persist_thread_state()
            return ApprovalRecord(**record.model_dump())

    def get_approval(self, approval_id: str) -> Optional[ApprovalRecord]:
        with self._lock:
            record = self._approvals.get(approval_id)
            return ApprovalRecord(**record.model_dump()) if record else None

    def get_pending_approval(self, thread_id: Optional[str]) -> Optional[ApprovalRecord]:
        state = self.get_thread_state(thread_id)
        if not state.pending_approval_id:
            return None
        return self.get_approval(state.pending_approval_id)

    def list_approvals(self, thread_id: Optional[str] = None, status: Optional[str] = None, limit: int = 50) -> list[ApprovalRecord]:
        key = str(thread_id or "").strip()
        with self._lock:
            items = list(self._approvals.values())
        if key:
            items = [item for item in items if item.thread_id == key]
        if status:
            items = [item for item in items if item.status == status]
        items.sort(key=lambda item: item.created_at, reverse=True)
        return [ApprovalRecord(**item.model_dump()) for item in items[:limit]]

    def write_trace(self, trace_id: str, payload: dict[str, Any]) -> str:
        trace_path = self.trace_dir / f"{trace_id}.json"
        self._write_json(trace_path, payload)
        return str(trace_path)

    def read_trace(self, trace_id: str) -> Optional[dict[str, Any]]:
        trace_path = self.trace_dir / f"{trace_id}.json"
        if not trace_path.exists():
            return None
        try:
            return json.loads(trace_path.read_text(encoding="utf-8"))
        except Exception:
            return None


_state_store: Optional[StateStore] = None
_state_store_lock = threading.RLock()


def get_state_store() -> StateStore:
    global _state_store
    if _state_store is None:
        with _state_store_lock:
            if _state_store is None:
                initialized = StateStore()
                if _state_store is None:
                    _state_store = initialized
    return _state_store
