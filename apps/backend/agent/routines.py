"""
Routines module for EchoSpeak.
Provides scheduled and webhook-triggered automation routines.
"""

from agent.atomic_replace import replace as atomic_replace
from agent.local_time import LOCAL
import os
import json
import uuid
import threading
import time
import shutil
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any, Callable
from pathlib import Path
from pydantic import BaseModel, Field
from loguru import logger

try:
    from croniter import croniter
except Exception:
    croniter = None


# The same webhook within this time is a sender's retry or a replay of an old request, not a new event.
SAME_EVENT = timedelta(hours=1)

ROUTINES_DIR = Path(__file__).parent.parent / "routines"


def _default_routines_dir() -> Path:
    """Keep browser storage compatible while desktop follows its owned data root."""
    if os.getenv("ECHOSPEAK_RUNTIME_KIND", "").strip().lower() == "desktop":
        from config import DATA_DIR

        return Path(DATA_DIR) / "routines"
    return ROUTINES_DIR


def next_time(schedule: str, after: Optional[datetime] = None, *, back: bool = False) -> str:
    """The next time a cron schedule comes round on the local clock, with that day's UTC offset (ISO 8601).

    ``back``: the last time it came round before then, instead."""
    times = croniter(schedule, (after or datetime.now(timezone.utc)).astimezone(LOCAL))
    step = times.get_prev if back else times.get_next
    at = step(datetime)
    every_hour = croniter.expand(schedule)[0][1] == ["*"]  # "*", "*/1" and "0-23" alike
    while at.fold and at.utcoffset() != at.replace(fold=0).utcoffset() and not every_hour:
        # The clocks went back and this hour comes a second time: a routine for a set hour already had its turn.
        # (croniter sets fold on every time it finds going back, so the offsets decide.)
        at = step(datetime)
    return at.isoformat()


class Routine(BaseModel):
    """Routine schema for scheduled/webhook actions."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    description: Optional[str] = ""
    enabled: bool = True
    trigger_type: str = "schedule"  # "schedule" | "once" | "webhook" | "manual"
    schedule: Optional[str] = None  # Cron expression for scheduled routines
    # "once": the moment it fires (ISO 8601 with its UTC offset). After it fires it's disabled, not deleted.
    run_at: Optional[str] = None
    webhook_path: Optional[str] = None  # URL path for webhook routines
    webhook_seen: Dict[str, str] = Field(default_factory=dict)  # webhooks that ran in the last SAME_EVENT -> when
    action_type: str = "query"  # "query" (run an agent) | "remind" (post a message, no model call) | "tool" | "skill"
    action_config: Dict[str, Any] = Field(default_factory=dict)  # Query text, tool name/args, etc.
    last_run: Optional[str] = None
    next_run: Optional[str] = None
    run_count: int = 0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: Dict[str, Any] = Field(default_factory=dict)
    delivery_channels: List[str] = Field(default_factory=lambda: ["web"])  # discord, telegram, email, whatsapp, web
    project_id: str = ""
    session_id: str = ""
    missed_run_policy: str = "run_next"
    last_task_id: str = ""
    last_result_status: str = ""
    last_error: str = ""
    # Occurrences that started and now wait for the owner (interrupted, an approval, a question): the time each
    # was due -> its work ID. The schedule goes on without them.
    open_runs: Dict[str, str] = Field(default_factory=dict)
    # Its times carry the UTC offset of their own day. Versions that didn't write this used the offset of the day
    # they were saved (RoutineManager._correct_offset).
    exact_offsets: bool = False


class RoutineManager:
    """Manages routine storage, scheduling, and execution."""
    
    def __init__(self, routines_dir: Optional[Path] = None):
        self.routines_dir = routines_dir or _default_routines_dir()
        self.routines_dir.mkdir(parents=True, exist_ok=True)
        self._cache: Dict[str, Routine] = {}
        self._scheduler_thread: Optional[threading.Thread] = None
        self._scheduler_stop = threading.Event()
        self._on_run: Optional[Callable[[Routine], Any]] = None
        self._load_all()
    
    def _routine_path(self, routine_id: str) -> Path:
        return self.routines_dir / f"{routine_id}.json"
    
    def _load_all(self) -> None:
        """Load all routines into cache."""
        try:
            for file in self.routines_dir.glob("*.json"):
                try:
                    data = json.loads(file.read_text(encoding="utf-8"))
                    routine = Routine(**data)
                    self._cache[routine.id] = routine
                    if not routine.exact_offsets:
                        self._correct_offset(routine)
                except Exception as e:
                    self._fail_corrupt_routine(file, e)
        except Exception as e:
            if isinstance(e, RuntimeError):
                raise
            raise RuntimeError(f"Failed to load Routines from {self.routines_dir}: {e}") from e

    def _correct_offset(self, routine: Routine) -> None:
        """Once, for a routine an older version saved: a time across a clock change had the wrong UTC offset, an hour off.

        The clock time saved is the one the owner chose, so it stays and gets its own day's offset. If that moment
        has passed, it runs at the next check. Left alone: a run that is already due (it may have started, and its
        time is its identity), and a time saved in another time zone."""
        routine.exact_offsets = True
        try:
            due = datetime.fromisoformat(str(routine.next_run or "").replace("Z", "+00:00"))
            saved = routine.created_at if routine.trigger_type == "once" else routine.updated_at  # when due was worked out
            then = datetime.fromisoformat(saved.replace("Z", "+00:00")).astimezone()
            if due > datetime.now(timezone.utc) and due.utcoffset() == then.utcoffset() != due.astimezone().utcoffset():
                routine.next_run = due.replace(tzinfo=None).astimezone().isoformat()
                if routine.trigger_type == "once":
                    routine.run_at = routine.next_run
        except Exception as e:
            logger.debug(f"Left the next run of routine {routine.id} as it was: {e}")
        try:
            self._save_routine(routine)  # with the mark, also when nothing changed: after a move it would look wrong
        except OSError:
            pass  # logged there; it is looked at again on the next start

    def _fail_corrupt_routine(self, path: Path, error: Exception) -> None:
        quarantine = self.routines_dir / "corrupt-state" / f"{int(time.time())}-{uuid.uuid4().hex[:8]}"
        note = "quarantine copy could not be created"
        try:
            quarantine.mkdir(parents=True, exist_ok=False)
            copy = quarantine / path.name
            shutil.copy2(path, copy)
            guide = quarantine / "RECOVERY.txt"
            guide.write_text(
                "EchoSpeak Routine recovery\n\n"
                f"Authoritative file: {path}\nQuarantine copy: {copy}\nError: {error}\n\n"
                "Keep EchoSpeak stopped, repair or restore the authoritative JSON, then restart. "
                "The original file was not changed.\n",
                encoding="utf-8",
            )
            note = f"quarantine copy: {copy}; recovery guide: {guide}"
        except Exception as quarantine_error:
            note = f"quarantine failed: {quarantine_error}"
        raise RuntimeError(
            f"Routine registry is unreadable at {path}; the authoritative file was not overwritten; {note}. ({error})"
        ) from error
    
    def list_routines(self, enabled_only: bool = False) -> List[Routine]:
        """List all routines."""
        routines = list(self._cache.values())
        if enabled_only:
            routines = [r for r in routines if r.enabled]
        return routines
    
    def get_routine(self, routine_id: str) -> Optional[Routine]:
        """Get a routine by ID."""
        return self._cache.get(routine_id)
    
    def get_routine_by_webhook(self, webhook_path: str) -> Optional[Routine]:
        """Get a routine by webhook path."""
        for routine in self._cache.values():
            if routine.webhook_path == webhook_path and routine.enabled:
                return routine
        return None
    
    def accept_event(self, routine_id: str, event: str) -> str:
        """The run ID for a webhook's event, or "" when the same event already ran in the last SAME_EVENT.

        It is remembered here, before the run starts and on disk, so neither two copies at once nor a restart
        in between runs it twice."""
        routine = self._cache.get(routine_id)
        now = datetime.now(timezone.utc)
        seen = {k: at for k, at in routine.webhook_seen.items() if now - datetime.fromisoformat(at) < SAME_EVENT}
        if event in seen:
            return ""
        before, routine.webhook_seen = routine.webhook_seen, {**seen, event: now.isoformat()}
        try:
            self._save_routine(routine)
        except Exception:
            routine.webhook_seen = before  # it won't run, so sending it again is not a repeat
            raise
        # The time makes it a run of its own: the work ledger never repeats a run it already knows.
        return f"{event}@{now.isoformat()}"

    def _forget_event(self, routine: Routine, run_id: str) -> None:
        """The event's run never started, so sending it again is not a repeat."""
        event = run_id.partition("@")[0]
        if event in routine.webhook_seen:
            routine.webhook_seen = {k: at for k, at in routine.webhook_seen.items() if k != event}
            self._save_routine(routine)

    def create_routine(
        self,
        name: str,
        trigger_type: str = "schedule",
        schedule: Optional[str] = None,
        webhook_path: Optional[str] = None,
        action_type: str = "query",
        action_config: Optional[Dict[str, Any]] = None,
        description: Optional[str] = "",
        enabled: bool = True,
        metadata: Optional[Dict[str, Any]] = None,
        delivery_channels: Optional[List[str]] = None,
        project_id: str = "",
        session_id: str = "",
        missed_run_policy: str = "run_next",
        run_at: Optional[str] = None,
        routine_id: str = "",
    ) -> Routine:
        """Create a new routine."""
        if routine_id and self.get_routine(routine_id):
            return self.get_routine(routine_id)
        routine = Routine(
            **({"id": routine_id} if routine_id else {}),
            name=name.strip(),
            description=description or "",
            enabled=enabled,
            trigger_type=trigger_type,
            schedule=schedule,
            run_at=run_at,
            webhook_path=webhook_path,
            action_type=action_type,
            action_config=action_config or {},
            metadata=metadata or {},
            delivery_channels=list(delivery_channels or ["web"]),
            project_id=str(project_id or ""),
            session_id=str(session_id or ""),
            missed_run_policy=str(missed_run_policy or "run_next"),
            exact_offsets=True,
        )
        
        # Calculate next run time for scheduled routines
        if routine.trigger_type == "schedule" and routine.schedule and croniter:
            try:
                routine.next_run = next_time(routine.schedule)
            except Exception as e:
                logger.warning(f"Invalid cron expression for routine {name}: {e}")
        elif routine.trigger_type == "once" and routine.run_at:
            routine.next_run = routine.run_at

        self._save_routine(routine)
        self._cache[routine.id] = routine
        logger.info(f"Created routine: {routine.name} ({routine.id})")
        return routine
    
    def update_routine(
        self,
        routine_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        enabled: Optional[bool] = None,
        trigger_type: Optional[str] = None,
        schedule: Optional[str] = None,
        webhook_path: Optional[str] = None,
        action_type: Optional[str] = None,
        action_config: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        delivery_channels: Optional[List[str]] = None,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
        missed_run_policy: Optional[str] = None,
        run_at: Optional[str] = None,
    ) -> Optional[Routine]:
        """Update an existing routine."""
        routine = self._cache.get(routine_id)
        if not routine:
            return None
        # The Routines page sends the whole form, so a value that is passed is not always a change.
        rescheduled = not routine.next_run or any(
            new is not None and new != old for new, old in
            ((schedule, routine.schedule), (trigger_type, routine.trigger_type), (enabled, routine.enabled)))
        if run_at is not None:
            routine.run_at = run_at

        if name is not None:
            routine.name = name.strip()
        if description is not None:
            routine.description = description
        if enabled is not None:
            routine.enabled = enabled
        if trigger_type is not None:
            routine.trigger_type = trigger_type
        if schedule is not None:
            routine.schedule = schedule
        if webhook_path is not None:
            routine.webhook_path = webhook_path
        if action_type is not None:
            routine.action_type = action_type
        if action_config is not None:
            routine.action_config = action_config
        if metadata is not None:
            routine.metadata = metadata
        if delivery_channels is not None:
            routine.delivery_channels = list(delivery_channels)
        if project_id is not None:
            routine.project_id = str(project_id)
        if session_id is not None:
            routine.session_id = str(session_id)
        if missed_run_policy is not None:
            routine.missed_run_policy = str(missed_run_policy)
        
        routine.updated_at = datetime.now(timezone.utc).isoformat()
        
        # Recalculate next run time, only when the schedule changed or was switched on: a routine that is due
        # stays due when its name or chat changes.
        if rescheduled and routine.trigger_type == "schedule" and routine.schedule and croniter:
            try:
                routine.next_run = next_time(routine.schedule)
            except Exception as e:
                logger.warning(f"Invalid cron expression: {e}")
        elif routine.trigger_type == "once" and run_at is not None:
            routine.next_run = run_at  # a moved one-time reminder fires at its new moment

        self._save_routine(routine)
        logger.info(f"Updated routine: {routine.name} ({routine.id})")
        return routine
    
    def delete_routine(self, routine_id: str) -> bool:
        """Delete a routine."""
        routine = self._cache.get(routine_id)
        if not routine:
            return False
        
        try:
            file_path = self._routine_path(routine_id)
            if file_path.exists():
                file_path.unlink()
            del self._cache[routine_id]
            logger.info(f"Deleted routine: {routine.name} ({routine_id})")
            return True
        except Exception as e:
            logger.error(f"Failed to delete routine {routine_id}: {e}")
            return False
    
    def mark_run(self, routine_id: str, *, success: bool, task_id: str = "", error: str = "", open_run: str = "") -> None:
        """Mark a routine as run, updating last_run and next_run.

        ``open_run`` is an occurrence that waited for the owner (Routine.open_runs) and is now over. The
        schedule moved on when it began to wait, and the result of a later run stays the routine's last one."""
        routine = self._cache.get(routine_id)
        if not routine:
            return
        
        now = datetime.now(timezone.utc)
        routine.run_count += 1
        if open_run:
            routine.open_runs.pop(open_run, None)
            if routine.last_run and datetime.fromisoformat(routine.last_run) > datetime.fromisoformat(open_run):
                self._save_routine(routine)
                return
        routine.last_run = now.isoformat()
        routine.last_task_id = str(task_id or "")
        routine.last_result_status = "complete" if success else "failed"
        routine.last_error = str(error or "")[:1000]
        routine.updated_at = now.isoformat()
        
        if open_run:
            pass  # next_run already belongs to a later occurrence
        elif routine.trigger_type == "schedule" and routine.schedule and croniter:
            try:
                routine.next_run = next_time(routine.schedule, now)
            except Exception:
                pass
        elif routine.trigger_type == "once":
            # Done: kept (disabled) so the Routines page can show it ran; never fires again.
            routine.next_run = None
            routine.enabled = False

        self._save_routine(routine)
    
    def _leave_open(self, routine: Routine, due: str, result: Dict[str, Any], checked_at: datetime) -> None:
        """An occurrence started and now waits for the owner: keep it for them and move the schedule on.

        It is not started again by itself, because some of its actions may already have happened."""
        routine.open_runs[due] = str(result["work_id"])
        try:
            routine.next_run = next_time(routine.schedule)
            if result.get("started_earlier"):
                # EchoSpeak was closed since, so a later time may have been missed: run the last one, once.
                missed = next_time(routine.schedule, checked_at, back=True)
                if datetime.fromisoformat(missed) > datetime.fromisoformat(due):
                    routine.next_run = missed
        except Exception as e:
            logger.warning(f"Could not schedule the next run of routine {routine.name}: {e}")
        self._save_routine(routine)

    def _finish_open_runs(self, routine: Routine) -> None:
        """Go on with the waiting occurrences the owner has dealt with: run what they approved, deliver what finished."""
        from agent.coordination_service import coordinator

        states = {work["id"]: work["status"] for work in coordinator().view("works")}
        for due, work_id in list(routine.open_runs.items()):
            if work_id not in states:
                # The record is gone, so running this occurrence would start it from the beginning.
                del routine.open_runs[due]
                self._save_routine(routine)
            elif states[work_id] in {"ready", "completed", "failed", "cancelled"}:
                result = self._on_run(routine.model_copy(deep=True, update={"next_run": due}))
                if isinstance(result, dict) and not result.get("deferred"):
                    self.mark_run(routine.id, success=bool(result.get("success", False)), task_id=str(result.get("task_id") or ""),
                                  error=str(result.get("error") or ""), open_run=due)

    def _save_routine(self, routine: Routine) -> None:
        """Save routine to disk."""
        file_path = self._routine_path(routine.id)
        try:
            temp = file_path.with_suffix(f".tmp.{os.getpid()}.{time.time_ns()}")
            with temp.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(routine.model_dump_json(indent=2) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            atomic_replace(temp, file_path)
        except Exception as e:
            logger.error(f"Failed to save routine {routine.id}: {e}")
            raise
    
    def set_run_callback(self, callback: Callable[[Routine], Any]) -> None:
        """Set callback for routine execution."""
        self._on_run = callback
    
    def start_scheduler(self, interval_seconds: int = 60) -> None:
        """Start the scheduler thread."""
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return
        
        self._scheduler_stop.clear()
        
        def _scheduler_loop():
            while not self._scheduler_stop.is_set():
                try:
                    self._check_scheduled_routines()
                except Exception as e:
                    logger.error(f"Scheduler error: {e}")
                self._scheduler_stop.wait(interval_seconds)
        
        self._scheduler_thread = threading.Thread(target=_scheduler_loop, daemon=True)
        self._scheduler_thread.start()
        logger.info("Routine scheduler started")
    
    def stop_scheduler(self) -> None:
        """Stop the scheduler thread."""
        self._scheduler_stop.set()
        if self._scheduler_thread:
            self._scheduler_thread.join(timeout=5)
        logger.info("Routine scheduler stopped")
    
    def _check_scheduled_routines(self) -> None:
        """Check and run any scheduled routines that are due."""
        from agent.delivery import drain
        drain()
        from agent.coordination_service import recover_reviews
        recover_reviews()
        try:
            # Echo checks in about things that need the owner (agent/checkins.py; no model call).
            from agent import checkins
            checkins.tick()
        except Exception as exc:
            logger.warning(f"Check-in skipped: {exc}")
        if not self._on_run:
            return
        
        now = datetime.now(timezone.utc)
        for routine in self.list_routines(enabled_only=True):
            if routine.trigger_type not in {"schedule", "once"}:
                continue
            if routine.open_runs:
                try:
                    self._finish_open_runs(routine)
                except Exception as e:
                    logger.error(f"Could not finish the waiting runs of routine {routine.id}: {e}")
            if not routine.next_run:
                continue

            try:
                next_run = datetime.fromisoformat(routine.next_run.replace("Z", "+00:00"))
                if next_run <= now:
                    logger.info(f"Running scheduled routine: {routine.name}")
                    due = routine.next_run
                    result = self._on_run(routine)
                    if isinstance(result, dict) and result.get("deferred"):
                        if result.get("work_id") and routine.trigger_type == "schedule" and croniter:
                            self._leave_open(routine, due, result, now)
                            continue
                        # Not now (the chat is mid-reply, or Stop everything is on): still due, retried next check.
                        continue
                    success = isinstance(result, dict) and bool(result.get("success", False))
                    self.mark_run(
                        routine.id,
                        success=success,
                        task_id=str(result.get("task_id") or "") if isinstance(result, dict) else "",
                        error=str(result.get("error") or "") if isinstance(result, dict) else "",
                    )
            except Exception as e:
                logger.error(f"Error checking routine {routine.id}: {e}")
                self.mark_run(routine.id, success=False, error=str(e))
    
    def run_routine(self, routine_id: str, *, event_id: str = "", payload: Optional[dict] = None) -> bool:
        """Run a routine now: manually, or for an event. ``payload`` is the event's data (a signed
        webhook's JSON body); it belongs to this occurrence only and is never saved on the routine."""
        routine = self._cache.get(routine_id)
        if not routine:
            return False

        # A Routine is a trigger/configuration owner, never an execution owner.
        # Without the API coordinator callback there is no canonical Task/Turn.
        if self._on_run:
            try:
                occurrence = routine.model_copy(deep=True)
                occurrence.metadata["event_id"] = event_id or "manual:" + str(uuid.uuid4())
                if payload is not None:
                    occurrence.action_config["webhook_body"] = payload
                result = self._on_run(occurrence)
            except Exception as e:
                logger.error(f"Failed to run routine {routine_id}: {e}")
                self.mark_run(routine_id, success=False, error=str(e))
                return False
        else:
            error = "Routine coordinator is unavailable; no Product Task or Turn was created"
            logger.warning(f"Routine '{routine.name}' blocked: {error}")
            self.mark_run(routine_id, success=False, error=error)
            return False
        
        if isinstance(result, dict) and result.get("deferred"):
            if not result.get("work_id"):
                self._forget_event(routine, event_id)
            return False  # keep the same occurrence due, including approval waits
        success = isinstance(result, dict) and bool(result.get("success", False))
        self.mark_run(
            routine_id,
            success=success,
            task_id=str(result.get("task_id") or "") if self._on_run and isinstance(result, dict) else "",
            error=str(result.get("error") or "") if self._on_run and isinstance(result, dict) else "",
        )
        return success


# Global routine manager instance
_routine_manager: Optional[RoutineManager] = None


def get_routine_manager() -> RoutineManager:
    """Get the global routine manager instance."""
    global _routine_manager
    if _routine_manager is None:
        _routine_manager = RoutineManager()
    return _routine_manager
