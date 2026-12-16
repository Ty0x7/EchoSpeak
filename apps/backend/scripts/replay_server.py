"""Replay recorded model answers (test-speed item D, 16 Dec 2026).

A recording (``model-calls.jsonl``, written by scripts/model_recorder.py during a harness_eval run) holds what the model
was sent and what it answered. Replaying feeds those answers back to the real loop, so a change to Echo's own handling
(tool handling, trimming, the Tasks note, the guards) can be checked without a model.

The one rule: if the new code sends the model anything different from the recording, that is a MISS. A miss is never a
pass; it means "needs a live run". Nothing is invented, and nothing but the three things in ``normalize_request`` is
ignored when comparing.

WHAT REPLAY DOES NOT COVER (a HIT says nothing about these; a gate must send them to a live run):
* stream parsing: ``ChatClient._stream``, ThinkTagScrubber, tool-call fragment merging, missing-id generation,
  _RepeatedProse / detect_repetition, stream_error / incomplete handling. The answer is rebuilt from the recording's
  summary, not parsed from a stream;
* routing and the endpoint: resolve_endpoint, ports, headers, the privacy gate, the served-window lookup. The stand-in
  endpoint is fixed (127.0.0.1:9, provider "replay"), so the body's ``model`` and provider-dependent fields come from
  that stand-in, not from the real endpoint;
* tool-schema key order is compared (as the bytes the provider sends), but anything the server does with it is not run.
* settings (settings.json, model_capability_profiles, output and context limits), presets (~/.config/echospeak/*.ini), the
  model file and quant, and llama-server's version and flags are NOT compared. A HIT means "same Echo code path only"; it
  is not bound to a model fingerprint (item C), so no gate may count it before it is.
The code guard is an allow-list: a HIT needs every file changed since the recording's commit to be in COVERED_FILES /
COVERED_PREFIXES (the code replay runs, plus tests and docs). Any other change, a rename (both paths are listed), a
commit that cannot be read, or a recording made from a dirty tree ("+dirty") gives PARTIAL, never HIT.
A HIT also reproduces one recorded sample: it is "replayed", never a new repeat.

NO REAL RECORDING CAN BE A HIT YET. Real harness_eval runs write no outcome.json, and per-case project names and the stand-in
provider differ from the live ones. The first Echo-level proof needs ``harness_eval --replay``, which is not built; the wire-level
self-replay of a real run (feeding its own requests back) only shows the loader and server work, not that Echo replays.

* ``ReplayClient`` is the fake provider: the loop's ``client`` that answers from the recording (in-process).
* ``make_server`` is the same over HTTP (OpenAI-compatible SSE; HTTP 409 on a miss) for a real isolated backend.
* ``RecordingClient`` writes a recording in the same format around any client (used to make synthetic fixtures).
* ``load_recording`` refuses anything that is not a recorded TEST task: his chats are never a source.

Standard library only, plus agent.lean.provider for the fake provider. No model server, no GPU, loopback only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable

# Allow-lists everywhere. The WHOLE request body is compared (model, stream, stream_options, max_tokens, every field);
# nothing is ignored. Sources come only from the fixed default roots (callers may only narrow them). outcome.json only
# in its exact shape: the answer, and a digest of the project's files (path -> sha256).
OUTCOME_SCHEMA = {"text": str, "stop_reason": str, "success": bool, "error": str, "files": dict}

# The allow-list of code replay actually exercises (loop and tools, run in-process), plus changes that cannot reach a
# request: tests and docs. A change to ANY other file since the recording's commit makes the verdict PARTIAL.
COVERED_FILES = tuple(f"apps/backend/agent/lean/{n}.py" for n in (
    "loop", "coding", "toolbox", "tool_outputs", "terminal", "approvals", "file_changes", "read_ledger", "read_outline",
    "verification", "personas", "tool_prompting", "observations"))
COVERED_PREFIXES = ("apps/backend/tests/", "docs/")
COVERED_SUFFIXES = (".md",)


def is_covered(path: str) -> bool:
    return path in COVERED_FILES or path.startswith(COVERED_PREFIXES) or path.endswith(COVERED_SUFFIXES)


BACKEND = Path(__file__).resolve().parents[1]
TEST_ROOTS: list[Path] = []  # honoured only when ECHOSPEAK_TESTING is set
PROJECT_ROOTS = ("~/.cache/echospeak-heval",)  # where harness_eval keeps case projects (never read, only named in meta)


def _real_home() -> Path:
    import pwd

    return Path(pwd.getpwuid(os.getuid()).pw_dir)  # not $HOME, which a process can point elsewhere


def _homes() -> list[Path]:
    """The passwd home and $HOME (they differ in a user namespace, where the uid maps to root). Denies cover both."""
    homes = [_real_home()]
    if os.environ.get("HOME"):
        homes.append(Path(os.environ["HOME"]))
    return [Path(os.path.realpath(h)) for h in dict.fromkeys(homes)]


def default_roots() -> list[Path]:
    """The fixed allow-list: harness_eval's OUT dir and the campaign evidence. Callers may only narrow it."""
    roots = [BACKEND / "data" / "evals" / "harness", *[h / "Work/echo-labs/evidence" for h in _homes()]]
    if os.environ.get("ECHOSPEAK_TESTING"):  # the tests' own tmp dirs (named by the test; never set in production)
        roots += TEST_ROOTS
    return [Path(os.path.realpath(r)) for r in roots]


def data_dirs() -> list[Path]:
    """Every EchoSpeak data dir: never a source, and never inside or below a root."""
    dirs = [h / rel for h in _homes() for rel in (".local/share/ai.echospeak.desktop", ".local/share/echospeak", ".config/echospeak")]
    for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME"):
        if os.environ.get(name):
            dirs += [Path(os.environ[name]) / "ai.echospeak.desktop", Path(os.environ[name]) / "echospeak"]
    if os.environ.get("ECHOSPEAK_DATA_DIR"):
        dirs.append(Path(os.environ["ECHOSPEAK_DATA_DIR"]))
    return [Path(os.path.realpath(d)) for d in dirs]


def project_digest(root: Path) -> dict[str, str]:
    """path -> sha256 of every regular file under ``root`` (symlinks are not followed)."""
    out: dict[str, str] = {}
    root = Path(root)
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            file = Path(base) / name
            if file.is_file() and not file.is_symlink():
                out[str(file.relative_to(root))] = hashlib.sha256(file.read_bytes()).hexdigest()
    return out


def changed_files_since(commit: str, repo: Path = BACKEND) -> list[str] | None:
    """Files changed from ``commit`` to the working tree (committed or not), or None when that cannot be told."""
    import subprocess

    commit = str(commit or "")  # "<sha>+dirty": made with uncommitted edits we cannot see, so it cannot be diffed
    if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        return None
    try:
        top = subprocess.run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=30, check=True).stdout.strip()
        diff = subprocess.run(["git", "-C", top, "diff", "--no-renames", "--name-only", commit], capture_output=True, text=True, timeout=60, check=True).stdout
        new = subprocess.run(["git", "-C", top, "ls-files", "--others", "--exclude-standard"], capture_output=True, text=True, timeout=60, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return [line.strip() for line in (diff + new).splitlines() if line.strip()]


# The prompt's last line (agent/lean/prompt.py now_line): "- Now: Monday, June 01, 2026 10:00 AM CST".
_NOW = re.compile(r"^(- Now: )[A-Z][a-z]+, [A-Z][a-z]+ \d{2}, \d{4} \d{2}:\d{2} [AP]M [^\s]{0,12}(?=\s*\Z)", re.M)
# pytest's summary line only: "3 passed in 0.12s", "== 1 failed, 2 passed, 1 warning in 4.56s ==", "... in 1.2s (0:00:01)".
_W = r"(?:passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?|rerun)"
_PYTEST = re.compile(rf"^((?:=+ )?\d+ {_W}(?:, \d+ {_W})* in )\d+\.\d+s((?: \(\d+:\d{{2}}:\d{{2}}\))?(?: =+)?)$", re.M)
ROOT_TOKEN = "<run-dir>"


class RefusedSource(Exception):
    """The recording is not a recorded test task, or is damaged."""


class ReplayMiss(Exception):
    """Echo sent the model something the recording does not have. Never a pass: it needs a live run."""


# ── normalisation: the whole list; each entry has a test, and nothing else is ever ignored ──────────────────────
def _scrub(text: str, role: str, run_dir: str | None) -> str:
    if role == "system":
        text = _NOW.sub(r"\1<now>", text)  # only the system message's exact clock line
    if run_dir:  # project paths sit under a per-run directory
        text = re.sub(re.escape(run_dir.rstrip("/")) + r"(?![\w.-])", ROOT_TOKEN, text)
    if role == "tool":
        text = _PYTEST.sub(r"\1<T>s\2", text)  # only pytest's summary line, inside a tool result
    return text


def normalize_request(request: dict[str, Any], run_dir: str | None = None) -> dict[str, Any]:
    json.dumps(request, ensure_ascii=False, allow_nan=False).encode("utf-8")  # as httpx encodes: unsendable raises
    out = json.loads(json.dumps(request, allow_nan=False))
    for message in out.get("messages") or []:
        if isinstance(message.get("content"), str):
            message["content"] = _scrub(message["content"], str(message.get("role")), run_dir)
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            if isinstance(fn.get("arguments"), str) and run_dir:
                fn["arguments"] = re.sub(re.escape(run_dir.rstrip("/")) + r"(?![\w.-])", ROOT_TOKEN, fn["arguments"])
    return out


# ── recordings ──────────────────────────────────────────────────────────────────────────────────────────────────
class Recording(list):
    run_dir: Path
    projects_root: str | None = None
    outcome: dict[str, Any] | None = None
    commit: str = ""
    sha256: str = ""


def parse_mountinfo(text: str) -> set[str]:
    """Mount points from /proc/self/mountinfo; the kernel writes space, tab, newline and backslash as octal escapes."""
    return {re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), line.split()[4]) for line in text.splitlines() if len(line.split()) > 4}


def _mount_points() -> set[str]:
    try:
        with open("/proc/self/mountinfo", encoding="utf-8") as fh:
            return parse_mountinfo(fh.read())
    except OSError:
        raise RefusedSource("cannot read the mount table, so bind mounts cannot be ruled out: refused") from None


def _regular_file(path: Path, root_dev: int) -> Path:
    """The file, only if it is a regular file (no symlink), alone (no hard link) and on the allowed root's device."""
    try:
        info = os.lstat(path)
    except OSError:
        raise RefusedSource(f"{path}: cannot be read") from None
    if not stat.S_ISREG(info.st_mode):
        raise RefusedSource(f"{path}: not a regular file (a symlink or something else)")
    if info.st_nlink != 1:
        raise RefusedSource(f"{path}: hard-linked ({info.st_nlink} names), so it may be someone else's file")
    if info.st_dev != root_dev:
        raise RefusedSource(f"{path}: on another device than the allowed root")
    return path


def check_source(path: Path, allowed_roots: Iterable[Path] | None = None) -> dict[str, Any]:
    return _check_source(path, allowed_roots)[0]


def effective_roots(allowed_roots: Iterable[Path] | None) -> list[Path]:
    """The default roots, or the caller's, which may only NARROW them. A root that is `/`, the home dir, or equal to or
    above any EchoSpeak data dir is refused."""
    defaults = default_roots()
    if allowed_roots is None:
        roots = defaults
    else:
        roots = [Path(os.path.realpath(Path(r).expanduser())) for r in allowed_roots]
        for r in roots:
            if not any(r == d or d in r.parents for d in defaults):
                raise RefusedSource(f"{r}: outside the default allow-list (callers may only narrow it)")
    for r in roots:
        if r == Path("/") or r in _homes() or any(r == d or r in d.parents for d in data_dirs()):
            raise RefusedSource(f"{r}: too broad, or an EchoSpeak data dir, so refused as a root")
    return roots


def _check_source(path: Path, allowed_roots: Iterable[Path] | None) -> tuple[dict[str, Any], Path, int]:
    """(meta, real run dir, the allowed root's device). The run's meta.json, if this is a recorded test task. Allow-list: every condition must hold, else RefusedSource.

    * its real path is under one of ``allowed_roots`` (given explicitly by the caller), with no mount point below the root;
    * no folder on the way is named ``private`` (any case), by its given name or its real one;
    * every file we read is a regular file, alone (st_nlink == 1) and on the root's device;
    * meta.json names a registered test set, and every case in it belongs to that set.
    """
    roots = effective_roots(allowed_roots)
    given = Path(os.path.abspath(Path(path).expanduser()))
    run = Path(os.path.realpath(given))
    root = next((r for r in roots if run == r or r in run.parents), None)
    if root is None:
        raise RefusedSource(f"{run}: not under an allowed root")
    for d in data_dirs():  # a hard deny that holds inside any root
        if run == d or d in run.parents:
            raise RefusedSource(f"{run}: an EchoSpeak data dir is never a source")
    for candidate in (given, run):
        if any(part.lower() == "private" for part in candidate.parts):
            raise RefusedSource(f"{run}: a private folder is never a source")
    mounts = _mount_points()
    walk = root
    for part in run.relative_to(root).parts:
        walk = walk / part
        if str(walk) in mounts:
            raise RefusedSource(f"{walk}: a mount point inside the allowed root")
    root_dev = os.stat(root).st_dev
    if os.stat(run).st_dev != root_dev:
        raise RefusedSource(f"{run}: on another device than the allowed root")
    meta_file = _regular_file(run / "meta.json", root_dev)
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RefusedSource(f"{run}: no meta.json written by harness_eval.py, so not a test-task run") from None
    if not (isinstance(meta, dict) and meta.get("label") and isinstance(meta.get("set"), str)
            and isinstance(meta.get("cases"), list) and meta["cases"]):
        raise RefusedSource(f"{run}: meta.json lacks label, set or cases")
    try:
        import harness_eval  # registered sets
        members = {c.id for c in harness_eval.SETS[meta["set"]]}
    except Exception:
        raise RefusedSource(f"{run}: set {meta['set']!r} is not a registered test set (or the registry cannot be read)") from None
    stray = [c for c in meta["cases"] if c not in members]
    if stray:
        raise RefusedSource(f"{run}: cases {stray[:3]} do not belong to set {meta['set']!r}")
    projects = Path(os.path.realpath(str(meta.get("projects_root") or "")))
    heval = [Path(os.path.realpath(h / r[2:])) for h in _homes() for r in PROJECT_ROOTS]
    inside = run == projects or run in projects.parents
    known = any(projects == h or h in projects.parents for h in heval)  # harness_eval's own project cache, named only
    if not meta.get("projects_root") or not (inside or known):
        raise RefusedSource(f"{run}: its project folder is neither inside the run directory nor harness_eval's project cache")
    if any(projects == d or d in projects.parents for d in data_dirs()):
        raise RefusedSource(f"{run}: its project folder is an EchoSpeak data dir")
    return meta, run, root_dev


def _valid_outcome(value: Any) -> bool:
    return (isinstance(value, dict) and set(value) == set(OUTCOME_SCHEMA)
            and all(type(value[k]) is t for k, t in OUTCOME_SCHEMA.items())
            and all(isinstance(k, str) and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v) for k, v in value["files"].items()))


def load_recording(path: Path, allowed_roots: Iterable[Path] | None = None) -> Recording:
    meta, run, root_dev = _check_source(path, allowed_roots)
    file = _regular_file(run / "model-calls.jsonl", root_dev)
    try:
        raw = file.read_bytes()
        rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    except (OSError, ValueError) as err:
        raise RefusedSource(f"{file}: unreadable ({err})") from None
    if not rows or [r.get("seq") for r in rows] != list(range(1, len(rows) + 1)):
        raise RefusedSource(f"{file}: failed its integrity check (empty, or the call numbers have a gap)")
    for row in rows:
        if not isinstance(row.get("request"), dict) or not isinstance(row.get("response"), dict) or not row["response"]:
            raise RefusedSource(f"{file}: call {row.get('seq')} has no request or no response")
    recording = Recording(rows)
    recording.run_dir, recording.projects_root = run, str(meta.get("projects_root"))
    recording.commit = str(meta.get("commit") or "")
    recording.sha256 = hashlib.sha256(raw).hexdigest()
    recording.outcome = None
    if os.path.lexists(run / "outcome.json"):  # what Echo answered on the recorded run; exact shape or refused
        try:
            outcome = json.loads(_regular_file(run / "outcome.json", root_dev).read_text(encoding="utf-8"))
        except ValueError:
            raise RefusedSource(f"{run}/outcome.json: unreadable") from None
        if not _valid_outcome(outcome):
            raise RefusedSource(f"{run}/outcome.json: not exactly {sorted(OUTCOME_SCHEMA)} with the right types")
        recording.outcome = outcome
    for index, row in enumerate(recording):  # older recordings kept no tool-call ids: the next request has them
        calls = row["response"].get("tool_calls") or []
        if calls and index + 1 < len(recording):
            sent = [m for m in recording[index + 1]["request"].get("messages") or [] if m.get("role") == "assistant" and m.get("tool_calls")]
            ids = [c.get("id") for c in (sent[-1]["tool_calls"] if sent else [])]
            for call, call_id in zip(calls, ids):
                if not call.get("id"):
                    call["id"] = call_id
    return recording


# ── the replayer: compare, then answer or report a miss ─────────────────────────────────────────────────────────
class Replayer:
    def __init__(self, calls: Recording, current_root: str | None = None, code_changes: list[str] | None = None) -> None:
        """``code_changes``: the files changed since the recording's commit (changed_files_since). None means it was not
        checked, which makes the verdict PARTIAL: replay cannot vouch for code it did not see."""
        if not isinstance(calls, Recording):  # only what load_recording accepted: it ran the source check
            raise TypeError("Replayer takes a Recording from load_recording(), not a bare list")
        self.calls, self.current_root = list(calls), current_root
        self.recorded_root = calls.projects_root
        self.outcome = calls.outcome
        self.code_changes = code_changes
        self.answer_checked = False
        self.files_empty = False
        self.position = 0
        self.misses: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def _miss(self, field: str, want: Any = "", got: Any = "") -> dict[str, Any]:
        miss = {"call": self.position + 1, "field": field, "want": _text(want), "got": _text(got)}
        self.misses.append(miss)
        return miss

    def answer(self, request: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """(recorded response, None) on a hit, (None, miss) otherwise. A miss never advances and never answers.

        The response carries ``__status``: the HTTP status the recorded call had (an error row stays an error)."""
        with self._lock:
            if self.position >= len(self.calls):
                return None, self._miss("EXTRA", "no more recorded calls", (request.get("messages") or [])[-1:])
            recorded = self.calls[self.position]
            sent = request.get("messages") or []
            if any(m.get("reasoning_content") for m in sent) and not any((c.get("response") or {}).get("reasoning_full") for c in self.calls):
                return None, self._miss("reasoning_content", "recording keeps no full reasoning", "reasoning_content sent back")
            want = normalize_request(recorded["request"], self.recorded_root)
            try:
                got = normalize_request(request, self.current_root)
            except (TypeError, ValueError) as err:  # live could not even send this body (httpx encodes with no default)
                return None, self._miss("ENCODING", "a body live can send", f"{type(err).__name__}: {err}")
            if json.dumps(want.get("tools")) != json.dumps(got.get("tools")):  # tool schemas: key order is bytes on the wire
                return None, self._miss("tools", want.get("tools"), got.get("tools"))
            if want != got:  # the whole request, deny by default
                for field in sorted(set(want) | set(got)):
                    if field == "messages":
                        wm, gm = want.get("messages") or [], got.get("messages") or []
                        for i in range(max(len(wm), len(gm))):
                            a, b = (wm[i] if i < len(wm) else None), (gm[i] if i < len(gm) else None)
                            if a != b:
                                return None, self._miss("messages", a, b)
                    elif want.get(field, "<absent>") != got.get(field, "<absent>"):
                        return None, self._miss(field, want.get(field, "<absent>"), got.get(field, "<absent>"))
            self.position += 1
            response = dict(recorded.get("response") or {})
            response["__status"] = int(recorded.get("status") or 200)
            return response, None

    def finish(self, text: str, stop_reason: str = "", success: bool = True, error: str = "", files: dict | None = None) -> None:
        """Compare the ANSWER Echo produced (after the post-answer guards) with the recorded one; a difference is a miss."""
        with self._lock:
            self.answer_checked = True
            if self.outcome is None:
                return
            self.files_empty = files == {}
            now = {"text": text, "stop_reason": stop_reason, "success": success, "error": error, "files": files}
            for key, kind in OUTCOME_SCHEMA.items():  # every field, always
                if type(now[key]) is not kind or self.outcome[key] != now[key]:
                    self._miss("ANSWER:" + key, self.outcome[key], now[key])
                    return

    def verdict(self) -> str:
        """HIT only when every request matched, every call was used and the answer matched; PARTIAL if no answer was recorded; else MISS."""
        with self._lock:
            if not self.misses and self.position < len(self.calls):
                self._miss("SHORT", f"{len(self.calls)} recorded calls", f"{self.position} requests")
            elif not self.misses and self.outcome is not None and not self.answer_checked:
                self._miss("ANSWER", "recorded answer", "answer not compared (call finish())")
            if self.misses:
                return "MISS"
            return "HIT" if not self.partial_reasons() else "PARTIAL"  # nothing to vouch for the rest: never a plain HIT

    def partial_reasons(self) -> list[str]:
        reasons = []
        if self.outcome is None:
            reasons.append("the recording has no outcome.json, so the answer and the project files were not compared")
        if self.code_changes is None:
            reasons.append("the code changed since the recording was not checked")
        else:
            touched = [f for f in self.code_changes if not is_covered(f)]
            if touched:
                reasons.append(f"files replay does not run changed since the recording: {', '.join(touched[:4])}")
        if self.outcome is not None and (not self.outcome.get("files") or self.files_empty):
            reasons.append("an empty project-file list on one side, so the files were not compared")
        return reasons

    def passed(self) -> bool:
        """The only pass a gate may count. MISS and PARTIAL both mean "needs a live run"."""
        return self.verdict() == "HIT"

    def report(self) -> str:
        verdict = self.verdict()
        if verdict == "PARTIAL":
            return ("PARTIAL: requests matched, but " + "; ".join(self.partial_reasons())
                    + ": needs a live run for a verdict, never a pass.")
        if verdict == "HIT":
            return (f"HIT: all {len(self.calls)} requests and the answer matched the recording (model {model_of(self.calls)}). "
                    "Same Echo code path only: stream parsing, routing, headers, the privacy gate, the endpoint, settings, presets, "
                    "the model file and the server flags are not compared (see the module docstring); "
                    "a replayed sample, never a new repeat.")
        first = self.misses[0]
        return (f"MISS at call {first['call']} ({first['field']}): needs a live run, never a pass.\n"
                f"  recorded: {first['want'][:300]}\n  sent now: {first['got'][:300]}")


def model_of(calls: list[dict[str, Any]]) -> str:
    return str((calls[0]["request"].get("model") if calls else "") or "?")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


# ── the fake provider: the REAL provider code builds the body; only the network send is replaced ───────────────────
def _wire_client():
    from agent.lean.provider import ChatClient, Endpoint

    class WireClient(ChatClient):
        """provider.ChatClient with its network send replaced. ``stream_turn`` is the real one: it builds the exact HTTP
        body (messages after _chat_history, tools, tool_choice, temperature, max_tokens, reasoning_effort or
        chat_template_kwargs from the client's own attribute, model, stream flags) and hands it to ``_stream``."""

        def __init__(self, model: str, provider: str = "replay") -> None:
            super().__init__(Endpoint("http://127.0.0.1:9/v1", "", model, provider, True))
            self.hook: Any = None
            self.on_unsendable: Any = None

        def _prepare_window(self) -> None:  # no GPU handoff, no window lookup
            return

        def _stream(self, body, on_reasoning, on_content, cancel, detect_repetition=True):
            try:  # encoded exactly as httpx does it: no default, no NaN. A body live cannot send is a miss
                wire = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                wire.encode("utf-8")  # httpx encodes to bytes: a lone surrogate cannot be sent
            except (TypeError, ValueError) as err:
                if self.on_unsendable:
                    self.on_unsendable(err)
                raise ReplayMiss(f"MISS (ENCODING): live could not send this body ({err}); needs a live run") from None
            return self.hook(json.loads(wire), on_reasoning, on_content)

    return WireClient


def ReplayClient(replayer: Replayer, provider: str = "replay"):  # noqa: N802
    """The loop's ``client``, answering from a recording. A miss raises ReplayMiss and ends the turn there."""
    from agent.lean.provider import ModelTurn, ProviderError, ToolCall

    client = _wire_client()(model_of(replayer.calls), provider)
    client.replayer = replayer

    def hook(body, on_reasoning, on_content):
        response, miss = replayer.answer(body)
        if miss:
            raise ReplayMiss(f"MISS at call {miss['call']} ({miss['field']}): needs a live run")
        status = response.get("__status", 200)
        if status >= 400:  # the server's error is replayed as that error, never as an empty answer
            raise ProviderError(status, _text(response.get("raw") or "recorded error"))
        if "raw" in response and "content" not in response:
            with replayer._lock:
                replayer._miss("non-stream", "a non-stream row", "not replayable in-process")
            raise ReplayMiss("MISS: non-stream recorded rows are not replayable in-process; needs a live run")
        reasoning = response.get("reasoning_full") or response.get("reasoning") or ""
        if reasoning and on_reasoning:
            on_reasoning(reasoning)
        if response.get("content") and on_content:
            on_content(response["content"])
        usage = response.get("usage") or {}
        return ModelTurn(content=response.get("content") or "", reasoning=reasoning, finish_reason=response.get("finish_reason") or "",
                         tool_calls=[ToolCall(c.get("id") or f"call_{i}", c["name"], c.get("arguments") or "") for i, c in enumerate(response.get("tool_calls") or [])],
                         usage={"prompt": int(usage.get("prompt", usage.get("prompt_tokens", 0)) or 0),
                                "completion": int(usage.get("completion", usage.get("completion_tokens", 0)) or 0)} if usage else {})

    def unsendable(err):
        with replayer._lock:
            replayer._miss("ENCODING", "a body live can send", f"{type(err).__name__}: {err}")

    client.hook, client.on_unsendable = hook, unsendable
    return client


def RecordingClient(inner: Any, out: Path, model: str = "replay-model", provider: str = "replay"):  # noqa: N802
    """The real provider code around a scripted ``inner`` client; each call's exact body is written in the format of
    model-calls.jsonl (what scripts/model_recorder.py writes). Used to make synthetic fixtures."""
    from agent.lean.provider import ProviderError

    out = Path(out)
    client = _wire_client()(model, provider)
    state = {"seq": 0}

    def write(body, status, response):
        state["seq"] += 1
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"seq": state["seq"], "status": status, "request": body, "response": response}, ensure_ascii=False) + "\n")

    def hook(body, on_reasoning, on_content):
        try:
            turn = inner.stream_turn(body["messages"], tools=body.get("tools"), temperature=body.get("temperature"),
                                     on_reasoning=on_reasoning, on_content=on_content)
        except ProviderError as err:
            write(body, int(err.status), {"raw": str(err.detail)})
            raise
        response = {"content": turn.content, "reasoning_chars": len(turn.reasoning or ""), "reasoning": (turn.reasoning or "")[:1500],
                    "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in turn.tool_calls],
                    "finish_reason": turn.finish_reason, "usage": dict(turn.usage or {}), "timings": {}}
        if turn.reasoning:
            response["reasoning_full"] = turn.reasoning
        write(body, 200, response)
        return turn

    def record_outcome(text: str, stop_reason: str = "", success: bool = True, error: str = "", *, project: Path) -> None:
        """What Echo answered on this run and what it left in the project, so a replay compares more than the requests."""
        (out.parent / "outcome.json").write_text(json.dumps(
            {"text": text, "stop_reason": stop_reason, "success": success, "error": error,
             "files": project_digest(project)}), encoding="utf-8")

    client.hook, client.record_outcome = hook, record_outcome
    return client


# ── the same over HTTP, for a real isolated backend (it re-chunks the answer: provider.py's stream parsing is not exercised) ──
class _Handler(BaseHTTPRequestHandler):
    replayer: Replayer

    def log_message(self, *_: Any) -> None:
        return

    def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._send(404, b"{}")
        response, miss = self.replayer.answer(request)
        if miss:  # never invent an answer
            return self._send(409, json.dumps({"error": {"message": "replay miss: needs a live run", "miss": miss}}).encode())
        status = response.get("__status", 200)
        if status >= 400 or ("raw" in response and "content" not in response):  # an error row stays that error
            raw = response.get("raw")
            return self._send(status, (raw if isinstance(raw, str) else json.dumps(raw if raw is not None else {"error": "recorded error"})).encode())
        delta: list[dict[str, Any]] = []
        if response.get("reasoning_full") or response.get("reasoning"):
            delta.append({"reasoning_content": response.get("reasoning_full") or response["reasoning"]})
        if response.get("content"):
            delta.append({"content": response["content"]})
        if response.get("tool_calls"):
            delta.append({"tool_calls": [{"index": i, "id": c.get("id") or f"call_{i}", "type": "function",
                                          "function": {"name": c["name"], "arguments": c.get("arguments") or ""}}
                                         for i, c in enumerate(response["tool_calls"])]})
        chunks = [{"choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in delta]
        chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": response.get("finish_reason") or "stop"}],
                       "usage": response.get("usage") or {}})
        wire = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        self._send(200, wire.encode(), "text/event-stream")


def make_server(replayer: Replayer, port: int = 0) -> ThreadingHTTPServer:
    handler = type("ReplayHandler", (_Handler,), {"replayer": replayer})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.replayer = replayer  # type: ignore[attr-defined]
    return server
