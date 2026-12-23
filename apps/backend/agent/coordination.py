"""Native work coordination, owned by StateStore's authoritative JSON store.

This is an application state contract around Lean, not a second agent runtime.
One atomic document commits work, action intent, approvals and delivery together.
The backend's existing process lock is the single-writer boundary. External
effects remain at-least-once/unknown: we never infer that a lost receipt is safe
to repeat.
"""
from __future__ import annotations

import contextvars
import copy
import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

VERSION = 1
BUCKETS = ("works", "attempts", "actions", "approvals", "deliveries", "proposals", "responsibilities", "notes", "posts")
TERMINAL = {"completed", "failed", "cancelled"}
WAITING = {"waiting_input", "waiting_approval", "waiting_dependency", "retry_wait", "blocked", "unknown", "interrupted", "paused"}
STATES = TERMINAL | WAITING | {"ready", "running", "verifying"}
_CURRENT = contextvars.ContextVar("echo_work_context", default=None)
WORK_BUDGET_DEFAULTS = {"tokens": 64000, "seconds": 900, "children": 6}
# Helpers, automations and budgets the owner set on an agent. The owner's own chats have no token or time budget
# (`open_budget`, owner decision 22 December 2026): agent/lean/stuck.py stops them when they go in circles.
WORK_BUDGET_CAPS = {"tokens": 256000, "seconds": 3600, "children": 6}


# The most waiting on cards one attempt is credited, in all: answered cards can't stretch an attempt without limit.
PAUSE_CAP_S = 3600.0


def work_seconds(attempt: dict, now: float | None = None) -> float:
    """Seconds an attempt has worked: wall time since it started, less the time it waited for cards the owner
    answered (pause_clock / resume_clock; the owner's yes of 15 December 2026, tasks-design-1215 SPEC §3.6 PR 1b,
    clock part only). A card still open, or one that timed out or was cancelled, is charged as work time: only an
    answer credits the wait, so a loop of unanswered cards can't buy itself time (review of #406)."""
    now = time.time() if now is None else now
    return max(0.0, now - float(attempt["started_at"]) - float(attempt.get("paused_s") or 0.0))


def _credit(attempt: dict, now: float) -> float:
    """What the open pause earns when the owner answered: the wait up to now, at most as long as the card could wait
    (its `at_most`, required when the clock is paused) and at most what is left of PAUSE_CAP_S."""
    waited = max(0.0, now - float(attempt["paused_since"]))
    room = max(0.0, PAUSE_CAP_S - float(attempt.get("paused_s") or 0.0))
    return min(waited, float(attempt["pause_at_most"]), room)


def _open(row: dict) -> list:
    """The resources with no limit on this work. Rows from before 11.19 name them `renewable_budget`."""
    return row.get("open_budget", row.get("renewable_budget", []))


class WorkBudgetExhausted(PermissionError):
    def __init__(self, resource: str, limit: int):
        super().__init__(f"Work budget exhausted ({resource})")
        self.resource = resource
        self.limit = limit


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def operation_snapshot(tool: str, args: dict, base_path: str = "") -> dict:
    """Exact arguments + filesystem identities, without reading credentials."""
    resources = {}
    for key in ("path", "file_path", "source", "destination", "cwd"):
        value = args.get(key)
        if not isinstance(value, str) or not value or "://" in value:
            continue
        path = Path(os.path.expanduser(value))
        if not path.is_absolute() and base_path:
            path = Path(base_path) / path
        path = path.resolve()
        try:
            stat = path.stat()
            resources[key] = [str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]
        except FileNotFoundError:
            resources[key] = [str(path), "absent"]
    return {"tool": tool, "arguments_hash": digest(args), "resources": resources}


def policy_snapshot() -> dict:
    from config import config
    from agent import privacy
    from agent.lean.toolbox import NATIVE_POLICY_FLAGS
    from agent.tool_registry import ToolRegistry
    flags = {flag for values in NATIVE_POLICY_FLAGS.values() for flag in values}
    for entry in ToolRegistry.get_all().values():
        flags.update(getattr(entry, "policy_flags", ()) or ())
    return {"privacy": privacy.mode(), "flags": {flag: bool(getattr(config, flag.lower(), False)) for flag in sorted(flags)}}


def policy_changed(saved: dict) -> bool:
    """Has a safety setting changed since ``saved``? Tools register when the first agent starts, so right after a
    restart the snapshot lists fewer switches. One that is only not listed yet is read from the settings; a switch
    with another value, or one that did not exist when the approval was saved, still counts as a change."""
    from config import config
    now, before = policy_snapshot(), saved.get("flags") or {}
    flags = dict(now.get("flags") or {})
    for flag in before:
        flags.setdefault(flag, bool(getattr(config, flag.lower(), False)))
    return now.get("privacy") != saved.get("privacy") or flags != before


def _resource(tool: str, work: dict) -> str:
    """What a writing action reserves. There is one desktop (mouse, keyboard, focus); writes are
    scoped to the work's project, or to its own chat when it has none. Review R2: every project-less
    chat used to share one "project:unscoped" reservation, so one chat's uncertain write blocked all."""
    if any(k in tool for k in ("computer", "mouse", "keyboard", "browser")):
        return "desktop"
    if work.get("project_id"):
        return "project:" + work["project_id"]
    return "session:" + (work.get("session_id") or "unscoped")


# Bookkeeping that never touches the project: a hold refuses none of it, so a held run can still keep its list,
# record what success means and ask the owner (19 December 2026: a stale unknown action refused even task_list).
HOLD_FREE_TOOLS = frozenset({"task_list", "set_objective", "ask_user",
                             # Artifacts live in EchoSpeak's data folder (agent/lean/artifacts.py), never the project:
                             # a held run's patch or report should still reach the owner's side panel.
                             "create_artifact", "update_artifact",
                             "board"})  # posts live in this file (agent/lean/board.py)
# Every hold refusal contains this, so the run (agent/lean/loop.py) can tell a hold from the agent's own failure.
HOLD_MARK = " is held: "


def hold_message(resource: str, held: dict, why: str, *, same_chat: bool) -> str:
    """The refusal for a held resource: what holds it, from which chat, and the steps that actually clear it.
    The old text pointed at "Activity › Agent work" only, which the terminal client doesn't have and which hides
    another chat's work unless "All conversations" is ticked."""
    from agent.lean.policy import redact_secrets
    launched = held.get("launched") or [{}]
    command = " ".join(str(launched[0].get("command") or "").split())
    what = f"{held['tool']} {json.dumps(redact_secrets(command)[:120])}" if command else held["tool"]
    where = "this chat" if same_chat else "another chat"
    if held["status"] == "unknown":
        steps = ("To clear it, check what happened and say so: in the desktop app open the right side panel › Activity › "
                 "Agent work" + ("" if same_chat else " (tick \"All conversations\")") + ", write what you found "
                 "in the item's box and click Save and continue. In the terminal, type /settle.")
    else:
        steps = "Wait for it to finish, or stop it from Activity › Agent work in the desktop app."
    return f"Resource {resource}{HOLD_MARK}{why} (work {held['work_id']}, {what}, from {where}). {steps}"


def hold_note(resource: str, label: str) -> str:
    """One sentence for the owner when an action's outcome is unknown and later changes start to wait for them."""
    waits = {"desktop": "further mouse and keyboard control waits", "project": "further changes in this project wait"}.get(
        resource.partition(":")[0], "further changes in this chat wait")
    return (f"Echo can't tell whether this worked ({label}), so {waits} until you check it and say what happened, in the "
            "desktop app under Activity › Agent work or with /settle in the terminal.")


def _tracked_pid(effects):
    """The host pid of a background process this backend started (None for a sandbox process)."""
    try:
        from agent.lean.terminal import _PROCESSES
    except Exception:
        return None
    for effect in effects:
        proc = _PROCESSES.get(str(effect.get("running") or ""))
        popen = getattr(proc, "popen", None)
        if popen is not None and getattr(proc, "mode", "") == "host":
            return popen.pid
    return None


def _observed_this_run(action: dict) -> bool:
    """Whether this backend run started the process itself and so can see how it ends."""
    try:
        from agent.lean.terminal import _PROCESSES
    except Exception:
        return False
    return any(str(e.get("running") or "") in _PROCESSES for e in action.get("effects", []))


def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def _proc_start_time(pid: int):
    """Process start time (clock ticks since boot, /proc/<pid>/stat field 22); None when it is gone
    or is a zombie that has already exited."""
    try:
        text = Path(f"/proc/{int(pid)}/stat").read_text()
    except (OSError, ValueError):
        return None
    # The command name is in parentheses and may hold spaces: split after the last ")".
    fields = text.rsplit(")", 1)[-1].split()
    if len(fields) < 20 or fields[0] == "Z":
        return None
    try:
        return int(fields[19])
    except ValueError:
        return None


RECHECK_NOTES_SHOWN = 5


def _pid_namespace():
    """The pid namespace this backend sees /proc through (inode of /proc/self/ns/pid), or None."""
    try:
        return os.stat("/proc/self/ns/pid").st_ino
    except OSError:
        return None


def process_identity(pid) -> Optional[dict]:
    """Who a process is: pid plus start time plus boot id, so a reused pid is not mistaken for it."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    start = _proc_start_time(pid)
    boot = _boot_id()
    ns = _pid_namespace()
    if start is None or not boot or ns is None:
        return None
    return {"pid": pid, "start": start, "boot": boot, "ns": ns}


def _proc_readable() -> bool:
    return _proc_start_time(os.getpid()) is not None and bool(_boot_id()) and _pid_namespace() is not None


def _identity_state(identity: dict) -> str:
    """same | gone | unsure. Gone only on a confirmed absence in the same boot and pid namespace; if /proc cannot
    be read, or this is another boot or namespace, nothing can be said about the process."""
    if not _proc_readable() or identity.get("ns") is None or identity.get("ns") != _pid_namespace():
        return "unsure"
    if _boot_id() != identity.get("boot"):
        return "gone"  # a reboot ends every process
    pid = identity.get("pid")
    start = _proc_start_time(pid) if pid else None
    return "same" if start is not None and start == identity.get("start") else "gone"


# Sandboxed commands a tool call started, noted at launch so a call that ends unknown (timeout, tool error) can
# later be checked by the harness itself: the owner's rule is that inside the sandbox Echo sorts it out itself.
_LAUNCHES = contextvars.ContextVar("echo_action_launches", default=None)


@contextmanager
def launch_scope(collected: list):
    token = _LAUNCHES.set(collected)
    try:
        yield collected
    finally:
        _LAUNCHES.reset(token)


def note_launch(pid, *, where: str, command: str = "", log="", err="", network=None) -> None:
    """Called by the terminal right after it starts a process: who it is (pid, start time, boot id, pid namespace),
    where it runs and whether it had network access (None: not known). Only the current tool call's list is touched;
    outside a call nothing happens. More launches than fit are marked, never dropped silently."""
    collected = _LAUNCHES.get()
    if collected is None:
        return
    if len(collected) >= 8:
        if not any(item.get("overflow") for item in collected):
            collected.append({"overflow": True})
        return
    collected.append({"pid": int(pid), "where": where, "command": str(command)[:200], "log": str(log), "err": str(err),
                      "network": network, "identity": process_identity(pid)})


def _group_alive(pgid: int) -> bool:
    """Whether any live process is still in this process group (a sandboxed command's children outlive its leader)."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return True
    for name in names:
        if not name.isdigit():
            continue
        try:
            fields = Path(f"/proc/{name}/stat").read_text().rsplit(")", 1)[-1].split()
        except OSError:
            continue
        if len(fields) > 2 and fields[0] != "Z" and fields[2] == str(pgid):
            return True
    return False


_SELF_CLEAR_TOOLS = {"terminal", "terminal_run", "process_start"}


def _tail_text(path: str, limit: int = 600) -> str:
    """The end of a command's own log file, only when it lies in the terminal's process folder."""
    if not path:
        return ""
    try:
        from agent.lean.terminal import _PROC_DIR
        target = Path(path).resolve()
        if not target.is_relative_to(Path(_PROC_DIR).resolve()) or not target.is_file():
            return ""
        with open(target, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - limit))
            return handle.read().decode("utf-8", "replace").strip()
    except Exception:
        return ""


def self_check_unknown(action: dict) -> str:
    """What the harness found when it checked a sandboxed command whose outcome was left unknown; '' when it
    cannot confirm (then the action stays held for the owner, as before). Never the model's say-so: the process
    identity recorded at launch must be gone (same boot and pid namespace, nothing left in its group), the command
    must have run in the sandbox, and nothing outside the sandbox may be involved."""
    if action.get("status") != "unknown" or action.get("read_only") or action.get("tool") not in _SELF_CLEAR_TOOLS:
        return ""
    launched = action.get("launched") or []
    if not launched or any(item.get("overflow") or item.get("where") != "bwrap" or not item.get("identity")
                           or item.get("network") is not False for item in launched):
        return ""   # unknown or online (it could have sent data out): stays held for the owner
    for item in launched:
        if _identity_state(item["identity"]) != "gone" or _group_alive(int(item["pid"])):
            return ""
    from agent.lean.policy import redact_secrets
    last = ""
    for item in launched:
        last = _tail_text(item.get("err")) or _tail_text(item.get("log")) or last
    command = launched[0].get("command") or action["tool"]
    from agent.lean.terminal import redirect_targets
    files = ", ".join(redirect_targets(command)[:6]) if command != action["tool"] else ""
    found = (f"Echo checked the sandbox command {json.dumps(command)}: its process has exited and nothing it started is "
             "still running. " + ("Its last output: " + redact_secrets(last)[-400:] if last else "It left no output to read.")
             + " Files it was writing may be half-written" + (f" ({files})" if files else "") + ": check them.")
    return " ".join(found.split())[:900]


def _legacy_pid(action: dict):
    for effect in action.get("effects", []):
        if effect.get("kind") == "process" and effect.get("pid"):
            return effect["pid"]
    return action.get("pid")


def _process_running(action: dict) -> bool:
    """Whether a background action's process is still running. A stored identity (pid, start time, boot id)
    decides it exactly; without one, ask this backend's own process table. Unknown: assume so."""
    identity = action.get("process_identity")
    if identity:
        return _identity_state(identity) != "gone"
    ids = [e.get("running") for e in action.get("effects", []) if e.get("kind") == "process" and e.get("running")]
    if not ids:
        return False
    try:
        from agent.lean.terminal import _PROCESSES, _process_alive
    except Exception:
        return True
    for process_id in ids:
        proc = _PROCESSES.get(str(process_id))
        if proc is None or _process_alive(proc):
            return True
    return False


@dataclass(frozen=True)
class WorkContext:
    coordinator: Any
    work_id: str
    attempt_id: str
    principal: str
    agent_id: str
    tools: Optional[tuple[str, ...]] = None


def current() -> Optional[WorkContext]:
    return _CURRENT.get()


@contextmanager
def work_scope(context: Optional[WorkContext]):
    token = _CURRENT.set(context)
    try:
        yield context
    finally:
        _CURRENT.reset(token)


class Coordinator:
    def __init__(self, store):
        self.store = store
        self.path = store.root / "coordination.json"
        self.reconcile()

    def _read(self) -> dict:
        raw = self.store._require_mapping(self.path, self.store._read_json(self.path))
        if not raw:
            return {"version": VERSION, **{key: {} for key in BUCKETS}}
        if raw.get("version", 0) == 0:
            # Additive migration: preserve the original before the first write.
            backup = self.path.with_suffix(".v0.backup.json")
            if not backup.exists():
                self.store._write_json(backup, raw)
            raw = {"version": VERSION, **{key: raw.get(key, {}) for key in BUCKETS}}
            for row in raw["works"].values():
                row.setdefault("agent_id", row.pop("owner", "echo"))
                if row.get("status") == "canceled":
                    row["status"] = "cancelled"
        # Added 23 December 2026 (agent/lean/board.py). A file from before has no posts; that is not damage.
        raw.setdefault("posts", {})
        if raw.get("version") != VERSION or any(not isinstance(raw.get(key), dict) for key in BUCKETS):
            self.store._fail_corrupt_state(self.path, ValueError("Unsupported coordination schema"), kind="schema")
        for row in raw["works"].values():
            if not isinstance(row, dict) or row.get("status") not in STATES:
                self.store._fail_corrupt_state(self.path, ValueError("Invalid work state"), kind="schema")
        return raw

    def _tx(self, change: Callable[[dict], Any]):
        with self.store._lock, self.store._path_write_lock(self.path):
            data = self._read()
            result = change(data)
            self.store._write_json(self.path, data)
            return copy.deepcopy(result)

    def delete_session_approvals(self, session_id: str) -> None:
        """Remove chat-owned prompts for a decision while keeping the independent work ledger."""
        def change(data):
            for key, approval in list(data["approvals"].items()):
                if approval.get("session_id") != session_id:
                    continue
                del data["approvals"][key]
                work = data["works"].get(approval.get("work_id"))
                if work and (work.get("wake") or {}).get("id") == key and work.get("status") in {
                    "waiting_approval", "waiting_input",
                }:
                    work.update(status="interrupted", wake={}, revision=work["revision"] + 1, updated_at=time.time())

        self._tx(change)

    def view(self, bucket: str, *, principal: str = "owner") -> list[dict]:
        if bucket not in BUCKETS:
            raise ValueError("Unknown coordination record type")
        with self.store._lock:
            return copy.deepcopy([r for r in self._read()[bucket].values() if r.get("principal") == principal])

    def get(self, work_id: str, *, principal: str = "owner") -> dict:
        with self.store._lock:
            row = self._read()["works"].get(work_id)
            if row is None or row.get("principal") != principal:
                raise KeyError("Work not available to this principal")
            return copy.deepcopy(row)

    @staticmethod
    def _work(data, work_id, principal):
        row = data["works"].get(work_id)
        if row is None or row.get("principal") != principal:
            raise PermissionError("Work is outside the caller's authority")
        return row

    @staticmethod
    def work_id_for(key: str, principal: str = "owner") -> str:
        """The work that ``key`` names: creating it again gives back the same record."""
        return "work_" + digest([principal, key])[:24]

    def create(self, *, objective: str, agent_id: str, principal: str = "owner", session_id: str = "", project_id: str = "",
               key: str = "", parent_id: str = "", tools: Optional[list[str]] = None, acceptance: str = "", dependencies=(),
               budget: Optional[dict] = None, open_budget: bool = False, taint=(), provenance: Optional[dict] = None) -> dict:
        if not objective.strip() or not agent_id or not principal:
            raise ValueError("Work requires an objective, agent and principal")
        work_id = self.work_id_for(key, principal) if key else "work_" + uuid.uuid4().hex[:24]
        def change(data):
            if work_id in data["works"]:
                return self._work(data, work_id, principal)
            if parent_id:
                parent = self._work(data, parent_id, principal)
                ancestor = parent
                while ancestor:
                    if ancestor["agent_id"] == agent_id:
                        raise PermissionError("Circular delegation is not permitted")
                    ancestor = data["works"].get(ancestor.get("parent_id"))
                count = sum(1 for r in data["works"].values() if r.get("parent_id") == parent_id)
                if count >= parent["budget"]["children"]:
                    raise PermissionError("Delegation budget exhausted")
                inherited = parent.get("tools")
                if inherited is None:
                    raise PermissionError("Parent capabilities have not been bound")
                tools_bound = sorted(set(tools or inherited) & set(inherited))
                tainted = sorted(set(taint) | set(parent.get("taint", [])))
            else:
                tools_bound, tainted = tools, list(taint)
            for dependency in dependencies:
                self._work(data, dependency, principal)
                if dependency == work_id:
                    raise ValueError("Circular work dependency")
            limits = dict(WORK_BUDGET_DEFAULTS)
            limits.update({k: max(0, min(int(v), WORK_BUDGET_CAPS[k])) for k, v in (budget or {}).items() if k in limits})
            unlimited = [k for k in ("tokens", "seconds") if k not in (budget or {})] if open_budget and not parent_id else []
            row = {"id": work_id, "principal": principal, "agent_id": agent_id, "objective": objective[:16000],
                   "acceptance": (acceptance or objective)[:4000], "plan": [], "wake": {}, "session_id": session_id, "sessions": [session_id] if session_id else [],
                   "project_id": project_id, "parent_id": parent_id, "dependencies": list(dependencies), "status": "ready",
                   "revision": 1, "tools": sorted(set(tools_bound)) if tools_bound is not None else None, "taint": tainted,
                   "budget": limits, "open_budget": unlimited, "tokens": 0, "evidence": [], "result": "", "verification": "unverified",
                   "created_at": time.time(), "updated_at": time.time(), "provenance": provenance or {}, "next_wake": None}
            data["works"][work_id] = row
            return row
        return self._tx(change)

    def progress(self, context, plan):
        def update(data):
            row = self._work(data, context.work_id, context.principal)
            row.update(plan=list(plan)[:30], updated_at=time.time(), revision=row["revision"] + 1)
            return row
        return self._tx(update)

    def claim(self, work_id: str, *, principal="owner", session_id="", agent_id="") -> WorkContext:
        def change(data):
            self.store._require_live_session(session_id)
            row = self._work(data, work_id, principal)
            if row["status"] != "ready":
                raise PermissionError(f"Work is {row['status']}; explicit reconciliation or resume is required")
            if agent_id and row["agent_id"] != agent_id:
                raise PermissionError("This agent does not own the work")
            if any(self._work(data, dep, principal)["status"] != "completed" for dep in row["dependencies"]):
                raise PermissionError("Dependencies have not completed")
            attempt_id = "attempt_" + uuid.uuid4().hex[:24]
            data["attempts"][attempt_id] = {"id": attempt_id, "work_id": work_id, "principal": principal,
                "agent_id": row["agent_id"], "session_id": session_id, "status": "running", "started_at": time.time(), "execution_id": ""}
            row.update(status="running", attempt_id=attempt_id, updated_at=time.time(), revision=row["revision"] + 1)
            if session_id and session_id not in row["sessions"]:
                row["sessions"].append(session_id)
            return attempt_id, row["agent_id"]
        attempt_id, actor = self._tx(change)
        return WorkContext(self, work_id, attempt_id, principal, actor)

    def bind(self, context: WorkContext, tools: list[str], *, execution_id="", model: Optional[dict] = None, project_root="") -> set[str]:
        def change(data):
            row = self._work(data, context.work_id, context.principal)
            original_root = row["provenance"].get("project_root")
            if original_root and project_root and original_root != project_root:
                raise PermissionError("The original work resource scope changed")
            if project_root:
                row["provenance"]["project_root"] = project_root
            responsibility = data["responsibilities"].get(row.get("provenance", {}).get("responsibility_id", ""))
            if responsibility:
                if responsibility.get("tools") is None:
                    responsibility["tools"] = sorted(set(tools))
                tools_bound = set(tools) & set(responsibility["tools"])
            else:
                tools_bound = set(tools)
            if row["tools"] is None:
                row["tools"] = sorted(tools_bound)
            allowed = set(row["tools"]) & tools_bound
            attempt = data["attempts"][context.attempt_id]
            attempt.update(execution_id=execution_id or attempt.get("execution_id", ""), model=model or attempt.get("model", {}))
            return sorted(allowed)
        return set(self._tx(change))

    def account(self, context: WorkContext, tokens: int) -> None:
        def change(data):
            row = self._work(data, context.work_id, context.principal)
            while row:
                row["tokens"] += max(0, tokens)
                row = data["works"].get(row.get("parent_id"))
        self._tx(change)

    def pause_clock(self, context: WorkContext, at_most: float) -> None:
        """An approval or question card is waiting for the owner. `at_most` is how long the card can wait (its
        timeout): an answer never credits more."""
        def change(data):
            attempt = data["attempts"].get(context.attempt_id)
            if attempt and not attempt.get("paused_since"):
                attempt["paused_since"] = time.time()
                attempt["pause_at_most"] = float(at_most)
        self._tx(change)

    def resume_clock(self, context: WorkContext, answered: bool) -> None:
        """The card is gone. If the owner answered it (approved, denied or replied), the wait up to now is his time,
        not the job's; a timeout or a cancel is charged as work."""
        def change(data):
            attempt = data["attempts"].get(context.attempt_id)
            if attempt and attempt.get("paused_since"):
                if answered:
                    attempt["paused_s"] = float(attempt.get("paused_s") or 0.0) + _credit(attempt, time.time())
                attempt["paused_since"] = None
                attempt["pause_at_most"] = None
        self._tx(change)

    def check(self, context: WorkContext, tool: str = "") -> dict:
        row = self.get(context.work_id, principal=context.principal)
        responsibility_id = row.get("provenance", {}).get("responsibility_id")
        if responsibility_id:
            responsibility = next((r for r in self.view("responsibilities", principal=context.principal) if r["id"] == responsibility_id), None)
            if not responsibility or responsibility["status"] != "active":
                raise PermissionError("Responsibility is paused or removed")
        attempt = next(r for r in self.view("attempts", principal=context.principal) if r["id"] == context.attempt_id)
        if row["status"] not in {"running", "waiting_approval"} or attempt["status"] != "running":
            raise PermissionError(f"Work is {row['status']}")
        for resource, used in (("tokens", row["tokens"]), ("seconds", work_seconds(attempt))):
            if resource not in _open(row) and used >= row["budget"][resource]:
                raise WorkBudgetExhausted(resource, row["budget"][resource])
        if tool and (tool not in (row["tools"] or []) or (context.tools is not None and tool not in context.tools)):
            raise PermissionError("Tool is outside the original work grant")
        parent = row.get("parent_id")
        if parent:
            parent_row = self.get(parent, principal=context.principal)
            if parent_row["status"] in TERMINAL | {"paused", "unknown", "blocked"}:
                raise PermissionError("Parent work is no longer active")
            if "tokens" not in _open(parent_row) and parent_row["tokens"] >= parent_row["budget"]["tokens"]:
                raise PermissionError("Parent work budget exhausted")
        return row

    def finish(self, context: WorkContext, *, status: str, result="", evidence=(), verification="unverified") -> dict:
        if status not in STATES:
            raise ValueError("Invalid work status")
        def change(data):
            row = self._work(data, context.work_id, context.principal)
            # Cancellation/pause, pending approval and uncertain writes win over a text reply. The owner's own
            # cancel wins over a pending approval or question (#250): nobody is left to answer it, and the
            # card kept being announced on later days. Uncertain effects still need reconciliation.
            if status == "cancelled" and row["status"] not in TERMINAL:
                effective = self._cancel_open(data, row["id"])
            elif row["status"] in {"paused", "cancelled", "waiting_approval", "waiting_input", "blocked", "unknown"}:
                effective = row["status"]
            elif any(a["work_id"] == row["id"] and a["status"] == "unknown" for a in data["actions"].values()):
                effective = "unknown"
            elif status == "completed" and any(c.get("parent_id") == row["id"] and c["status"] not in TERMINAL for c in data["works"].values()):
                effective = "waiting_dependency"
            else:
                # A process the work left running (a dev server) doesn't keep the work open: it can
                # run for days. Its action stays "background" and keeps its reservation against other
                # work until its exit is observed (review R3).
                effective = status
            row.update(status=effective, result=str(result)[:16000], verification=verification,
                       evidence=list(evidence)[:200], updated_at=time.time(), revision=row["revision"] + 1)
            data["attempts"][context.attempt_id].update(status=effective, ended_at=time.time())
            return row
        return self._tx(change)

    def transition(self, work_id, status, *, principal="owner", revision: int, reconciliation=""):
        if status not in {"ready", "paused", "cancelled", "failed"}:
            raise ValueError("Unsupported user transition")
        def change(data):
            row = self._work(data, work_id, principal)
            if row["revision"] != revision:
                raise ValueError("Work changed; refresh before deciding")
            if status == "ready":
                if row["status"] in TERMINAL | {"running", "waiting_approval", "waiting_input"}:
                    raise PermissionError("Work cannot resume in its current state")
                uncertain = [a for a in data["actions"].values() if a["work_id"] == work_id and a["status"] == "unknown"]
                if uncertain and not reconciliation.strip():
                    raise PermissionError("Uncertain effects require an explicit reconciliation record")
                for action in uncertain:
                    action.update(status="reconciled", reconciliation=reconciliation[:4000])
            effective = self._cancel_open(data, work_id, status) if status in {"paused", "cancelled"} else status
            row.update(status=effective, revision=revision + 1, updated_at=time.time())
            return row
        return self._tx(change)

    @staticmethod
    def _cancel_open(data, work_id, status="cancelled") -> str:
        """Close approvals throughout the subtree and keep uncertain effects reconcilable."""
        uncertain = {a["work_id"] for a in data["actions"].values() if a["status"] == "unknown"}
        descendants = {work_id}
        for _ in range(8):
            descendants |= {r["id"] for r in data["works"].values() if r.get("parent_id") in descendants}
        for child_id in descendants - {work_id}:
            child = data["works"][child_id]
            if child["status"] not in TERMINAL:
                child.update(status="unknown" if child_id in uncertain else status, revision=child["revision"] + 1)
        for approval in data["approvals"].values():
            if approval["work_id"] in descendants and approval["status"] in {"pending", "approved", "answered"}:
                approval["status"] = "cancelled"

        return "unknown" if work_id in uncertain else status

    def transfer(self, work_id, agent_id, *, principal="owner", revision: int):
        from agent.lean.personas import get_persona_store
        if get_persona_store().get(agent_id) is None:
            raise ValueError("Unknown specialist")
        def change(data):
            row = self._work(data, work_id, principal)
            if row["revision"] != revision or row["status"] in TERMINAL | {"running", "waiting_approval", "unknown"}:
                raise PermissionError("Transfer requires inactive, reconciled work at the current revision")
            row.update(agent_id=agent_id, revision=revision + 1, updated_at=time.time())
            return row
        return self._tx(change)

    def action_intent(self, context, call_id, tool, args, *, read_only: bool):
        self.check(context, tool)
        if not read_only and self.previous_effect(context, tool, args):
            raise PermissionError("This exact effect completed in an earlier attempt; inspect it instead of repeating it")
        action_id = "action_" + digest([context.attempt_id, call_id])[:24]
        base_path = self.get(context.work_id, principal=context.principal)["provenance"].get("project_root", "")
        snapshot = operation_snapshot(tool, args, base_path)
        def change(data):
            existing = data["actions"].get(action_id)
            if existing:
                raise PermissionError("Action already recorded; reconcile rather than execute twice")
            work = self._work(data, context.work_id, context.principal)
            # Cooperative resource exclusion, not an OS sandbox. Unknown writes
            # retain their reservation until the owner records reconciliation.
            # A checklist tick, an objective or a question to the owner touches nothing in the project, so a
            # hold never refuses it (a stale unknown action used to refuse even task_list, 19 December 2026).
            bookkeeping = tool in {"delegate_to_agent", "spawn_workers", "complete_task", "assign_tasks", "work_status",
                                   "agent_notes", "propose_agent_change", *HOLD_FREE_TOOLS}
            own_process = tool == "process_stop" and any(any(e.get("running") == args.get("process_id") for e in a.get("effects", [])) for a in data["actions"].values())
            resource = "" if read_only or bookkeeping or own_process else _resource(tool, work)
            if resource:
                blockers = []
                for other in data["actions"].values():
                    if other.get("resource") != resource or other["status"] not in {"intent", "unknown", "background"}:
                        continue
                    if other["status"] == "unknown" and (found := self_check_unknown(other)):
                        self._reconcile_self(data, other, found)
                        continue
                    if other["status"] == "background":
                        if not _process_running(other):
                            # Its process has exited: the reservation ends (it was only a running process).
                            if other.get("process_identity") and not _observed_this_run(other):
                                # Alive at a restart and gone since: nobody saw how it ended.
                                self._end_unseen(data, other)
                            else:
                                other.update(status="completed", ended_at=time.time(), process_receipt=True)
                            continue
                        if other["work_id"] == context.work_id:
                            continue  # review R3: a task's own dev server doesn't block its next edit
                        # The chat that started the process (its attempt's), not the one that created the work.
                        mine = data["attempts"].get(context.attempt_id, {}).get("session_id")
                        if mine and data["attempts"].get(other.get("attempt_id"), {}).get("session_id") == mine:
                            continue  # same chat, an earlier message: Echo's own dev server doesn't block its chat
                    blockers.append(other)
                if blockers:
                    held = blockers[0]
                    why = {"intent": "another action is writing to it right now",
                           "unknown": "an earlier action's outcome is unknown and needs checking",
                           "background": "a process another chat started is still running"}[held["status"]]
                    mine = data["attempts"].get(context.attempt_id, {}).get("session_id")
                    theirs = data["attempts"].get(held.get("attempt_id"), {}).get("session_id")
                    raise PermissionError(hold_message(resource, held, why, same_chat=bool(mine) and mine == theirs))
            data["actions"][action_id] = {"id": action_id, "work_id": context.work_id, "attempt_id": context.attempt_id,
                "principal": context.principal, "agent_id": context.agent_id, "tool": tool, "snapshot": snapshot,
                "read_only": read_only or bookkeeping, "resource": resource, "status": "intent", "created_at": time.time()}
            return action_id
        return self._tx(change)

    def previous_effect(self, context, tool, args):
        if tool in {"delegate_to_agent", "spawn_workers", "complete_task", "assign_tasks", "agent_notes", "work_status", "propose_agent_change", "board"}:
            return None
        return next((r for r in self.view("actions", principal=context.principal)
                     if r["work_id"] == context.work_id and r["attempt_id"] != context.attempt_id
                     and not r["read_only"] and r["status"] == "completed" and r["tool"] == tool
                     and r["snapshot"]["arguments_hash"] == digest(args)), None)

    @staticmethod
    def _reconcile_self(data, action, found: str) -> None:
        """The harness checked a sandboxed command and records what it found; the lock is free (visible in Activity)."""
        action.update(status="reconciled", reconciliation=found, reconciled_by="harness", checked_at=time.time())
        work = data["works"].get(action["work_id"])
        if work and work.get("status") == "unknown" and not any(
                a["work_id"] == work["id"] and a["status"] == "unknown" for a in data["actions"].values()):
            work.update(status="interrupted", revision=work["revision"] + 1, updated_at=time.time())

    def action_result(self, action_id, *, ok: bool, outcome: str, effects=(), uncertain=True, launched=(), label="") -> str:
        """Record how an action ended. Returns the note for the owner when later changes now wait for them, else ""."""
        def change(data):
            row = data["actions"][action_id]
            background = ok and any(e.get("kind") == "process" and e.get("running") for e in effects)
            row.update(status="background" if background else "completed" if ok else "unknown" if uncertain and not row["read_only"] else "failed",
                       outcome=outcome, effects=list(effects)[:30], ended_at=time.time())
            if row["status"] == "unknown" and launched:
                row["launched"] = list(launched)[:9]
            if row["status"] == "unknown":
                from agent.lean.policy import redact_secrets
                row["label"] = " ".join(redact_secrets(label or row["tool"]).split())[:200]
            if background:
                pid = next((e.get("pid") for e in effects if e.get("running") and e.get("pid")), None) or _tracked_pid(effects)
                identity = process_identity(pid) if pid else None
                if identity:
                    row["process_identity"] = identity
            work = data["works"][row["work_id"]]
            if ok and not background:  # a background re-run has only started; it clears when it exits OK
                self._clear_rechecks(data, row, work)
            if row["status"] == "unknown" and work["status"] in {"paused", "cancelled"}:
                # The tool lost its receipt after the stop was recorded.
                work.update(status="unknown", updated_at=time.time(), revision=work["revision"] + 1)
            waits = row["status"] == "unknown" and row.get("resource") and not self_check_unknown(row)
            return hold_note(row["resource"], row["label"]) if waits else ""
        return self._tx(change)

    def unclear(self, *, principal="owner") -> dict[str, str]:
        """What each work with an unknown outcome was doing, in the words the chat showed: {work id: label}."""
        return {a["work_id"]: a.get("label") or a["tool"] for a in self.view("actions", principal=principal)
                if a["status"] == "unknown"}

    @staticmethod
    def _clear_rechecks(data, row, work):
        """The same command (same tool and arguments) completing successfully again on the same resource, after
        the process ended, is the re-check. Any other command does not clear it: the owner dismisses it, or the
        model records what it checked (acknowledge_recheck)."""
        for other in data["actions"].values():
            if other["status"] != "ended_unseen" or not other.get("recheck_pending") or other is row:
                continue
            if not row.get("resource") or row["resource"] != other.get("resource") or row["tool"] != other["tool"]:
                continue
            if row["snapshot"]["arguments_hash"] != other["snapshot"]["arguments_hash"]:
                continue
            if row["created_at"] >= other.get("ended_at", 0):
                other["recheck_pending"] = False

    @staticmethod
    def _recheck_line(action) -> str:
        command = next((e.get("command") for e in action.get("effects", []) if e.get("command")), action["tool"])
        # json.dumps: one line, quotes and control characters escaped, so the command stays data.
        quoted = json.dumps(str(command)[:200])
        return (f"- note {action['id']}: the background process for {quoted} ended while Echo was restarting and its result was not seen. "
                "Do not assume it succeeded: check it, for example read its logs or run the check again. "
                "Files it was writing (an install or a build, for example) may be incomplete, so check those too.")

    @staticmethod
    def _join_notes(lines) -> str:
        shown = list(lines)[:RECHECK_NOTES_SHOWN]
        if len(lines) > len(shown):
            shown.append(f"- and {len(lines) - len(shown)} more in Activity")
        return "\n".join(shown)

    def _pending_rechecks(self, data, principal, match):
        return [a for a in data["actions"].values()
                if a["status"] == "ended_unseen" and a.get("recheck_pending") and a.get("principal") == principal and match(a)]

    def recheck_notes(self, work_id, *, principal="owner", acknowledge=False) -> str:
        """Plain words for Echo about background work whose process ended while the backend was restarting
        (this work, or any work of its project). With acknowledge, the reading work is recorded."""
        def collect(data):
            work = data["works"].get(work_id)
            if work is None or work.get("principal") != principal:
                return ""
            def match(action):
                other = data["works"].get(action["work_id"], {})
                return action["work_id"] == work_id or bool(work.get("project_id") and work.get("project_id") == other.get("project_id"))
            lines = []
            for action in self._pending_rechecks(data, principal, match):
                if acknowledge and work_id not in action.setdefault("acked_by", []):
                    action["acked_by"].append(work_id)
                lines.append(self._recheck_line(action))
            return self._join_notes(lines)
        if not acknowledge:
            with self.store._lock:
                return collect(self._read())
        notes = []
        self._tx(lambda data: notes.append(collect(data)))
        return notes[0]

    def recheck_notes_for_project(self, project_id, *, session_id="", principal="owner") -> str:
        """The same note for any new chat or turn in the project (it has no work yet). Written only when this
        chat is newly recorded as having received it."""
        def match_for(data):
            def match(action):
                other = data["works"].get(action["work_id"], {})
                return bool(project_id and project_id == other.get("project_id")) or (
                    bool(session_id) and session_id in other.get("sessions", []))
            return match
        with self.store._lock:
            data = self._read()
            pending = self._pending_rechecks(data, principal, match_for(data))
            if not pending:
                return ""
            if not session_id or all(session_id in a.get("acked_sessions", []) for a in pending):
                return self._join_notes([self._recheck_line(a) for a in pending])
        notes = []
        def record(data):
            lines = []
            for action in self._pending_rechecks(data, principal, match_for(data)):
                if session_id and session_id not in action.setdefault("acked_sessions", []):
                    action["acked_sessions"].append(session_id)
                lines.append(self._recheck_line(action))
            notes.append(self._join_notes(lines))
        self._tx(record)
        return notes[0]

    def acknowledge_recheck(self, action_id, reason, *, work_id, principal="owner"):
        """The model says what it checked. Recorded and shown in Activity so the owner can see it."""
        reason = " ".join(str(reason or "").split())[:300]
        if len(reason) < 8:
            raise ValueError("Say what you checked, in a short sentence")
        def change(data):
            action = data["actions"].get(action_id)
            work = data["works"].get(work_id)
            if not action or action.get("principal") != principal or action["status"] != "ended_unseen" or not action.get("recheck_pending"):
                raise KeyError("No such pending note")
            other = data["works"].get(action["work_id"], {})
            if not work or not (work_id == action["work_id"] or (work.get("project_id") and work.get("project_id") == other.get("project_id"))
                                or set(work.get("sessions", [])) & set(action.get("acked_sessions", []))):
                raise PermissionError("That note belongs to another project")
            action.update(recheck_pending=False, checked_reason=reason, checked_by=work_id, checked_at=time.time())
        self._tx(change)

    def checked_results(self, *, principal="owner", limit=10) -> list[dict]:
        with self.store._lock:
            rows = [a for a in self._read()["actions"].values()
                    if (a["status"] == "ended_unseen" and a.get("checked_reason")
                        or a["status"] == "reconciled" and a.get("reconciled_by") == "harness")
                    and a.get("principal") == principal]
        rows.sort(key=lambda a: a.get("checked_at", 0), reverse=True)
        return [{"id": a["id"], "command": next((e.get("command") for e in a.get("effects", []) if e.get("command")),
                                                (a.get("launched") or [{}])[0].get("command") or a["tool"]),
                 "reason": a.get("checked_reason") or a.get("reconciliation", "")} for a in rows[:limit]]

    def unseen_results(self, *, principal="owner") -> list[dict]:
        with self.store._lock:
            return [{"id": a["id"], "work_id": a["work_id"], "command": next((e.get("command") for e in a.get("effects", []) if e.get("command")), a["tool"])}
                    for a in self._pending_rechecks(self._read(), principal, lambda a: True)]

    def dismiss_recheck(self, action_id, *, principal="owner"):
        """The owner says he checked it (Activity)."""
        def change(data):
            action = data["actions"].get(action_id)
            if not action or action.get("principal") != principal or action["status"] != "ended_unseen":
                raise KeyError("No such unseen result")
            action["recheck_pending"] = False
        self._tx(change)

    def process_observed(self, context, process_id, *, success, exited_ok=False):
        # Process IDs are unique per backend run, so a stop seen from any chat of the same owner
        # ends the reservation of the task that started it.
        def update(data):
            for action in data["actions"].values():
                if action["principal"] == context.principal and action["status"] == "background" and any(e.get("running") == process_id for e in action.get("effects", [])):
                    action.update(status="completed" if success else "failed", ended_at=time.time(), process_receipt=True)
                    if exited_ok:  # only a seen exit code 0; a stop is not a good exit
                        self._clear_rechecks(data, action, data["works"].get(action["work_id"], {}))
        self._tx(update)

    def approval(self, context, *, approval_id, tool, args, summary, reason):
        from agent.lean.policy import redact_payload
        if redact_payload(args) != args:
            raise PermissionError("Use a configured credential reference; secret-bearing arguments cannot be saved for approval")
        base_path = self.get(context.work_id, principal=context.principal)["provenance"].get("project_root", "")
        snapshot = operation_snapshot(tool, args, base_path)
        policy = policy_snapshot()
        def change(data):
            row = self._work(data, context.work_id, context.principal)
            row.update(status="waiting_approval", wake={"kind": "approval", "id": approval_id}, revision=row["revision"] + 1)
            record = {"id": approval_id, "principal": context.principal, "work_id": row["id"], "attempt_id": context.attempt_id,
                "agent_id": context.agent_id, "tool": tool, "args": args, "summary": summary, "reason": reason,
                "owner_agent_id": row["agent_id"],
                "snapshot": snapshot, "base_path": base_path, "policy": policy, "status": "pending", "expires_at": time.time() + 86400,
                "session_id": data["attempts"][context.attempt_id]["session_id"], "created_at": time.time()}
            data["approvals"][approval_id] = record
            return record
        return self._tx(change)

    def decide(self, approval_id, decision, *, principal="owner", rechecked=False):
        """``rechecked``: the file's content was compared, or the turn waiting on this card compares it before it writes
        and reports a change itself. The save time then doesn't count (the owner can still press Allow)."""
        if decision not in {"allow", "deny"}:
            raise ValueError("Recovered approvals permit exact-action allow or deny only")
        def change(data):
            record = data["approvals"].get(approval_id)
            if not record or record["principal"] != principal or record["status"] != "pending":
                raise KeyError("Approval is unavailable")
            if decision == "allow" and (time.time() > record["expires_at"] or (not rechecked and record["snapshot"] != operation_snapshot(record["tool"], record["args"], record.get("base_path", ""))) or policy_changed(record["policy"])):
                raise PermissionError("Approval is stale; inspect and request a fresh action")
            record["status"] = "approved" if decision == "allow" else "denied"
            row = data["works"][record["work_id"]]
            if row["status"] != "waiting_approval" or row["agent_id"] != record.get("owner_agent_id", record["agent_id"]) or record["tool"] not in (row["tools"] or []):
                raise PermissionError("Approval owner or original capability grant changed")
            active = data["attempts"].get(record["attempt_id"], {}).get("status") == "running"
            # A denial during a live run goes back to the model as a tool result ("continue without
            # it"), so the work stays running and the agent can follow the owner's alternative.
            # Only a denial nobody is running for (a recovered approval) blocks the work.
            if decision == "allow":
                status = "running" if active else "ready"
            else:
                status = "running" if active else "blocked"
            row.update(status=status, revision=row["revision"] + 1)
            return record
        return self._tx(change)

    def consume_approval(self, context, tool, args) -> bool:
        base_path = self.get(context.work_id, principal=context.principal)["provenance"].get("project_root", "")
        snapshot = operation_snapshot(tool, args, base_path)
        def change(data):
            for record in data["approvals"].values():
                if record["work_id"] == context.work_id and record["status"] == "approved" and record["tool"] == tool and record["snapshot"] == snapshot:
                    if time.time() > record["expires_at"] or policy_changed(record["policy"]):
                        raise PermissionError("Approved action became stale")
                    record["status"] = "consumed"
                    return True
            return False
        return self._tx(change)

    def allowed_action(self, work_id, *, principal="owner") -> dict:
        """The action the owner allowed after its turn had ended (a restart). The turn that carries the work on does it."""
        with self.store._lock:
            data = self._read()
        self._work(data, work_id, principal)
        found = [r for r in data["approvals"].values() if r["work_id"] == work_id and r["status"] == "approved"
                 and time.time() <= r["expires_at"]]
        return copy.deepcopy(max(found, key=lambda r: r["created_at"])) if found else {}

    def retire_approval(self, approval_id) -> None:
        """An Allow whose call is over, used or not: it must not cover the same call again."""
        def change(data):
            record = data["approvals"].get(approval_id)
            if record and record["status"] == "approved":
                record["status"] = "consumed"
        self._tx(change)

    def question(self, context, identity, args):
        record = self.approval(context, approval_id=identity, tool="ask_user", args=args,
                               summary=str(args.get("question", "")), reason="Waiting for user input")
        def update(data):
            data["approvals"][identity].update(kind="question", question=args.get("question", ""), options=args.get("options", []), allow_other=args.get("allow_other", True))
            data["works"][context.work_id].update(status="waiting_input", wake={"kind": "input", "id": identity})
        self._tx(update)
        return record

    def answer(self, identity, answer, *, principal="owner"):
        def update(data):
            record = data["approvals"].get(identity)
            if not record or record["principal"] != principal or record.get("kind") != "question" or record["status"] != "pending":
                raise KeyError("Question is no longer pending")
            if time.time() > record["expires_at"] or (not record.get("allow_other", True) and answer not in record.get("options", [])):
                raise ValueError("Question expired or answer is unavailable")
            work = data["works"][record["work_id"]]
            if work["status"] != "waiting_input":
                raise PermissionError("Work is no longer waiting for this answer")
            record.update(status="answered", answer=str(answer)[:2000])
            active = data["attempts"][record["attempt_id"]]["status"] == "running"
            work.update(status="running" if active else "ready", revision=work["revision"] + 1)
            return record
        return self._tx(update)

    def consume_answer(self, context, args):
        def update(data):
            for record in data["approvals"].values():
                if record["work_id"] == context.work_id and record.get("kind") == "question" and record["status"] == "answered" and record["snapshot"] == operation_snapshot("ask_user", args):
                    record["status"] = "consumed"
                    return record["answer"]
            return None
        return self._tx(update)

    def enqueue(self, *, key, channel, destination, text, agent_id="echo", work_id="", session_id="", principal="owner"):
        if channel not in {"desktop", "discord", "telegram", "chat"} or not destination:
            raise ValueError("Unsupported or missing delivery destination")
        delivery_id = "delivery_" + digest([principal, key, channel, destination])[:24]
        def change(data):
            if work_id:
                self._work(data, work_id, principal)
            return data["deliveries"].setdefault(delivery_id, {"id": delivery_id, "principal": principal, "key": key,
                "channel": channel, "destination": destination, "text": text[:16000], "agent_id": agent_id,
                "work_id": work_id, "session_id": session_id, "status": "queued", "created_at": time.time()})
        return self._tx(change)

    def delivery_state(self, delivery_id, status, *, receipt="", error=""):
        if status not in {"sending", "accepted", "confirmed", "failed", "unknown"}:
            raise ValueError("Invalid transport status")
        def change(data):
            row = data["deliveries"][delivery_id]
            if status == "sending" and row["status"] not in {"queued", "failed"}:
                raise PermissionError("Delivery already claimed or outcome uncertain")
            row.update(status=status, receipt=receipt[:1000], error=error[:1000], updated_at=time.time())
            return row
        return self._tx(change)

    def reconcile_delivery(self, identity, status, evidence, *, principal="owner"):
        if status not in {"confirmed", "failed"} or not str(evidence).strip():
            raise ValueError("Record the inspected destination outcome before deciding")
        def update(data):
            row = data["deliveries"].get(identity)
            if not row or row["principal"] != principal or row["status"] not in {"unknown", "sending"}:
                raise PermissionError("Delivery is not awaiting reconciliation")
            row.update(status=status, reconciliation=str(evidence)[:2000], updated_at=time.time())
            return row
        return self._tx(update)

    def proposal(self, kind, payload, *, principal="owner", proposed_by="echo"):
        if kind not in {"specialist", "responsibility", "transfer"}:
            raise ValueError("Unknown proposal type")
        record = {"id": "proposal_" + uuid.uuid4().hex[:24], "principal": principal, "kind": kind,
                  "payload": payload, "proposed_by": proposed_by, "status": "pending", "revision": 1, "created_at": time.time()}
        return self._tx(lambda data: data["proposals"].setdefault(record["id"], record))

    def note(self, agent_id, project_id, text="", *, principal="owner"):
        key = digest([principal, agent_id, project_id])
        if not text:
            with self.store._lock:
                return self._read()["notes"].get(key, {}).get("text", "")
        def change(data):
            if text:
                data["notes"][key] = {"principal": principal, "agent_id": agent_id, "project_id": project_id,
                                      "text": text[:6000], "updated_at": time.time()}
            return data["notes"].get(key, {}).get("text", "")
        return self._tx(change)

    def delete_board(self, board: str) -> int:
        """The posts of a deleted project ("project:<id>") or group chat ("chat:<id>")."""
        def change(data):
            gone = [key for key, row in data["posts"].items() if row.get("board") == board]
            for key in gone:
                del data["posts"][key]
            return len(gone)
        if not any(row.get("board") == board for row in self.view("posts")):
            return 0
        return self._tx(change)

    def prune(self, *, keep_days: float = 30, now: Optional[float] = None) -> int:
        """Drop finished history older than the retention window (review R10); returns works removed.

        Only finished works go, with their attempts, actions, decided approvals and settled
        deliveries. Anything unknown, waiting, running, still referenced by live work, or with a
        delivery whose outcome is unsettled stays until the owner resolves it.
        """
        cutoff = (now if now is not None else time.time()) - keep_days * 86400

        def candidates(data) -> set[str]:
            works = data["works"]
            old = {i for i, r in works.items() if r["status"] in TERMINAL and float(r.get("updated_at") or 0) < cutoff}
            kept = set(works) - old
            old -= {r.get("parent_id") for i, r in works.items() if i in kept}
            old -= {d for i in kept for d in works[i].get("dependencies", [])}
            old -= {a["work_id"] for a in data["actions"].values() if (a["status"] in {"intent", "unknown", "background"} or (a["status"] == "ended_unseen" and a.get("recheck_pending")))}
            old -= {d["work_id"] for d in data["deliveries"].values() if d["status"] in {"queued", "sending", "unknown"}}
            old -= {a["work_id"] for a in data["approvals"].values() if a["status"] == "pending"}
            return old

        def old_post(row) -> bool:
            return row.get("status") == "closed" and float(row.get("closed_at") or 0) < cutoff

        def settled(row) -> bool:
            # A delivery without a work (reminders, notices) ages out on its own once its outcome is settled.
            return (not row.get("work_id") and row["status"] not in {"queued", "sending", "unknown"}
                    and float(row.get("updated_at") or row.get("created_at") or 0) < cutoff)

        with self.store._lock:
            if not self.path.exists():
                return 0
            data = self._read()
            if not candidates(data) and not any(settled(r) for r in data["deliveries"].values()) \
                    and not any(old_post(r) for r in data["posts"].values()):
                return 0  # nothing to drop: don't rewrite the document

        def change(data):
            gone = candidates(data)
            for work_id in gone:
                del data["works"][work_id]
            for bucket in ("attempts", "actions", "approvals", "deliveries"):
                data[bucket] = {k: v for k, v in data[bucket].items() if v.get("work_id") not in gone}
            data["deliveries"] = {k: v for k, v in data["deliveries"].items() if not settled(v)}
            data["posts"] = {k: v for k, v in data["posts"].items() if not old_post(v)}
            return len(gone)
        return self._tx(change)

    @staticmethod
    def _end_unseen(data, action):
        action.update(status="ended_unseen", ended_at=time.time(), recheck_pending=True)
        work = data["works"].get(action["work_id"])
        if work and work.get("verification") not in (None, "", "unverified"):
            work.update(verification="unverified", revision=work["revision"] + 1)

    @staticmethod
    def _background_after_restart(action) -> str:
        """same | gone | unsure for a background action found at start-up."""
        identity = action.get("process_identity")
        if identity:
            return _identity_state(identity)
        pid = _legacy_pid(action)
        if not pid:
            return "unsure"
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return "unsure"
        if not _proc_readable():
            return "unsure"
        return "unsure" if _proc_start_time(pid) is not None else "gone"  # alive but unconfirmable: stay unknown

    def reconcile(self):
        if not self.path.exists():
            return
        def change(data):
            for action in data["actions"].values():
                if action["status"] == "background" and not action["read_only"]:
                    state = self._background_after_restart(action)
                    if state == "same":
                        continue  # the very same process is still running: today's rules for background apply
                    if state == "gone":
                        self._end_unseen(data, action)
                        continue
                if action["status"] in {"intent", "background"}:
                    action["status"] = "interrupted" if action["read_only"] else "unknown"
                    work = data["works"][action["work_id"]]
                    if not action["read_only"]:
                        work.update(status="unknown", revision=work["revision"] + 1)
            for attempt in data["attempts"].values():
                if attempt["status"] == "running":
                    attempt["status"] = "interrupted"
                    row = data["works"][attempt["work_id"]]
                    if row["status"] == "running":
                        unknown = any(a["work_id"] == row["id"] and a["status"] == "unknown" for a in data["actions"].values())
                        row.update(status="unknown" if unknown else "interrupted", revision=row["revision"] + 1)
            for delivery in data["deliveries"].values():
                if delivery["status"] == "sending":
                    delivery["status"] = "unknown"
        self._tx(change)
