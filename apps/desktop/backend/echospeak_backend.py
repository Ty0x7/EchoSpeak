"""Packaged EchoSpeak API sidecar entrypoint.

The desktop host is authoritative for port, data directory, authentication key,
and process lifetime. This entrypoint refuses to weaken those constraints.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys
import threading
import time


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="EchoSpeak desktop backend")
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--parent-pid", required=True, type=int)
    return parser


def _validate_desktop_contract(args: argparse.Namespace) -> tuple[Path, Path]:
    if args.host != "127.0.0.1":
        raise SystemExit("Desktop backend only accepts the 127.0.0.1 loopback host")
    if not 1 <= args.port <= 65535:
        raise SystemExit("Desktop backend port is outside the valid range")
    if args.parent_pid <= 0:
        raise SystemExit("Desktop backend requires a valid desktop parent PID")
    session_key = os.getenv("API_AUTH_KEY", "").strip()
    if os.getenv("API_AUTH_ENABLED", "").lower() != "true" or not session_key:
        raise SystemExit("Desktop backend requires a per-launch API authentication key")
    if os.getenv("API_AUTH_LOCALHOST_BYPASS", "").lower() != "false":
        raise SystemExit("Desktop backend requires localhost authentication")
    data_value = os.getenv("ECHOSPEAK_DATA_DIR", "").strip()
    if not data_value:
        raise SystemExit("Desktop backend requires an application data directory")
    data_dir = Path(data_value).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    logs_value = os.getenv("ECHOSPEAK_LOGS_DIR", "").strip()
    if not logs_value:
        raise SystemExit("Desktop backend requires an application log directory")
    logs_dir = Path(logs_value).expanduser().resolve()
    logs_dir.mkdir(parents=True, exist_ok=True)
    return data_dir, logs_dir


def _seed_mutable_defaults(data_dir: Path) -> None:
    """Copy packaged defaults once; all later edits belong to app data."""
    bundled_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2] / "backend"))
    source_soul = bundled_root / "SOUL.md"
    target_soul = data_dir / "SOUL.md"
    if not target_soul.exists() and source_soul.is_file():
        shutil.copyfile(source_soul, target_soul)
    os.environ["SOUL_PATH"] = str(target_soul)
    # Surface packaged identity in logs so stale AppData installs are obvious.
    if not os.environ.get("ECHOSPEAK_BUILD_ID"):
        from version import APP_VERSION

        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        os.environ["ECHOSPEAK_BUILD_ID"] = f"desktop-sidecar-{APP_VERSION}+{stamp}"


def _watch_windows_parent(parent_pid: int) -> None:
    import ctypes

    synchronize = 0x00100000
    infinite = 0xFFFFFFFF
    handle = ctypes.windll.kernel32.OpenProcess(synchronize, False, parent_pid)
    if not handle:
        os._exit(0)
    try:
        ctypes.windll.kernel32.WaitForSingleObject(handle, infinite)
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)
    os._exit(0)


def _watch_posix_parent(parent_pid: int) -> None:
    while True:
        try:
            os.kill(parent_pid, 0)
        except OSError:
            os._exit(0)
        time.sleep(1.0)


def _start_parent_watchdog(parent_pid: int, name: str) -> None:
    target = _watch_windows_parent if os.name == "nt" else _watch_posix_parent
    threading.Thread(target=target, args=(parent_pid,), name=name, daemon=True).start()


def _hide_child_consoles() -> None:
    """The backend runs without a console window. On Windows, any console
    program it starts (git, PowerShell, docker, ffprobe…) would otherwise pop
    its own window, so default every child to CREATE_NO_WINDOW."""
    if os.name != "nt":
        return
    import subprocess

    create_no_window = 0x08000000
    original_init = subprocess.Popen.__init__

    def init(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = create_no_window
        original_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = init  # type: ignore[method-assign]


def _start_file_log(logs_dir: Path) -> None:
    """Rotating backend log that exists no matter how the process was started."""
    try:
        from loguru import logger

        logger.add(
            str(logs_dir / "backend.log"),
            rotation="10 MB",
            retention=5,
            encoding="utf-8",
            enqueue=True,
            level="INFO",
        )
    except Exception:
        pass
    # Without a console, stray print()/tracebacks would be lost; keep them.
    if sys.stdout is None or sys.stderr is None:
        stream = open(logs_dir / "backend-console.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream


def _self_check() -> int:
    """Build-time smoke test: the bundle must contain the server and agent."""
    backend_root = Path(__file__).resolve().parents[2] / "backend"
    if backend_root.exists() and str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))
    from agent.vector_store import VectorStore  # noqa: F401  (memory and document search)
    import faiss  # noqa: F401  (converts indexes from 11.7 and earlier; fails the build if missing)
    import api.server  # noqa: F401
    import agent.lean.runtime  # noqa: F401
    import faster_whisper  # noqa: F401  (local speech; fails the build if not bundled)
    import onnxruntime  # noqa: F401  (local embeddings for memory and documents)
    import tokenizers  # noqa: F401
    from agent.embeddings import OnnxEmbeddings  # noqa: F401
    # Web search and page reading. PyInstaller skips a missing package without
    # failing, and a build from the wrong Python once shipped without these.
    from ddgs import DDGS  # noqa: F401
    import primp  # noqa: F401
    import lxml.html  # noqa: F401
    from trafilatura import extract  # noqa: F401
    # Bundled skills ship as data, so their libraries are only bundled by name (review R6).
    from googleapiclient.discovery import build  # noqa: F401  (Calendar)
    from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: F401
    from google.oauth2.credentials import Credentials  # noqa: F401
    from google.auth.transport.requests import Request  # noqa: F401
    from github import Github  # noqa: F401
    from notion_client import Client  # noqa: F401
    import googleapiclient
    if not (Path(googleapiclient.__file__).parent / "discovery_cache" / "documents" / "calendar.v3.json").exists():
        raise RuntimeError("Calendar's Google discovery document is not bundled")
    print(f"echospeak-backend self-check ok (version {api.server.app.version})")
    return 0


def main(argv: list[str] | None = None) -> int:
    if (argv if argv is not None else sys.argv[1:]) == ["--control-mcp"]:
        # A stdio-only client bridge; it does not start or weaken the desktop API.
        backend_root = Path(__file__).resolve().parents[2] / "backend"
        if backend_root.exists() and str(backend_root) not in sys.path:
            sys.path.insert(0, str(backend_root))
        from agent.control_mcp import server
        server().run(transport="stdio")
        return 0
    if (argv if argv is not None else sys.argv[1:]) == ["--self-check"]:
        return _self_check()
    # Windows packaged logs often default to a legacy code page; force UTF-8
    # so pipeline markers and tool names are not replaced with U+FFFD.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    args = _parser().parse_args(argv)
    data_dir, logs_dir = _validate_desktop_contract(args)
    _hide_child_consoles()
    _start_file_log(logs_dir)
    os.environ["ECHOSPEAK_RUNTIME_KIND"] = "desktop"
    os.environ["API_HOST"] = "127.0.0.1"
    os.environ["API_PORT"] = str(args.port)
    os.environ["API_AUTH_ENABLED"] = "true"
    os.environ["API_AUTH_LOCALHOST_BYPASS"] = "false"
    os.environ["API_TRUST_PROXY_HEADERS"] = "false"
    os.environ["ECHOSPEAK_LOGS_DIR"] = str(logs_dir)
    _seed_mutable_defaults(data_dir)
    os.chdir(data_dir)
    _start_parent_watchdog(args.parent_pid, "desktop-parent-watchdog")
    # PyInstaller one-file mode runs Python in a worker below a bootloader.
    # Watching both owners prevents an early bootloader crash from leaving a
    # worker that has not yet opened its authenticated admin endpoint.
    bootloader_pid = os.getppid()
    if bootloader_pid > 0 and bootloader_pid != args.parent_pid:
        _start_parent_watchdog(bootloader_pid, "desktop-bootloader-watchdog")

    # PyInstaller resolves these modules from the Analysis pathex. Source runs
    # resolve them from apps/backend for packaging diagnostics.
    backend_root = Path(__file__).resolve().parents[2] / "backend"
    if backend_root.exists() and str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))
    from api.server import start_server

    start_server(host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--sandbox-close-fds"]:
        # A chat's sandbox network: close the two namespace descriptors nsenter used, then run bwrap
        # (agent/lean/linux_sandbox.py _fd_closer; issue #426). Nothing else is imported first.
        for fd in sys.argv[2:4]:
            os.close(int(fd))
        os.execvp(sys.argv[4], sys.argv[4:])
    elif sys.argv[1:2] == ["--sandbox-port-helper"]:
        # The chat network's port helper (agent/lean/terminal.py _HELPER), run inside that network by nsenter.
        backend_root = Path(__file__).resolve().parents[2] / "backend"  # source runs; PyInstaller bundles it
        if backend_root.exists() and str(backend_root) not in sys.path:
            sys.path.insert(0, str(backend_root))
        from agent.lean.terminal import _HELPER
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        exec(compile(_HELPER, "<sandbox-port-helper>", "exec"), {"__name__": "__main__"})
    elif sys.argv[1:] == ["--workbench-worker"]:
        from agent.workbench_worker import main as workbench_worker
        workbench_worker()
    elif sys.argv[1:2] == ["--workbench-shell"]:
        from agent.workbench_worker import exec_posix_shell
        exec_posix_shell(sys.argv[2:])
    elif sys.argv[1:] == ["--code-claude-hook"]:
        from agent.code_claude_hook import main as claude_hook
        raise SystemExit(claude_hook())
    else:
        raise SystemExit(main())
