"""Chat turns: /query, /query/stream, cancel, the follow-up queue and stream replay."""

import json
import queue
import threading
import time
import uuid
import hashlib
from typing import Optional, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from loguru import logger

import anyio

from config import config
from agent.state import get_state_store
from api.deps import (
    _ACTIVE_QUERY_CANCELLATIONS,
    _ACTIVE_QUERY_CANCEL_LOCK,
    _metric_inc,
    _normalize_thread_id,
    _register_query_cancellation,
    require_session_writable,
    _release_query_cancellation,
    _safe_stream_failure,
    _start_agent_thread,
    get_agent,
)

router = APIRouter()


class _EventSink:
    """Collects a lean turn's events for the non-streaming /query response."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def _put(self, event: dict[str, Any]) -> None:
        self.events.append(event)


class QueryRequest(BaseModel):
    """Request model for query endpoint."""
    message: str = Field(..., description="User message to process", max_length=50000)
    include_memory: bool = Field(default=True, description="Include conversation memory")
    thread_id: Optional[str] = Field(default=None, description="Conversation Session id")
    workspace: Optional[str] = Field(default=None, description="Optional workspace/mode override (ex: auto|chat|coding|research)")
    thinking_enabled: Optional[bool] = Field(
        default=None,
        description="Request provider-native reasoning controls when the selected provider supports them. "
                    "Left out, the saved Chat setting (chat_thinking_enabled) decides.",
    )
    reasoning_effort: Optional[Literal[
        "minimal", "low", "medium", "high", "extra_high", "max", "ultra"
    ]] = Field(default=None, description="Left out, the saved Chat setting (chat_reasoning_effort) decides.")
    client_request_id: Optional[str] = Field(
        default=None,
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
        description="Client-owned cancellation identity for this exact Turn",
    )
    transport: Literal["chat", "voice"] = Field(
        default="chat",
        description="User-input transport only; it never changes semantic or execution authority",
    )
    voice_turn_id: Optional[str] = Field(
        default=None,
        max_length=200,
        pattern=r"^[A-Za-z0-9._:-]+$",
        description="Durable local Voice transport turn whose final transcript equals message",
    )
    agent_id: Optional[str] = Field(
        default=None,
        max_length=80,
        description="Lean runtime: which agent persona answers in a direct chat (default Echo)",
    )


class QueryResponse(BaseModel):
    """Response model for query endpoint."""
    response: str
    success: bool
    memory_count: int
    request_id: Optional[str] = None
    doc_sources: Optional[list] = None
    research: Optional[list[dict[str, Any]]] = None
    execution_id: Optional[str] = None
    trace_id: Optional[str] = None
    thread_state: Optional[dict[str, Any]] = None
    voice_turn_id: Optional[str] = None


def chat_controls(request: "QueryRequest") -> tuple[bool, str]:
    """(thinking, effort) for a turn: what the message carries, else the saved Chat settings. The terminal sends
    neither, so its chats follow the same setting as the app's."""
    thinking = request.thinking_enabled
    if thinking is None:
        thinking = bool(getattr(config, "chat_thinking_enabled", True))
    effort = request.reasoning_effort or str(getattr(config, "chat_reasoning_effort", "") or "medium")
    if effort not in {"minimal", "low", "medium", "high", "extra_high", "max", "ultra"}:
        effort = "medium"
    return thinking, effort


def _prepare_query_transport(request: QueryRequest, request_id: str) -> str:
    """Validate user-input transport without creating another intent router."""

    voice_turn_id = str(request.voice_turn_id or "").strip()
    if request.transport != "voice":
        if voice_turn_id:
            raise HTTPException(status_code=400, detail="voice_turn_id requires the Voice transport")
        return "web"
    if not voice_turn_id:
        raise HTTPException(status_code=400, detail="Voice transport requires a durable voice_turn_id")
    try:
        from agent.voice_transport import prepare_voice_turn_submission

        prepare_voice_turn_submission(
            voice_turn_id,
            session_id=_normalize_thread_id(request.thread_id),
            request_id=request_id,
            transcript=request.message,
        )
        from agent.live_voice import bind_request
        bind_request(voice_turn_id, _normalize_thread_id(request.thread_id), request_id)
    except Exception as exc:
        from agent.voice_transport import VoiceTransportError

        if isinstance(exc, VoiceTransportError):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise
    return "voice"


class QueryCancelRequest(BaseModel):
    request_id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    thread_id: str = Field(min_length=1, max_length=200)
    execution_id: str = Field(default="", max_length=128, pattern=r"^[A-Za-z0-9._:-]*$")
    voice_turn_id: Optional[str] = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")
    voice_transcript: Optional[str] = Field(default=None, max_length=10000)


class QueryQueueRequest(BaseModel):
    thread_id: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=50000)
    client_request_id: Optional[str] = Field(default=None)
    # From the claim, when the message couldn't start: it goes back to the front of the queue.
    claim_id: str = Field(default="", max_length=64)


@router.post("/query/queue")
async def queue_query(request: QueryQueueRequest):
    """Queue a follow-up prompt to run after the active turn finishes."""
    thread_id = _normalize_thread_id(request.thread_id)
    require_session_writable(thread_id)
    store = get_state_store()
    item = store.enqueue_turn(
        thread_id,
        message=request.message,
        client_request_id=request.client_request_id or str(uuid.uuid4()),
        claim_id=request.claim_id,
    )
    queue_length = len(store.list_queued_turns(thread_id))
    return {
        "queued": True,
        "thread_id": thread_id,
        "queue_length": queue_length,
        "client_request_id": item["client_request_id"],
    }


@router.get("/query/queue")
async def get_queued_queries(thread_id: str):
    """List pending queued turns for a Session."""
    key = _normalize_thread_id(thread_id)
    items = get_state_store().list_queued_turns(key)
    return {"thread_id": key, "queue": items, "paused": get_state_store().queue_paused(key)}


class QueryQueueEdit(BaseModel):
    thread_id: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=50000)


@router.patch("/query/queue/{client_request_id}")
async def edit_queued_query(client_request_id: str, request: QueryQueueEdit):
    """Change a follow-up that hasn't started yet."""
    key = _normalize_thread_id(request.thread_id)
    try:
        item = get_state_store().update_queued_turn(key, client_request_id, message=request.message)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="That message already started or was removed.")
    return {"thread_id": key, "item": item, "queue": get_state_store().list_queued_turns(key)}


@router.delete("/query/queue/{client_request_id}")
async def remove_queued_query(client_request_id: str, thread_id: str):
    key = _normalize_thread_id(thread_id)
    if get_state_store().update_queued_turn(key, client_request_id, remove=True) is None:
        raise HTTPException(status_code=404, detail="That message already started or was removed.")
    return {"thread_id": key, "queue": get_state_store().list_queued_turns(key)}


class QuerySteerRequest(BaseModel):
    thread_id: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=8000)
    client_request_id: Optional[str] = Field(default=None, max_length=128)
    # The message this follows up on (its client_request_id). Without it: the one that runs, or the newest that waits.
    request_id: Optional[str] = Field(default=None, max_length=128)


@router.post("/query/steer")
async def steer_query(request: QuerySteerRequest):
    """Add an instruction to the user's turn in this Session, read at its next safe checkpoint, or when it starts if
    it still waits for another run."""
    from agent.lean import steering

    key = _normalize_thread_id(request.thread_id)
    with _ACTIVE_QUERY_CANCEL_LOCK:
        mine = [rid for rid, row in _ACTIVE_QUERY_CANCELLATIONS.items() if row[0] == key]
        target = request.request_id or next((rid for rid in mine if rid == steering.running(key)), mine[-1] if mine else "")
        if target not in mine:
            raise HTTPException(status_code=409, detail="Nothing is running in this Session; send it as a message instead.")
        try:   # under the lock, so the request can't end between the check and this
            item = steering.add(key, request.message, request.client_request_id or "", target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"steered": True, "thread_id": key, "item": item, "pending": len(steering.pending(key, target))}


@router.post("/query/queue/claim")
async def claim_queued_query(thread_id: str, force: bool = False):
    """Claim one durable follow-up only after the Session has no active Turn.

    After Stop the queue is paused: nothing is claimed until the owner presses Run next
    (force=true, which also un-pauses it) or sends a new message.
    """
    key = _normalize_thread_id(thread_id)
    require_session_writable(key)
    with _ACTIVE_QUERY_CANCEL_LOCK:
        session_active = any(owner == key for owner, _event, _execution in _ACTIVE_QUERY_CANCELLATIONS.values())
    if session_active:
        raise HTTPException(status_code=409, detail="This Session still has an active Turn.")
    item = get_state_store().claim_queued_turn(key, force=force)
    return {
        "thread_id": key,
        "claimed": item is not None,
        "item": item,
        "paused": get_state_store().queue_paused(key),
        "queue_length": len(get_state_store().list_queued_turns(key)),
    }


@router.post("/query/cancel")
async def cancel_query(request: QueryCancelRequest):
    """Cancel one exact request; never infer by newest Session activity."""
    with _ACTIVE_QUERY_CANCEL_LOCK:
        active = _ACTIVE_QUERY_CANCELLATIONS.get(request.request_id)
    if active is None:
        return {"cancelled": False, "request_id": request.request_id, "reason": "not_active"}
    owner_session, event, execution_id = active
    if owner_session != _normalize_thread_id(request.thread_id):
        raise HTTPException(status_code=409, detail="Cancellation request belongs to a different Session")
    if request.execution_id and execution_id and request.execution_id != execution_id:
        raise HTTPException(status_code=409, detail="Cancellation request belongs to a different Execution")
    if request.voice_turn_id:
        if not str(request.voice_transcript or "").strip():
            raise HTTPException(status_code=400, detail="Voice cancellation requires its exact final transcript")
        try:
            from agent.voice_transport import (
                bind_voice_turn_submission,
                cancel_voice_playback,
                prepare_voice_turn_submission,
            )

            prepare_voice_turn_submission(
                request.voice_turn_id,
                session_id=owner_session,
                request_id=request.request_id,
                transcript=str(request.voice_transcript or ""),
            )
            if execution_id:
                execution = get_state_store().get_execution(execution_id)
                if execution is None or execution.session_id != owner_session:
                    raise HTTPException(status_code=409, detail="Voice cancellation Execution is unavailable")
                bind_voice_turn_submission(
                    request.voice_turn_id,
                    session_id=owner_session,
                    request_id=request.request_id,
                    execution_id=execution.id,
                    task_run_id=str(execution.task_run_id or ""),
                    query_completed=True,
                )
            cancel_voice_playback(request.voice_turn_id, session_id=owner_session)
        except HTTPException:
            raise
        except Exception as exc:
            from agent.voice_transport import VoiceTransportError

            if isinstance(exc, VoiceTransportError):
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            raise
    event.set()
    # Stop means stop: queued follow-ups (and steers moved to the queue) wait for the owner.
    get_state_store().set_queue_paused(owner_session, True)
    # The journal is not marked here: the run's collector marks it "cancelled" when the turn has actually stopped
    # (below, after its last events). Marking it now let a reader stop before the final events arrived.
    # The stopped turn's own background work ends now (a foreground command ends with its turn). Servers it
    # started keep running and are listed, so the app can offer to stop them (POST /lean/terminal/stop-servers).
    try:
        from agent.lean.terminal import stop_cancelled_processes

        processes = stop_cancelled_processes()
    except Exception:
        processes = {"stopped": [], "servers_running": []}
    return {
        "cancelled": True,
        "request_id": request.request_id,
        "execution_id": execution_id,
        "thread_id": owner_session,
        "processes_stopped": processes["stopped"],
        "servers_running": processes["servers_running"],
    }


@router.post("/query", response_model=QueryResponse)
def query(request: QueryRequest):
    """
    Process a user query through the agent.

    Args:
        request: Query request with message.

    Returns:
        Agent response.
    """
    request_id = str(request.client_request_id or "").strip() or str(uuid.uuid4())
    cancel_event = threading.Event()
    _register_query_cancellation(
        request_id, request.thread_id or "default", cancel_event
    )
    from agent.code_tasks import was_cancelled
    if was_cancelled(request_id):
        cancel_event.set()
    _metric_inc("requests", 1)
    try:
        source = _prepare_query_transport(request, request_id)
        logger.debug(
            "Query request_id={} thread_id={} include_memory={} msg_len={}",
            request_id,
            _normalize_thread_id(request.thread_id),
            bool(request.include_memory),
            len((request.message or "")),
        )
        # The explicit Session exists independently of model readiness. Every
        # accepted message proceeds to process_query so the canonical runtime
        # creates an Execution before provider/understanding failure is recorded.
        _record_session_message(request.thread_id, request.message)
        agent = get_agent(request.thread_id)
        # process_query restores Session scope under its request lock. Query
        # payloads do not override backend-selected workspace/mode.
        thread_state = get_state_store().get_thread_state(request.thread_id).model_dump()
        handler = _EventSink()
        _controls = chat_controls(request)
        response, success = agent.process_query(
            request.message,
            include_memory=request.include_memory,
            callbacks=[handler],
            thread_id=request.thread_id,
            source=source,
            cancel_event=cancel_event,
            request_id=request_id,
            thinking_enabled=_controls[0],
            reasoning_effort=_controls[1],
        )
        doc_sources = agent.get_last_doc_sources() if request.include_memory else []
        store = get_state_store()
        latest_state = store.get_thread_state(request.thread_id).model_dump()
        worker_execution_id = agent.completed_execution_id_for_current_worker()
        if not worker_execution_id and not request.voice_turn_id:
            worker_execution_id = str(latest_state.get("last_execution_id") or "")
        if request.voice_turn_id and not worker_execution_id:
            raise RuntimeError("Voice query completed without an exact worker Execution identity")
        execution = store.get_execution(worker_execution_id) if worker_execution_id else None
        if request.voice_turn_id and execution is None:
            raise RuntimeError("Voice query completed without its durable Execution")
        if request.voice_turn_id and execution is not None:
            from agent.voice_transport import bind_voice_turn_submission

            bind_voice_turn_submission(
                request.voice_turn_id,
                session_id=_normalize_thread_id(request.thread_id),
                request_id=request_id,
                execution_id=execution.id,
                task_run_id=str(execution.task_run_id or ""),
                query_completed=True,
            )

        return QueryResponse(
            response=response,
            success=success,
            memory_count=agent.memory.memory_count,
            request_id=request_id,
            doc_sources=doc_sources,
            research=[],
            execution_id=execution.id if execution else None,
            trace_id=execution.trace_id if execution else None,
            thread_state=latest_state or thread_state,
            voice_turn_id=request.voice_turn_id,
        )
    except Exception as e:
        if request.voice_turn_id:
            try:
                from agent.voice_transport import fail_voice_turn

                fail_voice_turn(
                    request.voice_turn_id,
                    session_id=_normalize_thread_id(request.thread_id),
                    error_code="voice_query_failed",
                )
            except Exception:
                pass
        _metric_inc("errors", 1)
        diagnostic_id = hashlib.sha256(
            f"{request_id}:{type(e).__name__}:{e}".encode("utf-8", errors="ignore")
        ).hexdigest()[:12]
        logger.exception(
            "Query failed request_id={} diagnostic_id={}", request_id, diagnostic_id
        )
        raise HTTPException(
            status_code=500,
            detail={"message": _safe_stream_failure(e), "diagnostic_id": diagnostic_id},
        )
    finally:
        _release_query_cancellation(request_id, cancel_event)


def _record_session_message(thread_id: Optional[str], message: str) -> None:
    tid = _normalize_thread_id(thread_id)
    if not tid:
        return
    from agent.threads import get_thread_manager
    manager = get_thread_manager()
    if manager.get_thread(tid) is None:
        # Session creation belongs exclusively to POST /threads (the explicit
        # New Session/+ UI). Query completion must never manufacture a sidebar
        # Session from a missing/default/stale id.
        logger.warning("Skipped message metadata for unknown Session {}; no Session was created", tid)
        return
    manager.record_user_message(tid, message)


# ── Observability Dashboard (v6.0.0) ────────────────────────────────

@router.post("/query/stream")
async def query_stream(request: QueryRequest):
    from agent.query_journal import get_query_journal
    journal = get_query_journal()
    session = _normalize_thread_id(request.thread_id)
    q: queue.Queue = queue.Queue()
    request_id = str(request.client_request_id or "").strip() or str(uuid.uuid4())
    fingerprint = hashlib.sha256(request.model_dump_json().encode()).hexdigest()
    cancel_event = threading.Event()
    with _ACTIVE_QUERY_CANCEL_LOCK:
        require_session_writable(session)
        try:
            claimed = journal.claim(request_id, session, fingerprint)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not claimed:
            return _journal_response(request_id, session, 0, replay=True)
        # The owner is talking again: a queue paused by Stop may continue after this turn.
        get_state_store().set_queue_paused(session, False)
        _register_query_cancellation(request_id, session, cancel_event)
    _metric_inc("requests", 1)

    logger.debug(
        "QueryStream request_id={} thread_id={} include_memory={} msg_len={}",
        request_id,
        _normalize_thread_id(request.thread_id),
        bool(request.include_memory),
        len((request.message or "")),
    )
    # Unknown Session ids still fail closed in _record_session_message. Provider
    # and coding readiness are diagnosed only after the Turn owns an Execution.
    try:
        source = _prepare_query_transport(request, request_id)
        _record_session_message(request.thread_id, request.message)
        agent = get_agent(request.thread_id)
        _controls = chat_controls(request)
        _start_agent_thread(
            agent=agent,
            message=request.message,
            include_memory=request.include_memory,
            thread_id=request.thread_id,
            workspace=request.workspace,
            request_id=request_id,
            q=q,
            cancel_event=cancel_event,
            thinking_enabled=_controls[0],
            reasoning_effort=_controls[1],
            source=source,
            voice_turn_id=str(request.voice_turn_id or ""),
            agent_id=str(request.agent_id or ""),
        )
    except Exception as exc:
        cancel_event.set()
        _release_query_cancellation(request_id, cancel_event)
        journal.append(request_id, {"type": "error", "message": _safe_stream_failure(exc), "request_id": request_id})
        journal.finish(request_id, "failed")
        if request.voice_turn_id:
            try:
                from agent.voice_transport import fail_voice_turn

                fail_voice_turn(
                    str(request.voice_turn_id),
                    session_id=str(request.thread_id or "default"),
                    error_code="voice_query_start_failed",
                )
            except Exception as voice_exc:
                logger.warning(
                    "Voice transport startup failure could not be persisted voice_turn_id={} request_id={} error_type={}",
                    request.voice_turn_id,
                    request_id,
                    type(voice_exc).__name__,
                )
        raise

    def collect():
        # The collector belongs to the run, not the HTTP connection. A browser
        # disconnect only detaches a reader and never cancels governed work.
        first = True
        startup_timeout = max(
            1.0,
            float(getattr(config, "stream_startup_timeout_seconds", 15.0) or 15.0),
        )
        try:
            while True:
                try:
                    item = q.get(timeout=startup_timeout if first else 60)
                except queue.Empty:
                    if not first:
                        continue
                    cancel_event.set()
                    journal.append(request_id, {
                                "type": "error",
                                "message": "The selected model did not start responding in time. This run was cancelled.",
                                "request_id": request_id,
                                "at": time.time(),
                            })
                    break
                first = False
                if item is None:
                    break
                journal.append(request_id, item)
        except Exception as exc:
            cancel_event.set()
            logger.exception("Stream journal failed request_id={}", request_id)
            journal.append(request_id, {"type": "error", "message": _safe_stream_failure(exc), "request_id": request_id})
        finally:
            journal.finish(request_id, "cancelled" if cancel_event.is_set() else "completed")
            _release_query_cancellation(request_id, cancel_event)

    threading.Thread(target=collect, name="query-journal", daemon=True).start()
    return _journal_response(request_id, session, 0)


def _journal_response(request_id: str, session: str, after: int, replay: bool = False):
    from agent.query_journal import get_query_journal
    from api.stream_shutdown import TURNS_CLOSED
    journal = get_query_journal()
    if not journal.get(request_id, session):
        raise HTTPException(404, "Run not found in this chat, or its replay expired.")

    async def events():
        cursor = after
        while True:
            items = await anyio.to_thread.run_sync(lambda: journal.read(request_id, cursor))
            for item in items:
                cursor = item["_replay_seq"]
                # Stored sound is never played twice after reconnection.
                if replay and item.get("type") == "voice_audio":
                    continue
                yield (json.dumps({**item, "_recovered": replay}, ensure_ascii=False) + "\n").encode()
            if not items:
                run = journal.get(request_id, session)
                if not run or run["status"] != "running":
                    # The collector finishes a run only after its last event, so a read after seeing that status misses
                    # nothing. Without it, events written between the read above and this check were dropped: the
                    # reply's end, agent_done and final (harness evaluation: 4 of 84 live turns ended early).
                    if run and await anyio.to_thread.run_sync(lambda: journal.read(request_id, cursor)):
                        continue
                    yield (json.dumps({"type": "journal_done", "status": run["status"] if run else "expired", "_replay_seq": cursor}) + "\n").encode()
                    return
                if TURNS_CLOSED.is_set():
                    return  # the server is stopping and this turn didn't end in time; the reader asks again later
                await anyio.sleep(0.2)

    return StreamingResponse(events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Request-Id": request_id})


@router.get("/query/runs")
def query_runs(thread_id: str):
    from agent.query_journal import get_query_journal
    session = _normalize_thread_id(thread_id)
    items = get_query_journal().list(session)
    if items and items[0]["status"] == "interrupted":
        # An answer that goes on after a restart, or a routine, has no run of its own here. Without this the cut-off run
        # stays the newest one, and every start shows it again under the later answer.
        last = next(iter(get_state_store().list_executions(session, limit=1)), None)
        items[0]["continued"] = bool(last and last.created_at > items[0]["updated"])
    return {"items": items}


@router.get("/query/runs/{request_id}/events")
def replay_query(request_id: str, thread_id: str, after: int = Query(default=0, ge=0)):
    return _journal_response(request_id, _normalize_thread_id(thread_id), after, replay=True)
