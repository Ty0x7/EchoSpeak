"""Official-SDK Model Context Protocol client for EchoSpeak.

The MCP SDK owns framing, negotiation, pagination, cancellation and transport
lifecycle. EchoSpeak owns Connection scope, capability policy, ToolRuns and
approvals. Server-provided annotations are descriptive hints, never execution
authority unless a reviewed configuration explicitly accepts them.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import hashlib
import json
import os
import re
import signal
import threading
import time
import uuid
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlsplit

import httpx
from loguru import logger

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.sse import sse_client
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamable_http_client

    _SDK_AVAILABLE = True
    _SDK_ERROR = ""
except Exception as exc:  # pragma: no cover - dependency/readiness boundary
    ClientSession = Any  # type: ignore[assignment,misc]
    StdioServerParameters = Any  # type: ignore[assignment,misc]
    stdio_client = streamable_http_client = sse_client = None  # type: ignore[assignment]
    _SDK_AVAILABLE = False
    _SDK_ERROR = str(exc)

# SDK 2.x speaks the stateless 2026-07-28 spec: `server/discover` first, falling back to the
# legacy initialize handshake for older servers. SDK 1.x only knows the handshake. Both work here.
try:
    import httpx2 as _http
    from mcp.client._probe import negotiate_auto as _negotiate_auto
    from mcp.types import PaginatedRequestParams as _PaginatedRequestParams

    _SDK_MAJOR = 2
except Exception:  # SDK 1.x
    _http = httpx
    _negotiate_auto = None
    _PaginatedRequestParams = None
    _SDK_MAJOR = 1


def re_sub_safe(name: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_]+", "_", str(name or "").strip())
    return value.strip("_") or "unnamed"


def _model_dump(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return dict(value.model_dump(mode="json", by_alias=True, exclude_none=True))
    if isinstance(value, dict):
        return dict(value)
    return {}


def _is_npx(command: str) -> bool:
    """npx itself, by name or path (npx, npx.cmd, C:\\...\\npx.cmd)."""
    from pathlib import PureWindowsPath

    return PureWindowsPath(str(command or "")).name.lower() in {"npx", "npx.cmd", "npx.exe"}


def _safe_error(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"(?i)\bbearer\s+[^\s,;]+", "Bearer [REDACTED]", text)
    text = re.sub(
        r"(?i)\b(token|secret|password|authorization|api[_-]?key)\s*[=:]\s*[^\s,;]+",
        lambda match: f"{match.group(1)}=[REDACTED]",
        text,
    )
    return text[:1000]


def _validate_http_url(value: str) -> str:
    parsed = urlsplit(str(value or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("MCP HTTP transport requires an absolute HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("MCP URL userinfo must be stored as a credential, not embedded in the URL")
    hostname = parsed.hostname.casefold()
    local = hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not local:
        raise ValueError("Remote MCP HTTP transport requires HTTPS")
    return parsed.geturl()


def _drop_duplicate_text(result: Any) -> Any:
    """Servers following the MCP spec send structured results twice: as structuredContent
    and as a text item holding the same JSON. Keep one copy, so the model's context (and
    the 14k-character tool-output window) isn't half spent on a repeat."""
    if not isinstance(result, dict) or not isinstance(result.get("structuredContent"), dict):
        return result
    structured = result["structuredContent"]
    kept = []
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                if json.loads(str(item.get("text") or "")) == structured:
                    continue
            except (TypeError, ValueError):
                pass
        kept.append(item)
    return {**result, "content": kept}


def _session_only(annotations: dict[str, Any]) -> bool:
    """Explicitly closed-world, non-destructive and repeatable: no process, network or data loss."""
    def flag(*names: str) -> Any:
        return next((annotations[n] for n in names if n in annotations), None)

    return (flag("destructiveHint", "destructive_hint") is False
            and flag("openWorldHint", "open_world_hint") is False
            and flag("idempotentHint", "idempotent_hint") is True)


_SHELL_COMMANDS = {
    "cmd",
    "cmd.exe",
    "powershell",
    "powershell.exe",
    "pwsh",
    "pwsh.exe",
    "bash",
    "sh",
    "zsh",
}


def _auth_status(state: "MCPServerState") -> dict[str, Any]:
    if state.transport == "stdio" or not state.url:
        return {"state": ""}
    try:
        from agent import mcp_oauth
        return mcp_oauth.status(state.name, state.url, state.last_error)
    except Exception:
        return {"state": ""}


# Main's rule stays the base (#320): an argument that contains one of these words is refused. An exemption rests on a
# fact, never on the argument's shape, because a secret can be written in any shape (PR #345 reviews: path-like,
# ALL_CAPS, digit-only and module-name secrets got through shape exemptions): the path exists, the name is one of
# this server's own brokered environment keys, or the words are only ordinary English ones (tokenizer).
_CREDENTIAL_MARKERS = ("token", "secret", "password", "api-key", "api_key", "bearer")
# Only as a package or path part (tokenizer-mcp, @x/tokenizers): glued to a value by ':' or '.' it is not stripped.
_ORDINARY_WORDS = re.compile(r"(?i)(?:^|(?<=[-/@_]))(?:tokenizers?|tokenize[ds]?|tokenization|secretary|secretaries)"
                             r"(?=$|[-/@])")
_PATH_SHAPED = re.compile(r"[~./].*|.*/.*|[^\s]+\.[A-Za-z0-9]{1,5}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_REFERENCE_WORDS = {"file", "path", "dir", "env", "var"}  # --token-file, --password-env: where it is
_COUNT = re.compile(r"[0-9]{1,7}")  # ASCII digits only
_EXTRA_CREDENTIAL_WORDS = {"pat", "passwd", "passphrase", "credential", "credentials", "apikey"}
MAX_COUNT = 2_097_152  # a token count flag's value: up to a 2M window


def _marked(text: str) -> bool:
    if text.startswith("-") and "=" in text:
        name, _, value = text.partition("=")
        return _marked(name) or _marked(value)  # --tokenizer=gpt2: the flag's name and its value, each on its own
    low = _ORDINARY_WORDS.sub(" ", text).casefold()
    return any(marker in low for marker in _CREDENTIAL_MARKERS)


def _existing_path(text: str, cwd: str) -> bool:
    """A path-shaped argument (a /, a leading . or ~, or a file extension) that exists: a bare word that happens to
    name a folder in the server's directory does not count (review round 4: -p secret with a secret/ folder)."""
    if not text or len(text) > 4096 or "\0" in text or not _PATH_SHAPED.fullmatch(text):
        return False
    try:
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = Path(cwd or ".").expanduser() / path
        return path.exists()
    except (OSError, ValueError):
        return False


def _plain_reference(args: list[str], index: int, cwd: str, env_names: set[str]) -> bool:
    """An argument with a credential word in it that is known not to hold the credential itself."""
    text = args[index]
    if text in env_names or _existing_path(text, cwd):
        return True  # -e GITHUB_TOKEN (a key this server's environment holds); /home/me/secret-santa/server.py
    previous = args[index - 1] if index else ""
    if previous.startswith("-") and "=" not in previous and _flag_value_ok(previous, text, cwd, env_names):
        return True  # the value after --token-file or --max-tokens
    if text.startswith("-"):
        name, eq, value = text.partition("=")
        if eq:
            return (not _marked(name) and _existing_path(value, cwd)) or _flag_value_ok(name, value, cwd, env_names)
        following = args[index + 1] if index + 1 < len(args) else ""
        return _flag_value_ok(name, following, cwd, env_names)
    return False


def _flag_value_ok(flag: str, value: str, cwd: str, env_names: set[str]) -> bool:
    """A flag with a credential word whose value is known not to be the credential."""
    words = [w for w in re.split(r"[-_.]+", flag.casefold().lstrip("-")) if w]
    if not words:
        return False
    if words[-1] in {"env", "var"}:
        return value in env_names  # --password-env NAME: a key of this server's environment
    if words[-1] in _REFERENCE_WORDS:
        return _existing_path(value, cwd)  # --token-file PATH
    if words[0] in {"max", "min"} and words[-1] in {"tokens", "token"} and not any(_marked(w) for w in words[1:-1]):
        return bool(_COUNT.fullmatch(value)) and int(value) <= MAX_COUNT
    return False


def _credential_argument(args: list[str], cwd: str = "", env_names: Optional[set[str]] = None) -> bool:
    """An MCP stdio argument that may hold a credential (#320): an argument with a credential word in it that is not
    known to be a plain reference (_plain_reference), a value that is itself a credential (a known key format, a
    bearer header, a password in a URL), or a credential flag main's words missed (--pat x) with a value."""
    from agent.memory_credentials import contains_credential

    names = {n for n in (env_names or set()) if isinstance(n, str) and _ENV_NAME.fullmatch(n)}
    for index, text in enumerate(args):
        if _existing_path(text, cwd):
            continue  # a path that exists is a path (/home/me/sk-learn-toolkit/server.py matched a key format)
        if contains_credential(text):
            return True
        if text.startswith("-"):
            name, eq, value = text.partition("=")
            words = set(re.split(r"[-_.]+", name.casefold().lstrip("-")))
            following = args[index + 1] if index + 1 < len(args) else ""
            given = value if eq else ("" if following.startswith("-") else following)
            if (words & _EXTRA_CREDENTIAL_WORDS and given and not _existing_path(given, cwd)
                    and not _flag_value_ok(name, given, cwd, names)):
                return True  # --pat x; not --with-credentials --port 3000, not --credentials ~/creds.json
        if _marked(text) and not _plain_reference(args, index, cwd, names):
            return True
    return False


from agent.lean.home_assistant import is_home_assistant_server  # noqa: E402  (recognition lives with the approval rules)


# (server identity, tool) pairs known to only read, each verified from the server's real tool list in source we have.
# The identity is home_assistant.server_identity(state): the package, image or address, not the local label.
# Empty: none is checked in yet, so every MCP tool counts as changing things and as outward.
KNOWN_READ_MCP_TOOLS: frozenset = frozenset()


@dataclass
class MCPServerState:
    name: str
    command: str = ""
    args: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict, repr=False)
    cwd: str = ""
    transport: str = "stdio"
    url: str = ""
    headers: Dict[str, str] = field(default_factory=dict, repr=False)
    enabled: bool = True
    timeout_s: float = 15.0
    capability_policies: Dict[str, str] = field(default_factory=dict)
    accept_server_read_only_hints: bool = False
    connection_id: str = ""
    project_ids: List[str] = field(default_factory=list)
    session_ids: List[str] = field(default_factory=list)
    allow_global: bool = True
    running: bool = False
    last_error: str = ""
    tools: List[Dict[str, Any]] = field(default_factory=list)
    resources: List[Dict[str, Any]] = field(default_factory=list)
    resource_templates: List[Dict[str, Any]] = field(default_factory=list)
    prompts: List[Dict[str, Any]] = field(default_factory=list)
    server_capabilities: Dict[str, Any] = field(default_factory=dict)
    protocol_version: str = ""
    inventory_changed: bool = False
    last_progress: Dict[str, Any] = field(default_factory=dict)
    started_at: Optional[float] = None
    # Review and pin (agent/mcp_trust.py): "" when approved, else new | changed | tools_changed.
    approval: str = ""


# How long to wait before each try to start a server that stopped by itself. A server that then runs for
# RECONNECT_STEADY_S gets all its tries back; one that keeps stopping stays stopped.
RECONNECT_WAITS: tuple[float, ...] = (2.0, 10.0, 60.0)
RECONNECT_STEADY_S = 600.0


# In the environment of each server EchoSpeak starts, with a value of its own: how the processes it left are recognised.
RUN_MARK = "ECHOSPEAK_MCP_RUN"


def _marked_groups(run: str, *, child_only: bool = False) -> set[int]:
    """The process groups with a live process that carries this run's mark; with child_only, only EchoSpeak's own
    child that leads its group: the server itself. Linux only (/proc); empty elsewhere."""
    groups, mark = set(), f"{RUN_MARK}={run}".encode()
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            if mark not in (folder / "environ").read_bytes().split(b"\0"):
                continue
            pid, group = int(folder.name), os.getpgid(int(folder.name))
            parent = int((folder / "stat").read_text().rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            continue  # it ended, or it isn't ours to read
        if not child_only or (pid == group and parent == os.getpid()):
            groups.add(group)
    return groups


class _WatchedStream:
    """The SDK's read stream, telling the session when the server's side of it has closed (the SDK itself only fails
    the calls that follow)."""

    def __init__(self, stream: Any, closed: Callable[[], None]) -> None:
        self._stream, self._tell = stream, closed

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    async def __aenter__(self) -> "_WatchedStream":
        await self._stream.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> Any:
        return await self._stream.__aexit__(*exc)

    def __aiter__(self) -> "_WatchedStream":
        return self

    async def __anext__(self) -> Any:
        try:
            return await self._stream.__anext__()
        except BaseException:
            self._tell()
            raise


class MCPSession:
    """Persistent official-SDK session hosted on one private asyncio thread."""

    def __init__(
        self,
        state: MCPServerState,
        inventory_callback: Optional[Callable[["MCPSession"], None]] = None,
    ):
        self.state = state
        self._inventory_callback = inventory_callback
        self.on_lost: Optional[Callable[["MCPSession"], None]] = None
        self._lost = False  # the server closed the connection; nobody here asked for it
        self.restarts = 0
        self.recovering = False
        self.gave_up = False
        self._run_mark = ""
        self._group = 0  # the server's own process group
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._session: Any = None
        self._stop_event: Optional[asyncio.Event] = None
        self._ready = threading.Event()
        self._closed = False
        # Set when the user stops a turn waiting on a long task; the task is then cancelled on the server.
        self._stop_tasks = threading.Event()

    @property
    def connected(self) -> bool:
        """Running, and the server is still there: ``running`` alone stays true after the server's process exits,
        while the SDK closes the connection. A hosted server that restarted no longer knows the session; the SDK then
        fails every call with "Session terminated"."""
        dispatcher = getattr(self._session, "_dispatcher", None)
        return bool(self.state.running and self._session is not None and not getattr(dispatcher, "_closed", False)
                    and self.state.last_error != "Session terminated")

    def _task_status(self, text: str) -> None:
        self.state.last_progress = {"message": str(text)[:300], "at": time.time()}

    @property
    def stopped_itself(self) -> bool:
        """It is being started again, or was too often: a new chat leaves it alone either way."""
        return self._lost or self.recovering or self.gave_up

    @property
    def runs_tasks(self) -> bool:
        from agent import mcp_tasks
        return mcp_tasks.server_supports(self.state.server_capabilities)

    def start(self) -> bool:
        if not _SDK_AVAILABLE:
            self.state.last_error = f"Official MCP SDK unavailable: {_safe_error(_SDK_ERROR)}"
            return False
        try:
            self._validate_configuration()
            if self.state.transport != "stdio":
                from agent import privacy

                # A hosted server receives every tool call's arguments; Private mode keeps it to your machines.
                privacy.require("remote_connections", self.state.url)
        except Exception as exc:
            from agent.privacy import PrivacyBlocked

            self.state.last_error = str(exc) if isinstance(exc, PrivacyBlocked) else _safe_error(exc)
            return False
        self._closed = self._lost = False
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._thread_main,
            name=f"mcp-sdk-{re_sub_safe(self.state.name)}",
            daemon=True,
        )
        self._thread.start()
        if not self._ready.wait(timeout=max(2.0, self.state.timeout_s + 2.0)):
            self.state.last_error = "Timed out initializing the MCP SDK session"
            self.stop()
            return False
        return bool(self.state.running)

    def _validate_configuration(self) -> None:
        transport = self.state.transport.casefold().replace("-", "_")
        if transport in {"http", "streamablehttp"}:
            transport = "streamable_http"
        if transport not in {"stdio", "streamable_http", "sse"}:
            raise ValueError(f"Unsupported MCP transport: {self.state.transport}")
        self.state.transport = transport
        self.state.timeout_s = min(max(float(self.state.timeout_s), 1.0), 300.0)
        if transport == "stdio":
            if not self.state.command:
                raise ValueError("MCP stdio transport requires a command")
            command_name = Path(self.state.command).name.casefold()
            if command_name in _SHELL_COMMANDS:
                raise ValueError("MCP stdio may not launch an unrestricted shell")
            if _credential_argument([str(argument) for argument in self.state.args], self.state.cwd,
                                    set((self.state.env or {}).keys())):
                raise ValueError(
                    "MCP credentials may not be embedded in process arguments; use brokered environment values"
                )
            if self.state.cwd and not Path(self.state.cwd).expanduser().is_dir():
                raise ValueError("MCP stdio working directory does not exist")
        else:
            self.state.url = _validate_http_url(self.state.url)

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._run())
        except Exception as exc:
            self.state.last_error = _safe_error(exc)
            self.state.running = False
            self._ready.set()
        finally:
            self.state.running = False
            self._session = None
            self._stop_leftovers()
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()
            if self._lost and self.on_lost is not None:
                self.on_lost(self)

    def _stop_leftovers(self) -> None:
        """Stop what a server that is gone left running in its own process group. The SDK does this only for a server
        it had to kill. A group is signalled only while a process in it still carries this run's mark, so a reused
        number can't hit anything else; a process that moved to a group of its own is left alone."""
        for sig, wait in ((signal.SIGTERM, 2.0), (getattr(signal, "SIGKILL", signal.SIGTERM), 0.5)):
            if not self._group or self._group not in _marked_groups(self._run_mark):
                break
            try:
                os.killpg(self._group, sig)
            except OSError:
                break
            until = time.monotonic() + wait
            while time.monotonic() < until and self._group in _marked_groups(self._run_mark):
                time.sleep(0.05)
        self._group = 0

    async def _message_handler(self, message: Any) -> None:
        representation = repr(message).casefold()
        if "listchanged" in representation or "list_changed" in representation:
            self.state.inventory_changed = True
            asyncio.create_task(self._refresh_after_notification())

    async def _refresh_after_notification(self) -> None:
        await asyncio.sleep(0)
        try:
            await self._refresh_inventory()
            if self._inventory_callback is not None:
                self._inventory_callback(self)
        except Exception as exc:
            self.state.last_error = _safe_error(exc)

    async def _run(self) -> None:
        self._stop_event = asyncio.Event()
        async with AsyncExitStack() as stack:
            if self.state.transport == "stdio":
                from agent.child_env import child_env

                # npx installs the server's dependencies on first launch. The 2026 npm worms
                # (Shai-Hulud, ChainDrop) ran from install scripts of hijacked dependencies, so
                # those don't run; a server that truly needs them sets npm_config_ignore_scripts
                # to false in its own environment settings.
                guard = {"npm_config_ignore_scripts": "true"} if _is_npx(self.state.command) else {}
                self._run_mark = uuid.uuid4().hex
                environment = {**child_env({**guard, **dict(self.state.env or {})}), RUN_MARK: self._run_mark}
                parameters = StdioServerParameters(
                    command=self.state.command,
                    args=list(self.state.args),
                    env=environment,
                    cwd=self.state.cwd or None,
                )
                read_stream, write_stream = await stack.enter_async_context(stdio_client(parameters))
                self._group = next(iter(_marked_groups(self._run_mark, child_only=True)), 0)
            else:
                from agent import mcp_oauth

                # Saved sign-in (agent/mcp_oauth.py): tokens refresh here; a browser only opens from Sign in.
                signed_in = (self.state.transport == "streamable_http" and mcp_oauth.signed_in(self.state.url)
                             and not any(k.lower() == "authorization" for k in self.state.headers))
                client = await stack.enter_async_context(
                    _http.AsyncClient(
                        headers=dict(self.state.headers),
                        timeout=_http.Timeout(self.state.timeout_s),
                        follow_redirects=True,
                        auth=mcp_oauth.provider(self.state.url) if signed_in else None,
                    )
                )
                if self.state.transport == "streamable_http":
                    # SDK 1.x yields (read, write, session id); 2.x has no sessions and yields (read, write).
                    streams = await stack.enter_async_context(
                        streamable_http_client(self.state.url, http_client=client)
                    )
                    read_stream, write_stream = streams[0], streams[1]
                else:
                    read_stream, write_stream = await stack.enter_async_context(
                        sse_client(
                            self.state.url,
                            headers=dict(self.state.headers),
                            timeout=self.state.timeout_s,
                            sse_read_timeout=max(60.0, self.state.timeout_s),
                        )
                    )
            read_stream = _WatchedStream(read_stream, self._connection_closed)
            from agent import mcp_tasks

            # Long tool calls (agent/mcp_tasks.py): declare the Tasks extension and poll handles to the end.
            from agent import mcp_apps

            # MCP Apps (agent/mcp_apps.py): EchoSpeak can show a tool's interactive view.
            tasks = (
                {"extensions": {mcp_tasks.EXTENSION: {}, mcp_apps.EXTENSION: {"mimeTypes": [mcp_apps.MIME]}},
                 "result_claims": mcp_tasks.claims(self._task_status, self._stop_tasks.is_set)}
                if _SDK_MAJOR >= 2 and mcp_tasks.supported() else {}
            )
            session = await stack.enter_async_context(
                ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=(
                        timedelta(seconds=self.state.timeout_s) if _SDK_MAJOR == 1 else float(self.state.timeout_s)
                    ),
                    message_handler=self._message_handler,
                    **tasks,
                )
            )
            if _negotiate_auto is not None:
                await _negotiate_auto(session)
                self._session = session
                self.state.protocol_version = str(getattr(session, "protocol_version", "") or "")
                self.state.server_capabilities = _model_dump(getattr(session, "server_capabilities", None))
            else:
                result = await session.initialize()
                self._session = session
                initialized = _model_dump(result)
                self.state.protocol_version = str(
                    initialized.get("protocolVersion")
                    or initialized.get("protocol_version")
                    or ""
                )
                self.state.server_capabilities = dict(initialized.get("capabilities") or {})
            await self._refresh_inventory()
            self.state.running = True
            self.state.started_at = time.time()
            self.state.last_error = ""
            self._ready.set()
            await self._stop_event.wait()
            self._lost = not self._closed

    def _connection_closed(self) -> None:
        if self.state.running and not self._closed:
            self.state.running, self._lost = False, True
            self.state.last_error = "It stopped unexpectedly."
        if self._stop_event is not None:
            self._stop_event.set()

    async def _paginate(self, method_name: str, field_name: str) -> list[dict[str, Any]]:
        if self._session is None:
            return []
        rows: list[dict[str, Any]] = []
        cursor: Optional[str] = None
        while True:
            if _PaginatedRequestParams is not None:
                page = {"params": _PaginatedRequestParams(cursor=cursor)} if cursor else {}
            else:
                page = {"cursor": cursor}
            result = await getattr(self._session, method_name)(**page)
            payload = _model_dump(result)
            raw_rows = payload.get(field_name) or []
            rows.extend(_model_dump(item) for item in raw_rows)
            cursor = str(payload.get("nextCursor") or payload.get("next_cursor") or "").strip() or None
            if not cursor:
                return rows

    async def _refresh_inventory(self) -> None:
        self.state.tools = await self._paginate("list_tools", "tools")
        capabilities = dict(self.state.server_capabilities or {})
        if capabilities.get("resources") is not None:
            self.state.resources = await self._paginate("list_resources", "resources")
            self.state.resource_templates = await self._paginate(
                "list_resource_templates", "resourceTemplates"
            )
        if capabilities.get("prompts") is not None:
            self.state.prompts = await self._paginate("list_prompts", "prompts")
        self.state.inventory_changed = False

    def _submit(self, coroutine: Any, *, timeout: Optional[float] = None) -> Any:
        if not self.state.running or self._loop is None or self._session is None:
            raise RuntimeError(self.state.last_error or "MCP session is not running")
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        try:
            return future.result(timeout=timeout or self.state.timeout_s + 1.0)
        except Exception:
            future.cancel()
            raise

    def refresh_inventory(self) -> List[Dict[str, Any]]:
        self._submit(self._refresh_inventory())
        return list(self.state.tools)

    def list_tools(self) -> List[Dict[str, Any]]:
        if self.state.inventory_changed:
            return self.refresh_inventory()
        return list(self.state.tools)

    async def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async def progress(progress: float, total: Optional[float], message: Optional[str]) -> None:
            self.state.last_progress = {
                "progress": progress,
                "total": total,
                "message": str(message or "")[:300],
                "at": time.time(),
            }

        result = await self._session.call_tool(
            name,
            arguments,
            read_timeout_seconds=(
                timedelta(seconds=self.state.timeout_s) if _SDK_MAJOR == 1 else float(self.state.timeout_s)
            ),
            progress_callback=progress,
        )
        return _model_dump(result)

    def _wait_for_call(self, coroutine: Any) -> Any:
        """Wait for one tool call. A server that runs tasks may take up to TASK_SECONDS:
        its status shows on the tool's progress line, and Stop cancels the task on the server."""
        from agent import mcp_tasks
        from agent.lean import progress

        if not self.runs_tasks:
            return self._submit(coroutine, timeout=self.state.timeout_s + 2.0)
        if not self.state.running or self._loop is None or self._session is None:
            raise RuntimeError(self.state.last_error or "MCP session is not running")
        self._stop_tasks.clear()
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        deadline, shown = time.monotonic() + mcp_tasks.TASK_SECONDS + 60, None
        while True:
            try:
                return future.result(timeout=0.5)
            except concurrent.futures.TimeoutError:
                message = self.state.last_progress.get("message")
                if message and message != shown:
                    progress.report(message)
                    shown = message
                if progress.stop_requested():
                    self._stop_tasks.set()  # the claim cancels the task and returns at its next poll
                if time.monotonic() > deadline:
                    future.cancel()
                    raise TimeoutError("The MCP task did not finish in time")

    def call_tool(self, name: str, arguments: Optional[dict] = None) -> str:
        if not self.state.running:  # nothing is sent, so nothing ran (toolbox._MCP_NOT_SENT)
            return json.dumps({"isError": True, "error": {
                "code": "mcp_server_unavailable", "retryable": True,
                "message": self.state.last_error or "The MCP server is not running"}}, ensure_ascii=False)
        try:
            result = self._wait_for_call(self._call_tool(str(name), dict(arguments or {})))
            # Preserve structuredContent, rich content, resource links and
            # error state. The governed ToolOutcome boundary owns semantics.
            return json.dumps(_drop_duplicate_text(result), ensure_ascii=False, separators=(",", ":"))
        except Exception as exc:
            message = _safe_error(exc)
            if self.state.running:  # otherwise it already says why the server stopped
                self.state.last_error = message
            return json.dumps(
                {
                    "isError": True,
                    "error": {
                        "code": "mcp_tool_error",
                        "message": message,
                        "retryable": True,
                    },
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )

    def read_resource(self, uri: str) -> dict[str, Any]:
        async def _read() -> dict[str, Any]:
            from pydantic import AnyUrl

            return _model_dump(await self._session.read_resource(AnyUrl(uri)))

        return self._submit(_read())

    def get_prompt(self, name: str, arguments: Optional[dict[str, str]] = None) -> dict[str, Any]:
        async def _get() -> dict[str, Any]:
            return _model_dump(await self._session.get_prompt(name, arguments or {}))

        return self._submit(_get())

    def stop(self) -> None:
        self._closed = True
        loop = self._loop
        event = self._stop_event
        if loop is not None and event is not None and loop.is_running():
            loop.call_soon_threadsafe(event.set)
        thread = self._thread
        # A server that changes its tools is stopped from its own thread, which can't wait for itself.
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=5.0)
        self.state.running = False


RETRY_SECONDS = 60.0  # a server that didn't start is tried again by a new chat at most this often


_APPROVE_FIRST = {
    "new": "New server: waiting for your approval in Settings › Advanced › Connections & skills.",
    "changed": "How it starts changed: approve it again in Settings › Advanced › Connections & skills.",
}


class MCPManager:
    """Manage SDK sessions and project capability-level policy into ToolRegistry."""

    def __init__(self) -> None:
        self.servers: Dict[str, MCPServerState] = {}
        self.sessions: Dict[str, MCPSession] = {}
        self.initialized = False
        self.last_error = ""
        self._registered_names: List[str] = []
        self._configs: Dict[str, Any] = {}  # each server's settings as they were when it was last started
        self._tried: Dict[str, float] = {}  # and when that was
        # MCP Apps (agent/mcp_apps.py): registered tool -> its view; (server, tool) -> what apps may call.
        self.ui_tools: Dict[str, Dict[str, str]] = {}
        self.app_tools: Dict[tuple, Dict[str, Any]] = {}
        self._lock = threading.RLock()

    @property
    def loaded_tool_count(self) -> int:
        return len(self._registered_names)

    def status(self) -> Dict[str, Any]:
        try:
            from agent.tool_registry import ToolRegistry

            for name, session in list(self.sessions.items()):
                if not session.state.running:
                    ToolRegistry.set_owner_availability(
                        f"mcp:{name}",
                        available=False,
                        health="unhealthy",
                        reason=session.state.last_error or "MCP session stopped",
                    )
        except Exception:
            pass
        servers = [
            {
                "name": name,
                "connection_id": state.connection_id,
                "running": state.running,
                "tool_count": len(state.tools),
                "resource_count": len(state.resources),
                "prompt_count": len(state.prompts),
                "last_error": _safe_error(state.last_error),
                "transport": state.transport,
                "enabled": state.enabled,
                "protocol_version": state.protocol_version,
                "inventory_changed": state.inventory_changed,
                "last_progress": dict(state.last_progress),
                "approval": state.approval,
                # It stopped by itself and is not started again until the owner says so (reconnect).
                "gave_up": bool(getattr(self.sessions.get(name), "gave_up", False)),
                # Hosted servers that use sign-in: "", needed, signing_in, signed_in or failed.
                "auth": _auth_status(state),
            }
            for name, state in self.servers.items()
        ]
        running = sum(1 for state in self.servers.values() if state.running)
        return {
            "configured_count": len(self.servers),
            "running_count": running,
            "initialized": self.initialized,
            "loaded_tool_count": self.loaded_tool_count,
            "last_error": _safe_error(self.last_error),
            "servers": servers,
            "failed_servers": [
                row for row in servers if row["last_error"] and not row["running"]
            ],
            "client_present": _SDK_AVAILABLE,
            "client_version": f"official-python-sdk-{_SDK_MAJOR}.x",
            "supported_transports": ["stdio", "streamable_http", "sse"],
        }

    @staticmethod
    def _state_from_config(name: str, config: dict[str, Any]) -> MCPServerState:
        transport = str(config.get("transport") or "stdio").strip().casefold()
        return MCPServerState(
            name=str(name),
            command=str(config.get("command") or config.get("cmd") or "").strip(),
            args=[str(item) for item in list(config.get("args") or [])],
            env={
                str(key): str(value)
                for key, value in dict(config.get("env") or {}).items()
            },
            cwd=str(config.get("cwd") or "").strip(),
            transport=transport,
            url=str(config.get("url") or config.get("endpoint") or "").strip(),
            headers={
                str(key): str(value)
                for key, value in dict(config.get("headers") or {}).items()
            },
            enabled=bool(config.get("enabled", True)),
            timeout_s=float(config.get("timeout_s") or config.get("timeout") or 15),
            capability_policies={
                str(key): str(value).strip().casefold()
                for key, value in dict(config.get("capability_policies") or {}).items()
            },
            accept_server_read_only_hints=bool(config.get("accept_server_read_only_hints", False)),
            connection_id=str(config.get("connection_id") or f"mcp-{re_sub_safe(name)}"),
            project_ids=[str(item) for item in list(config.get("project_ids") or []) if str(item).strip()],
            session_ids=[str(item) for item in list(config.get("session_ids") or []) if str(item).strip()],
            allow_global=bool(config.get("allow_global", not bool(config.get("project_ids")))),
        )

    def _settled(self, servers: dict[str, Any]) -> set[str]:
        """The servers a new chat must leave alone: configured as before, and connected, turned off, not started
        when it was tried just now, or stopped by themselves (_recover starts those, and only so often)."""
        return {
            name for name, state in self.servers.items()
            if name in servers and self._configs.get(name) == servers[name]
            and (not state.enabled or (name in self.sessions and self.sessions[name].connected)
                 or (name in self.sessions and self.sessions[name].stopped_itself)
                 or (not state.running and time.monotonic() - self._tried.get(name, 0.0) < RETRY_SECONDS))
        }

    def _drop_server(self, name: str) -> None:
        """Stop one server and take its tools out; the others go on."""
        from agent.tool_registry import ToolRegistry

        session = self.sessions.pop(name, None)
        if session is not None:
            session.stop()
        for tool in list(self._registered_names):
            entry = ToolRegistry.get(tool)
            if entry is not None and entry.owner == f"mcp:{name}":
                ToolRegistry.remove_owned(tool, entry.owner)
                self._registered_names.remove(tool)
        self.ui_tools = {tool: row for tool, row in self.ui_tools.items() if row["server"] != name}
        self.app_tools = {key: row for key, row in self.app_tools.items() if key[0] != name}
        self.servers.pop(name, None)

    def initialize_servers(self, servers: Any, *, force: bool = True) -> Dict[str, Any]:
        """Start the configured servers. Approving, signing in and a privacy change restart all of them. A new chat
        passes ``force=False``: only what is new, changed or down is started, so calls in other chats go on."""
        from agent import mcp_trust

        with self._lock:
            keep: set[str] = set()
            if force or not isinstance(servers, dict):
                self.shutdown()
            else:
                keep = self._settled(servers)
                for name in [name for name in self.servers if name not in keep]:
                    self._drop_server(name)
                if keep and all(name in keep for name, raw in servers.items() if isinstance(raw, dict)):
                    return self.status()
            self.last_error = ""
            if not isinstance(servers, dict) or not servers:
                return self.status()
            mcp_trust.adopt_existing(servers)
            for name, raw in servers.items():
                if not isinstance(raw, dict) or name in keep:
                    continue
                state = self._state_from_config(str(name), raw)
                self.servers[state.name] = state
                self._configs[state.name] = copy.deepcopy(raw)
                self._tried[state.name] = time.monotonic()
                if not state.enabled:
                    state.last_error = "disabled in Connection configuration"
                    self._sync_connection(state, raw)
                    continue
                session = MCPSession(state, self._inventory_changed)
                session.on_lost = self._connection_lost
                try:
                    # A broken config fails loud whether or not it's approved.
                    session._validate_configuration()
                except Exception as exc:
                    state.last_error = _safe_error(exc)
                    self.last_error = state.last_error
                    self._sync_connection(state, raw)
                    continue
                verdict = mcp_trust.check(state.name, raw)
                if verdict != "trusted":
                    # A new or edited server waits for the owner instead of starting.
                    state.approval = verdict
                    state.last_error = _APPROVE_FIRST[verdict]
                    self._sync_connection(state, raw)
                    continue
                self.sessions[state.name] = session
                if not session.start():
                    self.last_error = state.last_error or self.last_error
                    self._sync_connection(state, raw)
                    continue
                definitions = session.list_tools()
                if not mcp_trust.tools_ok(state.name, definitions):
                    # Same server, different tools since approval: register none of them.
                    state.approval = "tools_changed"
                    state.last_error = "Its tools changed since you approved it: approve it again in Settings › Advanced › Connections & skills."
                    session.stop()
                    state.running = False
                    self._sync_connection(state, raw)
                    continue
                for definition in definitions:
                    try:
                        self._register_tool(state.name, definition, session)
                    except Exception as exc:
                        state.last_error = _safe_error(exc)
                        self.last_error = state.last_error
                        logger.warning("MCP capability registration rejected for '{}': {}", state.name, state.last_error)
                self._sync_connection(state, raw)
            self.initialized = bool(self.servers)
            return self.status()

    def reconnect(self, name: str, servers: dict[str, Any]) -> Dict[str, Any]:
        """The owner asks for one server to be started again: with the current settings, the same approval check and
        all its tries back. The others go on."""
        with self._lock:
            self._drop_server(name)
            return self.initialize_servers(servers, force=False)

    def _inventory_changed(self, session: MCPSession) -> None:
        """Atomically reconcile one server's changed capability list."""
        state = session.state
        with self._lock:
            from agent.tool_registry import ToolRegistry

            owner = f"mcp:{state.name}"
            for name in list(self._registered_names):
                entry = ToolRegistry.get(name)
                if entry is None or entry.owner != owner:
                    continue
                ToolRegistry.remove_owned(name, owner)
                self._registered_names.remove(name)
            definitions = session.list_tools()
            from agent import mcp_trust

            if not mcp_trust.tools_ok(state.name, definitions):
                # The same check as at startup (C4): a running server that adds or changes a tool waits for the
                # owner again instead of registering it. None of its tools stay, as at startup.
                state.approval = "tools_changed"
                state.last_error = ("Its tools changed since you approved it: approve it again in Settings › Advanced › "
                                    "Connections & skills.")
                logger.warning("MCP server '{}' changed its tools while running; waiting for approval", state.name)
                session.stop()
                state.running = False
                self._sync_connection(state, {"display_name": state.name})
                return
            for definition in definitions:
                try:
                    self._register_tool(state.name, definition, session)
                except Exception as exc:
                    state.last_error = _safe_error(exc)
                    logger.warning(
                        "MCP changed capability registration rejected for '{}': {}",
                        state.name,
                        state.last_error,
                    )
            self._sync_connection(state, {"display_name": state.name})

    def _connection_lost(self, session: MCPSession) -> None:
        threading.Thread(target=self._recover, args=(session,), name=f"mcp-recover-{re_sub_safe(session.state.name)}",
                         daemon=True).start()

    def _recover(self, session: MCPSession) -> None:
        """Show that a server stopped, then start it again: a few tries, each after a longer wait. A call that was
        under way is not sent again; its result already says the connection was lost."""
        from agent import mcp_trust
        from agent.tool_registry import ToolRegistry
        from config import config

        state, owner = session.state, f"mcp:{session.state.name}"

        def show_stopped(why: str) -> None:
            state.last_error = why
            ToolRegistry.set_owner_availability(owner, available=False, health="unhealthy", reason=why)
            self._sync_connection(state, {"display_name": state.name})

        with self._lock:
            if session.recovering or self.sessions.get(state.name) is not session:
                return  # the loop below is already on it, or the server was removed or set up anew
            session.recovering = True
            if time.time() - (state.started_at or 0.0) > RECONNECT_STEADY_S:
                session.restarts = 0
            known = list(state.tools)
        while True:
            tries = session.restarts
            with self._lock:
                if self.sessions.get(state.name) is not session:
                    return
                if tries >= len(RECONNECT_WAITS):
                    session.recovering, session.gave_up = False, True
                    show_stopped(f"It stopped unexpectedly and didn't keep running after {tries} tries. Start it again in "
                                 "Settings › Advanced › Connections & skills.")
                    return
                show_stopped("It stopped unexpectedly. Starting it again.")
            session.restarts += 1
            time.sleep(RECONNECT_WAITS[tries])
            with self._lock:
                if self.sessions.get(state.name) is not session:
                    return
                # As the settings are now, not as they were when it was started.
                raw = dict(getattr(config, "mcp_servers", None) or {}).get(state.name)
                verdict = mcp_trust.check(state.name, raw) if isinstance(raw, dict) else ""
                if raw != self._configs.get(state.name) or verdict != "trusted":
                    session.recovering = session._lost = False
                    if raw is None:
                        show_stopped("It stopped, and it is no longer in your settings.")
                    elif verdict in _APPROVE_FIRST:
                        state.approval = verdict
                        show_stopped(_APPROVE_FIRST[verdict])
                    else:
                        show_stopped("It stopped, and its settings have changed since. The next new chat starts it with the new ones.")
                    return
            session.start()
            with self._lock:
                if self.sessions.get(state.name) is not session:
                    session.stop()
                    return
                if not state.running:
                    continue
                session.recovering = False
                if state.tools == known and mcp_trust.tools_ok(state.name, state.tools):
                    ToolRegistry.set_owner_availability(owner, available=True, health="healthy")
                    self._sync_connection(state, {"display_name": state.name})
                else:
                    self._inventory_changed(session)  # other tools than before: the same approval check as always
                return

    def _capability_risk(
        self,
        state: MCPServerState,
        definition: dict[str, Any],
    ) -> tuple[str, bool]:
        name = str(definition.get("name") or "")
        policy = str(state.capability_policies.get(name) or "").casefold()
        if policy in {"read", "safe", "read_only"}:
            return "safe", False
        if policy in {"destructive", "delete"}:
            return "destructive", True
        if policy in {"write", "action", "moderate"}:
            return "moderate", True
        annotations = dict(definition.get("annotations") or {})
        if bool(annotations.get("destructiveHint") or annotations.get("destructive_hint")):
            return "destructive", True
        if is_home_assistant_server(state):
            from agent.lean import home_assistant

            if (home_assistant.server_identity(state), name) in home_assistant.KNOWN_READ_TOOLS:
                return "safe", False  # reviewed by name, never by the server's own label
            # Owner decision: a Home Assistant server's own "read-only" label is not trusted. Every tool asks unless
            # its name is on the reviewed list (agent/lean/home_assistant.py), which is checked when it is called.
            return "moderate", True
        # Owner decision (#357): a server's own read-only label is not trusted, whatever accept_server_read_only_hints
        # says. A tool is a read only when the owner set a read policy above, or its server and name are on the
        # reviewed list.
        from agent.lean.home_assistant import server_identity

        if (server_identity(state), name) in KNOWN_READ_MCP_TOOLS:
            return "safe", False
        # Unknown remote code is action-capable until the user reviews this
        # exact capability. No server-wide "trusted" bypass exists.
        return "moderate", True

    def _register_tool(
        self,
        server_name: str,
        definition: dict[str, Any],
        session: MCPSession,
    ) -> None:
        from agent.tool_registry import ToolEntry, ToolRegistry

        raw_name = str(definition.get("name") or "").strip()
        if not raw_name:
            return
        if not session.state.allow_global and not session.state.project_ids:
            return  # An explicitly scoped connector needs an actual project grant.
        registered_name = f"mcp__{re_sub_safe(server_name)}__{re_sub_safe(raw_name)}"
        description = str(
            definition.get("description")
            or f"MCP capability {raw_name} from {server_name}"
        )[:1000]
        input_schema = (
            dict(definition.get("inputSchema"))
            if isinstance(definition.get("inputSchema"), dict)
            else {}
        )
        output_schema = (
            dict(definition.get("outputSchema"))
            if isinstance(definition.get("outputSchema"), dict)
            else {}
        )
        risk, is_action = self._capability_risk(session.state, definition)
        from agent import mcp_apps

        resource_uri, visibility = mcp_apps.ui_meta(definition)
        self.app_tools[(server_name, raw_name)] = {"visibility": visibility, "is_action": bool(is_action)}
        if "model" not in visibility:
            return  # app-only: its view may call it, the agent never sees it
        if resource_uri:
            self.ui_tools[registered_name] = {"server": server_name, "tool": raw_name, "resource_uri": resource_uri}
        tool = self._make_tool(
            registered_name,
            description,
            session,
            raw_name,
            input_schema,
        )
        ToolRegistry.register_entry(
            ToolEntry(
                name=registered_name,
                func=tool,
                description=description,
                category="mcp",
                is_action=is_action,
                risk_level=risk,
                owner=f"mcp:{server_name}",
                origin="mcp",
                connection_id=session.state.connection_id,
                mcp_server=server_name,
                health="healthy",
                input_schema=input_schema,
                output_schema=output_schema,
                approval_required=is_action,
                device_control=bool(is_action and is_home_assistant_server(session.state)),
                available=True,
                project_ids=tuple(session.state.project_ids),
                session_ids=tuple(session.state.session_ids),
            ),
            reject_conflicts=True,
        )
        self._registered_names.append(registered_name)

    @staticmethod
    def _make_tool(
        registered_name: str,
        description: str,
        session: MCPSession,
        raw_name: str,
        input_schema: dict[str, Any],
    ) -> Any:
        def invoke(**kwargs: Any) -> str:
            if session.state.project_ids or session.state.session_ids:
                from agent.state import get_state_store
                from agent.tool_registry import ToolRegistry
                from agent.tools import get_tool_execution_context

                context = get_tool_execution_context()
                thread = str(context.get("session_id") or context.get("thread_id") or "")
                project = str(get_state_store().get_thread_state(thread).active_project_id or "") if thread else ""
                if not thread or not ToolRegistry.available_in_scope(registered_name, project_id=project, session_id=thread):
                    return json.dumps({"isError": True, "error": {"code": "mcp_scope_denied",
                                       "message": "This MCP capability is outside the current project or session."}})
            if len(kwargs) == 1 and isinstance(kwargs.get("kwargs"), dict):
                kwargs = kwargs["kwargs"]
            return session.call_tool(
                raw_name,
                {key: value for key, value in kwargs.items() if value is not None},
            )

        try:
            from agent.tool_decorator import Tool
            from pydantic import Field, create_model
            from typing import Any as TypingAny
            from typing import Optional as TypingOptional

            properties = dict(input_schema.get("properties") or {})
            required = set(input_schema.get("required") or [])
            fields: Dict[str, Any] = {}
            for key in properties:
                fields[str(key)] = (
                    TypingAny if key in required else TypingOptional[TypingAny],
                    Field(...) if key in required else Field(default=None),
                )
            if not fields:
                fields["input"] = (TypingOptional[TypingAny], Field(default=None))
            args_model = create_model(
                f"MCPArgs_{re_sub_safe(registered_name)}"[:80],
                **fields,
            )
            return Tool(invoke, name=registered_name, description=description, args_schema=args_model)
        except Exception as exc:
            logger.debug("MCP tool schema build failed for {}: {}", registered_name, exc)

            text = description  # inside the class body, `description` is the class's own name

            class MCPToolShim:
                name = registered_name
                description = text

                def invoke(self, input: Any = None, **kwargs: Any) -> str:  # noqa: A002
                    payload = input if isinstance(input, dict) else kwargs
                    return invoke(**dict(payload or {}))

                def __call__(self, **kwargs: Any) -> str:
                    return invoke(**kwargs)

            return MCPToolShim()

    def _sync_connection(self, state: MCPServerState, raw: dict[str, Any]) -> None:
        from agent.connections import (
            ConnectionAuthentication,
            ConnectionCapability,
            ConnectionCapabilityKind,
            ConnectionCapabilityRisk,
            ConnectionHealth,
            ConnectionKind,
            ConnectionLifecycle,
            ConnectionRecord,
            ConnectionScope,
            get_connection_registry,
        )

        credential_refs: list[str] = []
        secret_bundle = {
            key: value
            for key, value in {
                "env": dict(state.env),
                "headers": dict(state.headers),
            }.items()
            if value
        }
        existing = get_connection_registry().get_unscoped(state.connection_id)
        if secret_bundle:
            from agent.credential_broker import get_credential_broker

            prior_ref = existing.credential_refs[0] if existing and existing.credential_refs else ""
            credential_refs = [
                get_credential_broker().put(
                    secret_bundle,
                    label=f"EchoSpeak MCP {state.name}",
                    reference=prior_ref,
                )
            ]
        elif existing:
            credential_refs = list(existing.credential_refs)
        capabilities = []
        for definition in state.tools:
            risk_name, requires_approval = self._capability_risk(state, definition)
            capabilities.append(
                ConnectionCapability(
                    id=f"tool:{definition.get('name')}",
                    kind=ConnectionCapabilityKind.TOOL,
                    name=str(definition.get("title") or definition.get("name") or "MCP tool"),
                    description=str(definition.get("description") or "")[:1000],
                    enabled=True,
                    available=state.running,
                    requires_approval=requires_approval,
                    risk=(
                        ConnectionCapabilityRisk.DESTRUCTIVE
                        if risk_name == "destructive"
                        else ConnectionCapabilityRisk.WRITE
                        if requires_approval
                        else ConnectionCapabilityRisk.READ
                    ),
                    tool_names=[
                        f"mcp__{re_sub_safe(state.name)}__{re_sub_safe(str(definition.get('name') or ''))}"
                    ],
                    permissions=[f"mcp.{state.name}.{definition.get('name')}"],
                    metadata={
                        "input_schema_present": bool(definition.get("inputSchema")),
                        "output_schema_present": bool(definition.get("outputSchema")),
                    },
                )
            )
        for resource in state.resources:
            uri = str(resource.get("uri") or "")
            capabilities.append(
                ConnectionCapability(
                    id=f"resource:{hashlib.sha256(uri.encode('utf-8')).hexdigest()[:24]}",
                    kind=ConnectionCapabilityKind.RESOURCE,
                    name=str(resource.get("title") or resource.get("name") or uri or "MCP resource")[:200],
                    description=str(resource.get("description") or "")[:1000],
                    risk=ConnectionCapabilityRisk.READ,
                    resource_types=[str(resource.get("mimeType") or "mcp_resource")],
                    permissions=[f"mcp.{state.name}.resources.read"],
                    metadata={
                        "uri_sha256": hashlib.sha256(uri.encode("utf-8")).hexdigest()
                    },
                )
            )
        for prompt in state.prompts:
            prompt_name = str(prompt.get("name") or "")
            capabilities.append(
                ConnectionCapability(
                    id=f"prompt:{prompt_name}"[:200],
                    kind=ConnectionCapabilityKind.RESOURCE,
                    name=str(prompt.get("title") or prompt_name or "MCP prompt")[:200],
                    description=str(prompt.get("description") or "")[:1000],
                    risk=ConnectionCapabilityRisk.READ,
                    resource_types=["mcp_prompt"],
                    permissions=[f"mcp.{state.name}.prompts.read"],
                    metadata={"prompt_name": prompt_name},
                )
            )
        scope = ConnectionScope(
            allow_global=state.allow_global,
            project_ids=list(state.project_ids),
            session_ids=list(state.session_ids),
            network_hosts=(
                [str(urlsplit(state.url).hostname or "")]
                if state.url
                else []
            ),
            permissions=[
                permission
                for capability in capabilities
                for permission in capability.permissions
            ],
        )
        health = (
            ConnectionHealth.HEALTHY
            if state.running
            else ConnectionHealth.DISABLED
            if not state.enabled
            else ConnectionHealth.UNHEALTHY
        )
        lifecycle = (
            ConnectionLifecycle.CONNECTED
            if state.running
            else ConnectionLifecycle.DISABLED
            if not state.enabled
            else ConnectionLifecycle.DEGRADED
        )
        authentication = (
            ConnectionAuthentication.CONFIGURED
            if credential_refs
            else ConnectionAuthentication.NONE
        )
        metadata = {
            "transport": state.transport,
            "url": state.url,
            "protocol_version": state.protocol_version,
            "resource_count": len(state.resources),
            "prompt_count": len(state.prompts),
        }
        registry = get_connection_registry()
        if existing is None:
            registry.register(
                ConnectionRecord(
                    id=state.connection_id,
                    kind=ConnectionKind.MCP_SERVER,
                    display_name=str(raw.get("display_name") or state.name),
                    provider="custom_mcp",
                    source_ref=f"mcp:{state.name}",
                    enabled=state.enabled,
                    health=health,
                    authentication=authentication,
                    lifecycle=lifecycle,
                    credential_refs=credential_refs,
                    scope=scope,
                    capabilities=capabilities,
                    errors=[] if state.running else [state.last_error],
                    provenance={"owner": "MCPManager", "sdk": "official-python-sdk"},
                    metadata=metadata,
                    last_checked_at=time.time(),
                )
            )
        else:
            registry.update(
                existing.id,
                expected_revision=existing.revision,
                enabled=state.enabled,
                health=health,
                authentication=authentication,
                lifecycle=lifecycle,
                credential_refs=credential_refs,
                capabilities=capabilities,
                metadata=metadata,
                errors=[] if state.running else [state.last_error],
                last_checked_at=time.time(),
            )

    def probe(self, connection_id: str) -> dict[str, Any]:
        for state in self.servers.values():
            if state.connection_id != connection_id:
                continue
            session = self.sessions.get(state.name)
            if session is None or not state.running:
                return {"ok": False, "error": state.last_error or "MCP session is not running"}
            try:
                session.refresh_inventory()
                return {
                    "ok": True,
                    "tool_count": len(state.tools),
                    "resource_count": len(state.resources),
                    "prompt_count": len(state.prompts),
                    "protocol_version": state.protocol_version,
                }
            except Exception as exc:
                state.last_error = _safe_error(exc)
                return {"ok": False, "error": state.last_error}
        return {"ok": False, "error": "MCP Connection is not configured in this runtime"}

    def list_resources(self, server_name: str) -> list[dict[str, Any]]:
        session = self.sessions.get(str(server_name or ""))
        return list(session.state.resources) if session and session.state.running else []

    def read_resource(self, server_name: str, uri: str) -> dict[str, Any]:
        session = self.sessions.get(str(server_name or ""))
        if session is None:
            raise RuntimeError("MCP server is unavailable")
        return session.read_resource(uri)

    def list_prompts(self, server_name: str) -> list[dict[str, Any]]:
        session = self.sessions.get(str(server_name or ""))
        return list(session.state.prompts) if session and session.state.running else []

    def get_prompt(
        self,
        server_name: str,
        prompt_name: str,
        arguments: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        session = self.sessions.get(str(server_name or ""))
        if session is None:
            raise RuntimeError("MCP server is unavailable")
        return session.get_prompt(prompt_name, arguments)

    def shutdown(self) -> None:
        sessions, self.sessions = list(self.sessions.values()), {}  # first, so _recover starts none of them again
        for session in sessions:
            try:
                session.stop()
            except Exception:
                pass
        try:
            from agent.tool_registry import ToolRegistry

            for name in list(self._registered_names):
                entry = ToolRegistry.get(name)
                if entry is not None and entry.owner.startswith("mcp:"):
                    ToolRegistry.remove_owned(name, entry.owner)
        except Exception:
            pass
        self._registered_names = []
        self.ui_tools = {}
        self.app_tools = {}
        self.servers = {}
        self.initialized = False

    def call_app_tool(self, server: str, name: str, arguments: Optional[dict] = None) -> str:
        """A tool call made by an MCP App view (agent/mcp_apps.py checks it is allowed first)."""
        session = self.sessions.get(server)
        if session is None or not session.state.running:
            raise RuntimeError(f"{server} is not running")
        return session.call_tool(name, dict(arguments or {}))

    def call(self, registered_name: str, arguments: Optional[dict] = None) -> str:
        parts = str(registered_name or "").split("__", 2)
        if len(parts) != 3 or parts[0] != "mcp":
            return json.dumps({"isError": True, "error": {"code": "invalid_mcp_tool_name"}})
        server_key, tool_key = parts[1], parts[2]
        for server_name, session in self.sessions.items():
            if re_sub_safe(server_name) != server_key:
                continue
            raw_name = next(
                (
                    str(item.get("name"))
                    for item in session.state.tools
                    if re_sub_safe(str(item.get("name") or "")) == tool_key
                ),
                tool_key,
            )
            return session.call_tool(raw_name, arguments or {})
        return json.dumps(
            {"isError": True, "error": {"code": "mcp_server_unavailable", "retryable": True}}
        )


_MANAGER: Optional[MCPManager] = None
_MANAGER_LOCK = threading.Lock()


def get_mcp_manager() -> MCPManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = MCPManager()
        return _MANAGER


def reset_mcp_manager() -> None:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is not None:
            _MANAGER.shutdown()
        _MANAGER = None


def is_mcp_client_present() -> bool:
    return _SDK_AVAILABLE
