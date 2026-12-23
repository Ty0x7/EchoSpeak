"""
Tools module for Echo Speak.
Provides custom tools for web search, screen analysis, and other utilities.
"""

from agent.atomic_replace import replace as atomic_replace
import errno
import os
import sys
import base64
import json
import subprocess
import shutil
import platform
import math
import re
import time
import hashlib
import uuid
from contextvars import ContextVar, Token
from datetime import datetime
from typing import Optional, Dict, Any, Literal
from pathlib import Path
from loguru import logger
from pydantic import BaseModel, Field, AliasChoices

from agent.atomic_replace import create_beside
from agent.tool_decorator import tool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import config, ModelProvider, DATA_DIR


_tool_execution_context: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
    "echospeak_tool_execution_context",
    default=None,
)


def bind_tool_execution_context(context: Dict[str, Any]) -> Token:
    """Bind one request's authority and filesystem scope to tool execution."""
    payload = dict(context or {})
    payload["allowed_tool_names"] = list(dict.fromkeys(payload.get("allowed_tool_names") or []))
    payload["permissions"] = dict(payload.get("permissions") or {})
    payload["enforce_tools"] = True
    payload["strict_scope"] = True
    return _tool_execution_context.set(payload)


def update_tool_execution_context(**updates: Any) -> Dict[str, Any]:
    payload = dict(_tool_execution_context.get() or {})
    payload.update(updates)
    _tool_execution_context.set(payload)
    return dict(payload)


def reset_tool_execution_context(token: Optional[Token]) -> None:
    if token is not None:
        _tool_execution_context.reset(token)


def get_tool_execution_context() -> Dict[str, Any]:
    return dict(_tool_execution_context.get() or {})


def _tool_scope_denial(tool_name: str) -> str:
    context = _tool_execution_context.get() or {}
    if not context or not context.get("enforce_tools"):
        return f"Tool '{tool_name}' is blocked outside a bound thread execution context."
    allowed = {str(name) for name in (context.get("allowed_tool_names") or []) if str(name)}
    if str(tool_name or "") not in allowed:
        thread_id = str(context.get("thread_id") or "default")
        return f"Tool '{tool_name}' is not allowed by thread context '{thread_id}'."
    return ""


def _ensure_playwright_browsers() -> bool:
    """Ensure Playwright browsers are installed. Returns True if browsers are available."""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            # Check if chromium executable exists
            exec_path = p.chromium.executable_path
            if exec_path and Path(exec_path).exists():
                return True
    except Exception:
        pass
    
    # Try to install browsers
    logger.info("Playwright browsers missing, attempting auto-install...")
    try:
        venv_python = Path(__file__).parent.parent / ".venv" / "bin" / "python"
        if venv_python.exists():
            result = subprocess.run([str(venv_python), "-m", "playwright", "install", "chromium"], 
                                    capture_output=True, timeout=300)
        else:
            result = subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"],
                                    capture_output=True, timeout=300)
        if result.returncode == 0:
            logger.info("Playwright browsers installed successfully")
            return True
    except Exception as e:
        logger.warning(f"Failed to auto-install Playwright browsers: {e}")
    return False


def _with_playwright_retry(func, *args, **kwargs):
    """Execute a Playwright function with auto-retry if browsers are missing."""
    try:
        return func(*args, **kwargs)
    except Exception as e:
        error_msg = str(e)
        if "Executable doesn't exist" in error_msg or "playwright install" in error_msg:
            logger.info("Playwright browser missing, attempting auto-install and retry...")
            if _ensure_playwright_browsers():
                # Retry after installing
                try:
                    return func(*args, **kwargs)
                except Exception as retry_e:
                    return f"Playwright error after retry: {retry_e}"
            else:
                return f"Playwright browsers not available. Run: playwright install chromium"
        raise

try:
    from io_module.vision import capture_screen, perform_ocr
    VISION_AVAILABLE = True
except ImportError:
    VISION_AVAILABLE = False
    logger.warning("Vision module not available")


try:
    import cv2
    import numpy as np
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False
    logger.warning("OpenCV not available")


def _desktop_automation_enabled() -> bool:
    return bool(
        os.name == "nt"
        and getattr(config, "enable_system_actions", False)
        and getattr(config, "allow_desktop_automation", False)
    )


def _require_desktop_automation() -> Optional[str]:
    if os.name != "nt":
        return "Desktop automation is only supported on Windows."
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_desktop_automation", False):
        return "System actions are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_DESKTOP_AUTOMATION=true, then restart the API."
    return None


def _safe_rect_str(rect: object) -> str:
    try:
        left = getattr(rect, "left", None)
        top = getattr(rect, "top", None)
        right = getattr(rect, "right", None)
        bottom = getattr(rect, "bottom", None)
        return f"({left},{top})-({right},{bottom})"
    except Exception:
        return ""


def _rect_center(rect: object) -> tuple[int, int]:
    try:
        left = int(getattr(rect, "left", 0) or 0)
        top = int(getattr(rect, "top", 0) or 0)
        right = int(getattr(rect, "right", 0) or 0)
        bottom = int(getattr(rect, "bottom", 0) or 0)
        return int((left + right) / 2), int((top + bottom) / 2)
    except Exception:
        return 0, 0


def _get_desktop_backend():
    try:
        from pywinauto import Desktop  # type: ignore

        return Desktop
    except Exception:
        return None


def _file_tool_root() -> Path:
    configured = str(getattr(config, "file_tool_root", "") or "").strip()
    if configured:
        root = Path(configured).expanduser()
    else:
        root = Path(__file__).resolve().parents[3]
    try:
        return root.resolve()
    except Exception:
        return Path(".").resolve()


def _file_tool_extra_roots() -> list[Path]:
    roots: list[Path] = []
    raw = getattr(config, "file_tool_extra_roots", []) or []
    if isinstance(raw, str):
        raw = raw.replace("\n", ";").replace(",", ";").split(";")
    for item in raw:
        try:
            val = str(item or "").strip()
            if not val:
                continue
            p = Path(val).expanduser().resolve()
            if p not in roots:
                roots.append(p)
        except Exception:
            continue
    return roots


def _file_read_grants() -> list[Path]:
    """Folders the owner allowed this call to read (agent/lean/file_access.py): read-only, never for writes."""
    context = _tool_execution_context.get() or {}
    out: list[Path] = []
    for raw in context.get("read_roots") or []:
        try:
            path = Path(str(raw)).expanduser().resolve()
        except Exception:
            continue
        if path not in out:
            out.append(path)
    return out


def _file_tool_roots() -> list[Path]:
    context = _tool_execution_context.get() or {}
    if context.get("strict_scope"):
        scoped = str(context.get("project_root") or context.get("workspace_root") or "").strip()
        if scoped:
            try:
                return [Path(scoped).expanduser().resolve()]
            except Exception:
                return []
        # FILE_TOOL_ROOT is an authority ceiling, not an implicitly attached
        # Project. A Session without an explicit root has no filesystem scope.
        return []
    roots = [_file_tool_root()]
    # Always allow user Desktop (common coding destination)
    try:
        desk = _desktop_root()
        if desk not in roots:
            roots.append(desk)
    except Exception:
        pass
    for root in _file_tool_extra_roots():
        if root not in roots:
            roots.append(root)
    # Active coding project (may be under Desktop or a discovered path)
    try:
        active_project_root = get_active_project_root()
        if active_project_root is not None:
            ap = active_project_root.resolve()
            # The project folder only: its parent could be the whole user folder (.ssh, AppData).
            if ap not in roots:
                roots.append(ap)
    except Exception:
        pass
    return roots


def _folder_kind(path: Path) -> str:
    """install | project | workspace | folder: what a folder is to the user."""
    from config import app_install_dir

    try:
        resolved = path.resolve()
    except Exception:
        resolved = path
    install = app_install_dir()
    if install is not None and (resolved == install or install in resolved.parents):
        return "install"
    context = _tool_execution_context.get() or {}
    scoped = str(context.get("project_root") or "").strip()
    try:
        active = get_active_project_root()
    except Exception:
        active = None
    for root in [scoped, active]:
        try:
            if root and resolved == Path(root).resolve():
                return "project"
        except Exception:
            pass
    if resolved == _file_tool_root():
        return "workspace"
    return "folder"


def _desktop_root() -> Path:
    return (Path.home() / "Desktop").expanduser().resolve()


# Active coding project root — relative paths like "index.html" resolve here
# instead of the EchoSpeak repo (live bug: white-screen write to EchoSpeak/index.html).
def set_active_project_root(path: Optional[str]) -> None:
    """Set a request-local project root without mutating process-wide scope.

    Never opens legacy broad roots (strict_scope=False) when a real thread is bound.
    Unbound pins only set project_root and keep enforcement defaults from the active context.
    """
    raw = str(path or "").strip()
    context = dict(_tool_execution_context.get() or {})
    if not raw:
        context["project_root"] = ""
        _tool_execution_context.set(context)
        return
    try:
        p = _candidate_file_path(raw, _file_tool_root()).resolve()
        context["project_root"] = str(p)
    except Exception:
        try:
            context["project_root"] = str(Path(raw).expanduser().resolve())
        except Exception:
            context["project_root"] = ""
    # Do not disable strict_scope / enforce_tools — that reopened Desktop/parent roots.
    if not context.get("thread_id"):
        context["thread_id"] = str(context.get("session_id") or "default")
    if "strict_scope" not in context:
        context["strict_scope"] = True
    if "enforce_tools" not in context:
        context["enforce_tools"] = True
    _tool_execution_context.set(context)


def get_active_project_root() -> Optional[Path]:
    raw = str((_tool_execution_context.get() or {}).get("project_root") or "").strip()
    if not raw:
        return None
    try:
        return Path(raw).expanduser().resolve()
    except Exception:
        return None


def _candidate_file_path(path: str, root: Path) -> Path:
    raw = str(path or "").strip().strip("\"'")
    low = raw.replace("\\", "/").lower()
    if low in {"desktop", "~/desktop", "%userprofile%/desktop"}:
        return _desktop_root()
    for prefix in ("desktop/", "~/desktop/", "%userprofile%/desktop/"):
        if low.startswith(prefix):
            suffix = raw.replace("\\", "/")[len(prefix) :]
            return _desktop_root() / suffix
    candidate = Path(raw).expanduser()
    if candidate.is_absolute():
        return candidate
    # Relative paths resolve inside the active project (src/, apps/, anything).
    proj = get_active_project_root()
    if proj is not None:
        return proj / raw
    candidate = root / raw
    return candidate


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        parts, base = [p.casefold() for p in path.parts], [p.casefold() for p in folder.parts]
        return len(parts) >= len(base) and parts[: len(base)] == base


def _safe_file_path(path: str, *, read: bool = False) -> Optional[Path]:
    """The resolved path when a file tool may use it, else None.

    ``read=True`` (file_read, file_list, file_find, file_search) also accepts folders the owner granted for
    reading (_file_read_grants). Credentials and other programs' private data are refused for every tool,
    whatever the roots (agent/lean/file_access.py: the same places the bubblewrap sandbox hides).
    """
    if not path:
        return None
    root = _file_tool_root()
    candidate = _candidate_file_path(path, root)
    try:
        resolved = candidate.expanduser().resolve()
    except Exception:
        return None
    # EchoSpeak's own data (settings, trust pins for skills and MCP servers, the pause
    # switch, memory indexes that load with pickle) is never readable or writable by
    # agents, wherever the file roots point: an agent could otherwise approve itself.
    try:
        if _inside(resolved, Path(DATA_DIR).expanduser().resolve()):
            return None
    except Exception:
        return None
    roots = _file_tool_roots()
    try:
        from agent.lean.file_access import sensitive

        # ~/.ssh, ~/.aws, browser profiles, /proc/<pid>/environ: a root set to the home folder (the default
        # when ~/Documents is missing) used to hand file_read the owner's private keys.
        if sensitive(candidate.expanduser(), roots) or sensitive(resolved, roots):
            return None
    except Exception:
        return None
    if read:
        roots = roots + [grant for grant in _file_read_grants() if grant not in roots]
    # Windows: compare case-insensitively and with normalized separators so
    # C:/Users/.../game.js and C:\Users\...\game.js under the same project root both pass.
    for allowed_root in roots:
        try:
            allowed_resolved = Path(allowed_root).expanduser().resolve()
        except Exception:
            continue
        try:
            resolved.relative_to(allowed_resolved)
            return resolved
        except ValueError:
            pass
        # Case-insensitive containment (Windows paths)
        try:
            r_parts = [p.casefold() for p in resolved.parts]
            a_parts = [p.casefold() for p in allowed_resolved.parts]
            if len(r_parts) >= len(a_parts) and r_parts[: len(a_parts)] == a_parts:
                return resolved
        except Exception:
            continue
        # Fallback: normalized commonpath with casefold string equality
        try:
            common = os.path.commonpath([str(allowed_resolved), str(resolved)])
            if common.casefold().replace("\\", "/") == str(allowed_resolved).casefold().replace("\\", "/"):
                return resolved
        except Exception:
            continue
    return None


def _safe_item_path(path: str) -> Optional[Path]:
    """The item a path names, for a tool that moves or deletes the item itself: a symlink stays the link.

    ``_safe_file_path`` follows a link to what it leads to, so deleting a link deleted the real file and left the link.
    Both ends must be allowed: what the link leads to, and the folder the link itself is in. None otherwise.
    """
    resolved = _safe_file_path(path)
    if resolved is None:
        return None
    named = _candidate_file_path(path, _file_tool_root()).expanduser()
    if named.name in {"", ".."}:
        return resolved
    item = named.parent.resolve() / named.name
    if not item.is_symlink():
        return resolved
    # The closing slash keeps a folder name that ends in a space or a quote whole (_candidate_file_path strips those).
    return item if _safe_file_path(f"{item.parent}/") is not None else None


def _kept_folder_refusal(item: Path, verb: str) -> str:
    """The refusal for deleting or moving away a folder everything else is in, or "": the project, an allowed folder, the
    home folder, EchoSpeak's own data, and every folder above one of them. ``item`` is what the call really names, so no
    spelling gets around it; a link to such a folder is only a link, unless the folder is known by the link's own path."""
    context = _tool_execution_context.get() or {}
    raw = [context.get("project_root"), context.get("workspace_root"), getattr(config, "file_tool_root", "")]
    bases = [Path(str(place)).expanduser().absolute() for place in raw if str(place or "").strip()]
    bases += [Path.home(), _file_tool_root(), _desktop_root(), Path(DATA_DIR).absolute(), *_file_tool_extra_roots(),
              *_file_tool_roots()]
    for base in bases:
        for place in {base, *base.parents, base.resolve(), *base.resolve().parents}:
            if item == place or (not item.is_symlink() and item.exists() and place.exists() and os.path.samefile(item, place)):
                return (f"Failed to {verb}: {item} is the project folder, an allowed folder, the home folder or a folder "
                        "that contains one of them. File tools never delete or move those. Nothing was changed. Tell the "
                        "user, who can do it themselves.")
    return ""


def _landing_path(name: str, dst: str, *, move: bool = False) -> Optional[Path]:
    """Where moving or copying an item called ``name`` to ``dst`` puts it: inside ``dst`` when that is a folder, as mv and cp do and as
    the overwrite guard (agent/lean/overwrite_scope.py) checks. None when that place isn't allowed.

    If that place is a link to a file, a move replaces the link and a copy the file it leads to, also as mv and cp do."""
    place = _safe_item_path if move else _safe_file_path
    target = _safe_file_path(dst)
    if target is not None and target.is_dir():
        return place(f"{target / name}/")
    return place(dst)


def _landing_refusal(item: Path, final: Path, overwrite: bool, verb: str) -> str:
    """Why putting ``item`` at ``final`` would lose something, or "". Checked before anything is touched."""
    unchanged = "Nothing was changed."
    if final == item.resolve() or (item.exists() and final.exists() and os.path.samefile(item, final)):
        return f"Failed to {verb}: {item} and {final} are the same file or folder. {unchanged}"
    if item.is_dir() and any(place.exists() and os.path.samefile(item, place) for place in final.parents):
        return f"Failed to {verb}: a folder can't go inside itself ({item} -> {final}). {unchanged}"
    if final.is_dir():
        return (f"Failed to {verb}: {final} is already there and is a folder, and a folder is never replaced or merged. "
                f"{unchanged} Use another name, or {verb} the items one by one.")
    if os.path.lexists(final):
        if item.is_symlink() or item.is_dir():
            return (f"Failed to {verb}: {final} is already there and is a file, which only another file can replace. "
                    f"{unchanged} Use another name.")
        if not overwrite:
            return f"Destination already exists: {final}. Set overwrite=true to replace it."
    return ""


def _discard(temp: Path) -> None:
    try:
        if temp.is_dir() and not temp.is_symlink():
            shutil.rmtree(temp)
        else:
            temp.unlink(missing_ok=True)
    except Exception:
        pass


def _move_item(item: Path, final: Path) -> None:
    """Rename ``item`` to ``final``. On another drive, copy it next to ``final`` first and remove the original last, so
    a failure at any point leaves both the original and the file being replaced."""
    try:
        atomic_replace(item, final)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    folder = item.is_dir() and not item.is_symlink()
    temp = final.with_name(f".{final.name}.echospeak-move-{uuid.uuid4().hex}.tmp")
    try:
        if folder:
            shutil.copytree(item, temp, symlinks=True)
        else:
            shutil.copy2(item, temp, follow_symlinks=False)
        atomic_replace(temp, final)
    finally:
        _discard(temp)
    try:
        shutil.rmtree(item) if folder else item.unlink()
    except OSError as exc:
        raise OSError(f"{final} is complete, but the original {item} couldn't be removed ({exc})") from exc


def _mutation_path_version(target: Path, argument: str) -> Dict[str, Any]:
    """Bounded, deterministic identity used at the actual mutation boundary."""
    target = target.expanduser().resolve(strict=False)
    item: Dict[str, Any] = {"argument": argument, "path": str(target), "exists": target.exists()}
    if not item["exists"]:
        item.update({"kind": "missing", "sha256": "", "size": 0})
        return item
    st = target.lstat()
    if int(getattr(st, "st_file_attributes", 0) or 0) & 0x400:
        raise ValueError(f"Reparse-point paths cannot be approval-versioned safely: {target}")
    if target.is_symlink():
        raise ValueError(f"Symlink paths cannot be approval-versioned safely: {target}")
    if target.is_file():
        digest = hashlib.sha256()
        size = 0
        with target.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
                if size > 1024 * 1024 * 1024:
                    raise ValueError(f"File exceeds approval-version bound: {target}")
        item.update({"kind": "file", "sha256": digest.hexdigest(), "size": size})
        return item
    if target.is_dir():
        digest = hashlib.sha256()
        count = 0
        total = 0
        for root, dirs, files in os.walk(target, followlinks=False):
            dirs.sort(key=str.casefold)
            files.sort(key=str.casefold)
            root_path = Path(root)
            for name in [*dirs, *files]:
                child = root_path / name
                child_st = child.lstat()
                if int(getattr(child_st, "st_file_attributes", 0) or 0) & 0x400 or child.is_symlink():
                    raise ValueError(f"Directory contains a reparse point: {child}")
                rel = child.relative_to(target).as_posix().casefold()
                digest.update(rel.encode("utf-8", errors="surrogatepass"))
                if child.is_file():
                    digest.update(b"F")
                    with child.open("rb") as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            digest.update(chunk)
                            total += len(chunk)
                            if total > 1024 * 1024 * 1024:
                                raise ValueError(f"Directory exceeds approval-version byte bound: {target}")
                else:
                    digest.update(b"D")
                count += 1
                if count > 20000:
                    raise ValueError(f"Directory exceeds approval-version entry bound: {target}")
        item.update({"kind": "directory", "sha256": digest.hexdigest(), "size": count})
        return item
    raise ValueError(f"Unsupported filesystem object for approval: {target}")


def _mutation_precondition_denial(tool_name: str) -> str:
    governed = {
        "file_write", "file_delete", "file_move", "file_copy", "file_mkdir",
        "artifact_write", "notepad_write", "checkpoint_undo",
    }
    if tool_name not in governed:
        return ""
    context = _tool_execution_context.get() or {}
    if context.get("lean_runtime"):
        # The lean loop approves destructive actions before the call and
        # checkpoints every overwrite; there is no frozen precondition to match.
        return ""
    expected = dict(context.get("mutation_precondition") or {})
    if int(expected.get("version") or 0) < 2:
        return "Mutation blocked: no versioned approval precondition reached the tool boundary."
    try:
        current_entries = [
            _mutation_path_version(Path(str(entry.get("path") or "")), str(entry.get("argument") or "path"))
            for entry in list(expected.get("entries") or [])
        ]
        # Content identity only. Approval freeze metadata (tool, path_basename,
        # original_input_sha256, …) may sit on the same dict for audit identity
        # but must not invalidate an unchanged filesystem source.
        current: Dict[str, Any] = {"version": 2, "entries": current_entries}
        expected_identity: Dict[str, Any] = {
            "version": 2,
            "entries": list(expected.get("entries") or []),
        }
        if "checkpoint" in expected:
            from agent.checkpoints import get_last_checkpoint
            checkpoint = get_last_checkpoint(
                str(context.get("thread_id") or "default"), str(context.get("project_root") or "")
            )
            current["checkpoint"] = None if checkpoint is None else {
                key: checkpoint.get(key) for key in ("timestamp", "original_path", "backup_path")
            }
            expected_identity["checkpoint"] = expected.get("checkpoint")
        if json.dumps(current, sort_keys=True, separators=(",", ":")) != json.dumps(
            expected_identity, sort_keys=True, separators=(",", ":")
        ):
            return "Mutation blocked: source or destination changed after approval."
    except Exception as exc:
        return f"Mutation blocked: precondition could not be checked completely ({exc})."
    return ""


def _format_file_tool_roots() -> str:
    return "; ".join(str(p) for p in _file_tool_roots())


def _file_access_refusal(path: str) -> str:
    """Why a read was refused and what would allow it: missing, a link that leads out, outside, or never readable."""
    from agent.lean.file_access import explain

    roots = _file_tool_roots() + [grant for grant in _file_read_grants() if grant not in _file_tool_roots()]
    return explain(str(path or "."), roots)


def _file_change_refusal(path: str, verb: str) -> str:
    """Why a change was refused and what would allow it (agent/lean/file_access.py explain_change). The first words
    stay "Path not allowed." so nothing that already reads them changes."""
    from agent.lean.file_access import explain_change

    if _safe_file_path(path) is not None:
        # What it leads to is allowed, so it is the link's own folder that isn't (_safe_item_path).
        link = _candidate_file_path(path, _file_tool_root()).expanduser()
        path = f"{link.parent.resolve()}/"
    return "Path not allowed. " + explain_change(str(path or "."), _file_tool_roots(), verb)


def _run_wmic(args: list[str]) -> list[str]:
    try:
        output = subprocess.check_output(
            ["wmic", *args],
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
    except Exception:
        return []
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return []
    header = lines[0].lower()
    if header.startswith("name") or header.startswith("totalphysicalmemory"):
        lines = lines[1:]
    return [line for line in lines if line]


def _format_gb(value: Optional[float]) -> str:
    if value is None:
        return ""
    return f"{value:.1f} GB"


def _linux_system_info() -> dict[str, Any]:
    """CPU model and threads, GPUs, distribution and home-disk space, from /proc, /etc and lspci (read-only)."""
    out: dict[str, Any] = {}
    try:
        text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore")
        model = next((line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("model name")), "")
        if model:
            out["cpu"] = f"{model} ({os.cpu_count() or '?'} threads)"
    except Exception:
        pass
    try:
        listing = subprocess.run(["lspci"], capture_output=True, text=True, timeout=3).stdout
        gpus = [line.split(": ", 1)[1].strip() for line in listing.splitlines()
                if re.search(r"VGA compatible|3D controller|Display controller", line) and ": " in line]
        if gpus:
            out["gpus"] = gpus
    except Exception:
        pass
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("PRETTY_NAME="):
                out["distro"] = line.split("=", 1)[1].strip().strip('"')
    except Exception:
        pass
    try:
        usage = shutil.disk_usage(Path.home())
        out["disk_home"] = f"{_format_gb(usage.free / (1024 ** 3))} free of {_format_gb(usage.total / (1024 ** 3))}"
    except Exception:
        pass
    return out


def _collect_system_info() -> dict[str, str]:
    info: dict[str, str] = {}
    info["os"] = platform.platform()

    cpu = ""
    ram_gb: Optional[float] = None
    gpus: list[str] = []

    if os.name == "nt":
        cpu_lines = _run_wmic(["cpu", "get", "Name"])
        if cpu_lines:
            cpu = cpu_lines[0]

        gpu_lines = _run_wmic(["path", "win32_videocontroller", "get", "Name"])
        gpus = [line for line in gpu_lines if line]

        mem_lines = _run_wmic(["computersystem", "get", "TotalPhysicalMemory"])
        if mem_lines:
            try:
                mem_bytes = float(mem_lines[0])
                ram_gb = mem_bytes / (1024 ** 3)
            except Exception:
                ram_gb = None
    else:
        cpu = platform.processor() or platform.machine()
        try:
            import psutil  # type: ignore

            mem = psutil.virtual_memory()
            ram_gb = float(mem.total) / (1024 ** 3)
            info["ram_available"] = _format_gb(float(mem.available) / (1024 ** 3))
        except Exception:
            ram_gb = None
        if sys.platform.startswith("linux"):
            # platform.processor() is just "x86_64" on Linux, and there was no GPU at all: "what are my computer
            # specs?" could not be answered on the owner's PC (conversation 0d7b2dc9, 17 November 2026).
            linux = _linux_system_info()
            cpu = linux.pop("cpu", "") or cpu
            gpus = linux.pop("gpus", []) or gpus
            info.update(linux)

    if not cpu:
        cpu = os.environ.get("PROCESSOR_IDENTIFIER", "")

    if cpu:
        info["cpu"] = cpu
    if gpus:
        info["gpu"] = ", ".join(gpus)
    if ram_gb is not None:
        info["ram"] = _format_gb(ram_gb)
    return info


class WebSearchArgs(BaseModel):
    """Object-shaped schema for provider tool calling and structured-action recovery.

    Runtime owns Project/Session identity; the model only supplies search fields.
    """

    query: str = Field(
        ...,
        validation_alias=AliasChoices(
            "query", "q", "search", "keywords", "text", "prompt", "topic", "subject"
        ),
        description="Public search query text (compact factual string).",
    )
    objective: str = Field(
        default="",
        validation_alias=AliasChoices("objective", "goal", "intent", "purpose"),
        description="Optional research objective for logging (not required for execution).",
    )
    local_first: bool = Field(
        default=False,
        validation_alias=AliasChoices("local_first", "localFirst", "prefer_local"),
        description="When true, caller prefers local sources; runtime may skip public search.",
    )
    freshness: str = Field(
        default="",
        validation_alias=AliasChoices("freshness", "recency", "time_range"),
        description="Optional freshness hint (e.g. latest, today). Informational only.",
    )


class AnalyzeScreenArgs(BaseModel):
    context: str = Field(
        default="",
        validation_alias=AliasChoices("context", "query", "prompt", "question"),
        description="Optional context about what to look for on screen.",
    )


class OpenChromeArgs(BaseModel):
    url: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("url", "website", "site", "link"),
        description="Optional URL/website to open in Chrome.",
    )


class DesktopListWindowsArgs(BaseModel):
    filter: Optional[str] = Field(default=None, validation_alias=AliasChoices("filter", "title", "query"))
    limit: int = Field(default=15, ge=1, le=50)


class FileListArgs(BaseModel):
    path: Optional[str] = Field(default=".", validation_alias=AliasChoices("path", "dir", "folder"))
    limit: int = Field(default=50, ge=1, le=200)


class FileReadArgs(BaseModel):
    path: str = Field(
        ...,
        validation_alias=AliasChoices("path", "file", "filepath", "filename"),
        description="Path to read; use Desktop/<project>/file for user projects",
    )
    max_chars: int = Field(default=100000, ge=200, le=200000)


class FileWriteArgs(BaseModel):
    path: str = Field(..., validation_alias=AliasChoices("path", "file", "filepath", "filename"))
    content: str = Field(..., validation_alias=AliasChoices("content", "text", "data"))
    append: bool = Field(default=False)


class FileMoveArgs(BaseModel):
    src: str = Field(..., validation_alias=AliasChoices("src", "source", "from"))
    dst: str = Field(..., validation_alias=AliasChoices("dst", "dest", "destination", "to"))
    overwrite: bool = Field(default=False)


class FileCopyArgs(BaseModel):
    src: str = Field(..., validation_alias=AliasChoices("src", "source", "from"))
    dst: str = Field(..., validation_alias=AliasChoices("dst", "dest", "destination", "to"))
    overwrite: bool = Field(default=False)


class FileDeleteArgs(BaseModel):
    path: str = Field(..., validation_alias=AliasChoices("path", "file", "filepath", "dir", "folder"))
    recursive: bool = Field(default=False)


class FileMkdirArgs(BaseModel):
    path: str = Field(..., validation_alias=AliasChoices("path", "dir", "folder"))
    parents: bool = Field(default=True)
    exist_ok: bool = Field(default=True)


class TerminalRunArgs(BaseModel):
    command: str = Field(..., validation_alias=AliasChoices("command", "cmd", "powershell", "ps"))
    cwd: Optional[str] = Field(default=".", validation_alias=AliasChoices("cwd", "dir", "path", "workdir"))
    timeout: Optional[int] = Field(default=None, ge=1, le=120)


class CodePreviewArgs(BaseModel):
    """Preview controls derive all identity and scope from the active Turn."""

    pass


class ArtifactWriteArgs(BaseModel):
    filename: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("filename", "name", "file"),
        description="File name to write into the artifacts folder (e.g., poem.txt).",
    )
    content: str = Field(
        ...,
        validation_alias=AliasChoices("content", "text", "data"),
        description="Text content to write.",
    )


class OpenApplicationArgs(BaseModel):
    app: str = Field(
        default="",
        validation_alias=AliasChoices("app", "application", "name", "program"),
        description=("Installed app name (Start-menu or desktop shortcut name, executable path; on Linux the app's "
                     "name or desktop entry). Leave empty to open target in the system's default app."),
    )
    args: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("args", "arguments", "cmd", "command"),
        description="Optional arguments string (Windows only).",
    )
    target: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("target", "path", "file", "url", "open"),
        description=("Full path of a file or folder, or an http(s) URL, to open: a built page or game, a document, "
                     "a local dev-server address. With no app it opens in the system's default app."),
    )


class NotepadWriteArgs(BaseModel):
    content: str = Field(
        ...,
        validation_alias=AliasChoices("content", "text", "data"),
        description="Text content to type into Notepad.",
    )
    filename: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("filename", "name", "file"),
        description="Optional artifact file name to save (e.g., poem.txt).",
    )


@tool(args_schema=DesktopListWindowsArgs, description="List open desktop windows (Windows UI Automation).")
def desktop_list_windows(filter: Optional[str] = None, limit: int = 15) -> str:
    err = _require_desktop_automation()
    if err:
        return err

    Desktop = _get_desktop_backend()
    if Desktop is None:
        return "pywinauto is not available. Please install pywinauto."

    try:
        desk = Desktop(backend="uia")
        wins = desk.windows() or []
        q = (filter or "").strip().lower()
        out = []
        for w in wins:
            try:
                title = (w.window_text() or "").strip()
                if not title:
                    continue
                if q and q not in title.lower():
                    continue
                handle = getattr(w, "handle", None)
                out.append((title, handle))
            except Exception:
                continue
        if not out:
            return "No windows found."
        out = out[: max(1, int(limit))]
        lines = []
        for i, (title, handle) in enumerate(out, 1):
            lines.append(f"{i}. {title} (handle={handle})")
        return "\n".join(lines)
    except Exception as e:
        return f"Failed to list windows: {str(e)}"


@tool(args_schema=FileListArgs, description="List files/folders within an allowed workspace directory.")
def file_list(path: Optional[str] = ".", limit: int = 50) -> str:
    if denied := _tool_scope_denial("file_list"):
        return denied
    target = _safe_file_path(path or ".", read=True)
    if target is None:
        return _file_access_refusal(path or ".")
    if not target.exists():
        return "Path not found."
    if not target.is_dir():
        return "Path is not a directory."
    try:
        items = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        lines = []
        for item in items[: max(1, int(limit))]:
            name = item.name + ("/" if item.is_dir() else "")
            lines.append(name)
        return "\n".join(lines) if lines else "No files found."
    except Exception as e:
        return f"Failed to list files: {str(e)}"


def _echo_file_payload(
    path: Path | str,
    content: str,
    *,
    action: str = "read",
    source_chars: Optional[int] = None,
    source_truncated: bool = False,
) -> str:
    """Structured payload so the Code visualizer can show real file text (not just summaries)."""
    p = str(path or "").replace("\\", "/")
    body = content if content is not None else ""
    # Cap stream payload size while keeping enough for real source files
    max_body = 120_000
    truncated = bool(source_truncated)
    if len(body) > max_body:
        body = body[:max_body]
        truncated = True
    original_chars = int(source_chars) if source_chars is not None else len(content or "")
    header = f"<<<ECHO_FILE action={action} path={p} chars={original_chars}{' truncated=1' if truncated else ''}>>>"
    return f"{header}\n{body}\n<<<END_ECHO_FILE>>>"


def strip_echo_file_wrapper(text: str) -> str:
    """Extract pure file body from tool output. Never write wrappers into source files.

    Handles:
      Read N chars from path
      <<<ECHO_FILE ...>>>
      <body>
      <<<END_ECHO_FILE>>>
    """
    raw = str(text or "")
    if not raw:
        return ""
    # Prefer ECHO_FILE body
    m = re.search(
        r"<<<ECHO_FILE\b[^>]*>>>\r?\n(.*)\r?\n<<<END_ECHO_FILE>>>",
        raw,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if m:
        return m.group(1)
    # Drop leading "Read N chars…" / "Wrote N chars…" summary lines
    lines = raw.splitlines()
    if lines and re.match(r"^(Read|Wrote|Appended)\s+\d+\s+chars\b", lines[0], flags=re.I):
        body = "\n".join(lines[1:])
        # If residual markers, strip them
        body = re.sub(r"^<<<ECHO_FILE\b[^>]*>>>\s*\n?", "", body, flags=re.I)
        body = re.sub(r"\n?<<<END_ECHO_FILE>>>\s*$", "", body, flags=re.I)
        return body
    # Bare markers without full pair
    if "<<<ECHO_FILE" in raw or "<<<END_ECHO_FILE>>>" in raw:
        raw = re.sub(r"^.*?<<<ECHO_FILE\b[^>]*>>>\s*\n?", "", raw, count=1, flags=re.I | re.DOTALL)
        raw = re.sub(r"\n?<<<END_ECHO_FILE>>>.*$", "", raw, flags=re.I | re.DOTALL)
        return raw
    return raw


@tool(args_schema=FileReadArgs, description="Read a text file from an allowed workspace directory.")
def file_read(path: str, max_chars: int = 100000) -> str:
    if denied := _tool_scope_denial("file_read"):
        return denied
    raw_path = str(path or "").strip()
    # Planner template residue must never become a filesystem probe.
    if re.search(r"\{\{[^{}]+\}\}", raw_path) or re.fullmatch(
        r"(?i)(first_relevant_file|remaining_relevant_files|relevant_files?|"
        r"target_file|file_to_read|chosen_file)",
        raw_path,
    ):
        return (
            f"Rejected unresolved planner template path: {raw_path!r}. "
            "Use a concrete path from file_list or prior tool output."
        )
    target = _safe_file_path(path)
    if target is None:
        roots = _format_file_tool_roots()
        return (
            f"Path not allowed: {path!r}. Allowed roots: {roots}. "
            f"Use Desktop/<project>/filename or an absolute path under an allowed root."
        )
    if not target.exists():
        # Helpful hint when relative path missed the active project
        proj = get_active_project_root()
        hint = f" Active project is {proj}." if proj else " No active project pin — pass Desktop/<project>/file."
        return f"File not found: {target}.{hint}"
    if target.is_dir():
        return f"Path is a directory: {target}. Use file_list to list children."
    try:
        data = target.read_bytes()
        if b"\x00" in data[:2000]:
            return "Binary file detected; text read skipped."
        try:
            text = data.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return "Unsupported text encoding; UTF-8 read required for safe editing."
        source_chars = len(text)
        limit = int(max_chars) if max_chars else 100000
        truncated = bool(limit and len(text) > limit)
        if limit and len(text) > limit:
            text = text[:limit].rstrip() + "\n…(truncated)"
        if not text:
            return (
                f"Read 0 of 0 chars from {target}\n"
                f"{_echo_file_payload(target, '', action='read', source_chars=0, source_truncated=False)}"
            )
        # Lead with human line + structured body for UI + model
        return (
            f"Read {len(text)} of {source_chars} chars from {target}"
            f"{' (truncated)' if truncated else ''}\n"
            f"{_echo_file_payload(target, text, action='read', source_chars=source_chars, source_truncated=truncated)}"
        )
    except Exception as e:
        return f"Failed to read file: {str(e)}"


def _looks_like_code_stub(path: str, content: str) -> bool:
    """Reject comment-only / tiny placeholder writes that leave a white-screen game."""
    p = str(path or "").lower().replace("\\", "/")
    if not any(p.endswith(ext) for ext in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".py")):
        return False
    c = str(content or "").strip()
    if not c:
        return True
    # Tiny stubs (live: game.js became "// Implement collision…" only)
    if len(c) < 100:
        lines = [ln.strip() for ln in c.splitlines() if ln.strip()]
        if not lines:
            return True
        commentish = all(
            ln.startswith(("//", "/*", "*", "#", "<!--", "pass", "..."))
            or ln in {"{}", "[]", ";"}
            or re.match(r"^//.*", ln)
            for ln in lines
        )
        # Short real code (a one-line script) is fine; only reject placeholders.
        if commentish:
            return True
    # Entire file is only comments / TODO placeholders
    code_lines = [
        ln
        for ln in c.splitlines()
        if ln.strip()
        and not ln.strip().startswith(("//", "/*", "*", "#", "<!--"))
        and "todo" not in ln.lower()
        and "implement " not in ln.lower()
    ]
    if len(c) < 400 and not code_lines:
        return True
    return False


def windows_lines(text: str) -> bool:
    """Whether every line of the text ends the Windows way (CRLF), so a change to it should too."""
    return "\r\n" in text and "\n" not in text.replace("\r\n", "")


def append_text(existing: str, body: str) -> tuple[str, bool]:
    """Text after appending `body`, and whether a line break was added between them.

    Appending to a text file means adding lines: "alpha" + "beta" becoming "alphabeta" was the most common
    file mistake in the five-model evaluation (gemma4 2 of 3 runs, qwen3.5 once). When the file doesn't end
    with a line break and the new text doesn't start with one, the new text starts on its own line. A file with
    Windows line endings keeps them.
    """
    if windows_lines(existing) and "\r" not in body:
        body = body.replace("\n", "\r\n")
        if body and not existing.endswith("\n") and not body.startswith("\r"):
            return f"{existing}\r\n{body}", True
    if existing and body and not existing.endswith(("\n", "\r")) and not body.startswith(("\n", "\r")):
        return f"{existing}\n{body}", True
    return existing + body, False


@tool(args_schema=FileWriteArgs, description="Write text to a file (restricted; opt-in system action).")
def file_write(path: str, content: str, append: bool = False) -> str:
    if denied := _tool_scope_denial("file_write"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_file_write", False):
        return "File write is disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_FILE_WRITE=true, then restart the API."
    target = _safe_file_path(path)
    if target is None:
        # The old "Prefer Desktop/<project>" read as an instruction to relocate the user's own project (GTA_CLONE
        # evaluation, 26 November 2026): a new project may start there, an existing one may not move there.
        from agent.lean.file_access import explain_change, sensitive, system_protected
        try:
            special = sensitive(Path(path).expanduser(), _file_tool_roots()) or system_protected(Path(path).expanduser())
        except Exception:
            special = False
        if special and Path(str(path)).expanduser().is_absolute():
            # Credentials and system-protected places have their own one line: attaching a project is not the route.
            return "Path not allowed. " + explain_change(str(path), _file_tool_roots(), "written")
        return (f"Path not allowed. Allowed roots: {_format_file_tool_roots()}. If this is the user's existing project "
                "or a place they named, don't write a copy anywhere else: tell them it is outside the folders EchoSpeak "
                "may change (attaching it as a project allows it). Only a new project with no location given may go "
                "in Desktop/<project>/.")
    # Never persist tool wrapper / "Read N chars" pollution into real source files
    body = strip_echo_file_wrapper(content or "")
    if not append and _looks_like_code_stub(str(path), body):
        return (
            "Rejected stub write: content is too small or comment-only for a code file. "
            "Write the FULL working file content (not '// Implement …' placeholders). "
            f"Path was: {target}"
        )
    if denial := _mutation_precondition_denial("file_write"):
        return denial
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        # If writing into a new project dir, pin active project for later relative paths
        try:
            scope = _tool_execution_context.get() or {}
            if (
                not str(scope.get("project_root") or "").strip()
                and target.parent.is_dir()
                and target.parent.name
                and target.parent != _file_tool_root()
            ):
                # Pin parent when it looks like a project folder under Desktop
                desk = _desktop_root()
                active_project_root = get_active_project_root()
                if str(target.parent).startswith(str(desk)) or (
                    active_project_root and str(target).startswith(str(active_project_root))
                ):
                    set_active_project_root(str(target.parent))
        except Exception:
            pass
        # Create checkpoint backup before modifying existing file
        if denial := _mutation_precondition_denial("file_write"):
            return denial
        from agent.checkpoints import back_up
        back_up([target], "file_write")

        final_body = body
        new_line = False
        if append and target.exists():
            try:
                final_body, new_line = append_text(target.read_bytes().decode("utf-8"), body)
            except UnicodeDecodeError:
                return "Unsupported text encoding; UTF-8 append required for safe editing."
        temp_target = target.with_name(f".{target.name}.echospeak-{uuid.uuid4().hex}.tmp")
        opened = create_beside(temp_target, target)  # outside the try: a file that has that name isn't ours to remove
        try:
            with opened as f:
                f.write(final_body.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            # Recheck the exact approval precondition at the final replacement
            # boundary, after all potentially slow preparation work.
            if denial := _mutation_precondition_denial("file_write"):
                try:
                    temp_target.unlink(missing_ok=True)
                except Exception:
                    pass
                return denial
            atomic_replace(temp_target, target)
        finally:
            try:
                temp_target.unlink(missing_ok=True)
            except Exception:
                pass
        action = "Appended" if append else "Wrote"
        note = " (on a new line: the file didn't end with a line break)" if new_line else ""
        # Include file body so Code visualizer can show real source (not "Wrote N chars"); a secrets file as a read shows it
        from agent.lean.secret_files import mask_content, names_secrets
        shown = mask_content(body) if names_secrets({"path": str(path)}) else body
        return f"{action} {len(body)} chars to {target}{note}\n{_echo_file_payload(target, shown, action='write', source_chars=len(body))}"
    except Exception as e:
        return f"Failed to write file: {str(e)}"


@tool(args_schema=FileMoveArgs, description="Move/rename a file or folder inside allowed workspace directories (opt-in system action).")
def file_move(src: str, dst: str, overwrite: bool = False) -> str:
    if denied := _tool_scope_denial("file_move"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_file_write", False):
        return "File operations are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_FILE_WRITE=true, then restart the API."
    src_p = _safe_item_path(src)
    dst_p = _safe_file_path(dst)
    if src_p is None or dst_p is None:
        return _file_change_refusal(src if src_p is None else dst, "moved")
    if not os.path.lexists(src_p):
        return "Source path not found."
    final = _landing_path(src_p.name, dst, move=True)
    if final is None:
        return _file_change_refusal(f"{dst_p / src_p.name}/", "moved")
    if denial := _mutation_precondition_denial("file_move"):
        return denial
    try:
        if refused := _kept_folder_refusal(src_p, "move") or _landing_refusal(src_p, final, overwrite, "move"):
            return refused
        final.parent.mkdir(parents=True, exist_ok=True)
        # Parent preparation may be slow or externally observable. Revalidate
        # the approved source and destination immediately before replacement.
        if denial := _mutation_precondition_denial("file_move"):
            return denial
        replaced_link = final.resolve() if final.is_symlink() else None
        if replaced_link is None and final.exists():
            # Undo takes the newest first: the moved file goes back to its own place, then the replaced one returns.
            from agent.checkpoints import back_up
            back_up([final, src_p], "file_move")
        led_to = src_p.resolve() if src_p.is_symlink() else None
        _move_item(src_p, final)
        note = (f" (replaced the link that was there; {replaced_link}, where it led, was not touched, and undo doesn't "
                "bring the link back)" if replaced_link is not None else "")
        if led_to is not None:
            note = (f" (a link; {led_to} itself didn't move)" if final.resolve() == led_to
                    else f" (a relative link: from its new place it no longer leads to {led_to})")
        return f"Moved {src_p} -> {final}{note}"
    except Exception as e:
        return f"Failed to move: {str(e)}"


@tool(args_schema=FileCopyArgs, description="Copy a file or folder inside allowed workspace directories (opt-in system action).")
def file_copy(src: str, dst: str, overwrite: bool = False) -> str:
    if denied := _tool_scope_denial("file_copy"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_file_write", False):
        return "File operations are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_FILE_WRITE=true, then restart the API."
    src_p = _safe_file_path(src)
    dst_p = _safe_file_path(dst)
    if src_p is None or dst_p is None:
        return _file_change_refusal(src if src_p is None else dst, "copied")
    if not src_p.exists():
        return "Source path not found."
    # A link's contents are copied, under the link's own name (the one the overwrite guard checks).
    name = _candidate_file_path(src, _file_tool_root()).name
    name = src_p.name if name in {"", ".."} else name
    final = _landing_path(name, dst)
    if final is None:
        return _file_change_refusal(f"{dst_p / name}/", "copied")
    if denial := _mutation_precondition_denial("file_copy"):
        return denial
    try:
        if refused := _landing_refusal(src_p, final, overwrite, "copy"):
            return refused
        final.parent.mkdir(parents=True, exist_ok=True)
        # Copying can overwrite a destination and traverse a large source.
        # Revalidate after preparation and before the first destructive step.
        if denial := _mutation_precondition_denial("file_copy"):
            return denial
        temp_dst = final.with_name(f".{final.name}.echospeak-copy-{uuid.uuid4().hex}.tmp")
        try:
            if src_p.is_dir():
                # Links in the folder stay links: following them would copy in files from outside the allowed folders.
                shutil.copytree(src_p, temp_dst, symlinks=True)
            else:
                shutil.copy2(src_p, temp_dst)
            # A large source may change while it is copied. Validate the exact
            # approved source/destination again before publishing the temp copy.
            if denial := _mutation_precondition_denial("file_copy"):
                return denial
            if refused := _landing_refusal(src_p, final, overwrite, "copy"):
                return refused
            from agent.checkpoints import back_up
            back_up([final], "file_copy")
            atomic_replace(temp_dst, final)
        finally:
            _discard(temp_dst)
        return f"Copied {src_p} -> {final}"
    except Exception as e:
        return f"Failed to copy: {str(e)}"


@tool(args_schema=FileDeleteArgs, description="Delete a file or folder inside allowed workspace directories (opt-in system action).")
def file_delete(path: str, recursive: bool = False) -> str:
    if denied := _tool_scope_denial("file_delete"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_file_write", False):
        return "File operations are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_FILE_WRITE=true, then restart the API."
    target = _safe_item_path(path)
    if target is None:
        return _file_change_refusal(path, "deleted")
    if not os.path.lexists(target):
        return "Path not found."
    if denial := _mutation_precondition_denial("file_delete"):
        return denial
    try:
        if denial := _mutation_precondition_denial("file_delete"):
            return denial
        if refused := _kept_folder_refusal(target, "delete"):
            return refused
        if target.is_symlink():
            # The link itself, never what it leads to. No checkpoint: undo would write over that file.
            led_to = target.resolve()
            target.unlink()
            return f"Deleted the link {target} (what it leads to, {led_to}, was not touched)"
        if target.is_dir():
            if not recursive:
                return "Path is a directory. Set recursive=true to delete folders."
            shutil.rmtree(target)
        else:
            # Create checkpoint backup before deleting existing file
            from agent.checkpoints import back_up
            back_up([target], "file_delete")
            if denial := _mutation_precondition_denial("file_delete"):
                return denial
            target.unlink()
        return f"Deleted {target}"
    except Exception as e:
        return f"Failed to delete: {str(e)}"


@tool(args_schema=FileMkdirArgs, description="Create a folder inside an allowed workspace directory (opt-in system action).")
def file_mkdir(path: str, parents: bool = True, exist_ok: bool = True) -> str:
    if denied := _tool_scope_denial("file_mkdir"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_file_write", False):
        return "File operations are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_FILE_WRITE=true, then restart the API."
    target = _safe_file_path(path)
    if target is None:
        return _file_change_refusal(path, "created")
    if denial := _mutation_precondition_denial("file_mkdir"):
        return denial
    try:
        if denial := _mutation_precondition_denial("file_mkdir"):
            return denial
        target.mkdir(parents=bool(parents), exist_ok=bool(exist_ok))
        # Pin coding project so later bare "index.html" / "game.js" resolve here
        try:
            scope = _tool_execution_context.get() or {}
            if not str(scope.get("project_root") or "").strip():
                set_active_project_root(str(target))
        except Exception:
            pass
        return f"Created folder: {target}"
    except Exception as e:
        return f"Failed to create folder: {str(e)}"


def _terminal_first_token(command: str) -> str:
    s = (command or "").strip()
    if not s:
        return ""
    try:
        import shlex

        parts = shlex.split(s, posix=(os.name != "nt"))
    except Exception:
        parts = s.split()
    if not parts:
        return ""
    token = str(parts[0]).strip().lower()
    token = token.rsplit("\\", 1)[-1]
    token = token.rsplit("/", 1)[-1]
    token = token.removesuffix(".exe") if token.endswith(".exe") else token
    return token


def _is_command_safe(command: str) -> bool:
    """Check if a command is free of shell chaining, statement separators, or redirection
    operators outside of quotes. Prevents command injection and denylist bypass.
    """
    in_single_quote = False
    in_double_quote = False
    escape = False

    for i, char in enumerate(command):
        if escape:
            escape = False
            continue
        if char == '\\':
            escape = True
            continue
        if char == "'" and not in_double_quote:
            in_single_quote = not in_single_quote
            continue
        if char == '"' and not in_single_quote:
            in_double_quote = not in_double_quote
            continue

        if not in_single_quote and not in_double_quote:
            # Block statement separators, command chaining, pipelines, redirection,
            # newlines, subexpressions, and environment variables outside quotes.
            if char in (';', '&', '|', '<', '>', '\n', '\r', '`', '$'):
                return False

    return True


def _terminal_command_denied(command: str) -> Optional[str]:
    token = _terminal_first_token(command)
    deny = [
        str(x).strip().lower()
        for x in (getattr(config, "terminal_command_denylist", None) or [])
        if str(x).strip()
    ]
    if not token:
        return "Command rejected: command is empty."
    if token in set(deny):
        return f"Command blocked by terminal denylist: {token}"
    return None


@tool(args_schema=TerminalRunArgs, description="Run a PowerShell command (Windows; denylisted dangerous commands; opt-in system action).")
def terminal_run(command: str, cwd: Optional[str] = ".", timeout: Optional[int] = None) -> str:
    if denied := _tool_scope_denial("terminal_run"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_terminal_commands", False):
        return "Terminal commands are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_TERMINAL_COMMANDS=true, then restart the API."

    # Prevent command injection / denylist bypass via command chaining.
    if not _is_command_safe(command):
        return "Command rejected: Contains statement separators or chaining operators outside of quotes."

    cwd_p = _safe_file_path(cwd or ".")
    if cwd_p is None:
        return f"CWD not allowed. Allowed roots: {_format_file_tool_roots()}"
    if not cwd_p.exists() or not cwd_p.is_dir():
        return "CWD not found or is not a directory."

    denied = _terminal_command_denied(command)
    if denied:
        return denied

    try:
        default_timeout = int(getattr(config, "terminal_command_timeout", 20) or 20)
    except Exception:
        default_timeout = 20
    if timeout is None:
        timeout_s = default_timeout
    else:
        timeout_s = int(timeout)
    if timeout_s <= 0:
        timeout_s = default_timeout
    timeout_s = max(1, min(120, timeout_s))

    # Docker/sandbox is default; host requires explicit configuration. Never fall back.
    try:
        from agent.sandbox import normalize_execution_mode, run_sandboxed_terminal
    except Exception:
        normalize_execution_mode = None  # type: ignore
        run_sandboxed_terminal = None  # type: ignore

    mode = "docker"
    if callable(normalize_execution_mode):
        mode = normalize_execution_mode(getattr(config, "terminal_execution_mode", "docker"))
    else:
        raw_mode = str(getattr(config, "terminal_execution_mode", "docker") or "docker").strip().lower()
        mode = "host" if raw_mode == "host" else "docker"

    if mode == "docker":
        if not callable(run_sandboxed_terminal):
            return (
                "ExitCode=127\n"
                "Status=sandbox_unavailable\n"
                "Mode=docker\n"
                "Reason=sandbox_unavailable: agent.sandbox module failed to import. "
                "Fix the install or set TERMINAL_EXECUTION_MODE=host (unsandboxed)."
            )
        result = run_sandboxed_terminal(
            command,
            cwd=cwd_p,
            timeout_s=timeout_s,
            denylist_check=_terminal_command_denied,
        )
        return result.format()

    # ---- explicitly selected host path ----
    cmd: list[str]
    if os.name == "nt":
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]
    else:
        try:
            import shlex

            cmd = shlex.split(command or "", posix=True)
        except Exception:
            cmd = (command or "").split()
        if not cmd:
            return "Command is empty."
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd_p),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=timeout_s,
        )
        out = (proc.stdout or "") + ("\n" if (proc.stdout and proc.stderr) else "") + (proc.stderr or "")
        out = out.strip("\n")
        try:
            max_chars = int(getattr(config, "terminal_max_output_chars", 8000) or 8000)
        except Exception:
            max_chars = 8000
        if max_chars > 0 and len(out) > max_chars:
            out = out[:max_chars].rstrip() + "…"
        status = "pass" if int(proc.returncode) == 0 else "fail"
        header = f"ExitCode={proc.returncode}\nStatus={status}\nMode=host"
        if out:
            return header + "\n" + out
        return header
    except subprocess.TimeoutExpired:
        return (
            f"ExitCode=124\nStatus=timeout\nMode=host\n"
            f"Reason=Command timed out after {timeout_s}s."
        )
    except Exception as e:
        return f"ExitCode=1\nStatus=fail\nMode=host\nReason=Failed to run command: {str(e)}"


@tool(
    args_schema=CodePreviewArgs,
    description="Start the detected preview for the active Session's attached Project. Requires explicit approval.",
)
def code_preview_start() -> str:
    if denied := _tool_scope_denial("code_preview_start"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_terminal_commands", False):
        return "Code preview is disabled. Enable system actions and terminal commands first."
    context = _tool_execution_context.get() or {}
    thread_id = str(context.get("thread_id") or "").strip()
    project_root = str(context.get("project_root") or context.get("project_path") or "").strip()
    if not thread_id or not project_root:
        return "Code preview blocked: the active Session has no attached Project root."
    try:
        from agent.project_preview import detect_project, get_preview_manager

        root = Path(project_root).resolve()
        if not root.exists() or not root.is_dir():
            return "Code preview blocked: the attached Project root is unavailable."
        detection = detect_project(root)
        result = get_preview_manager().start(thread_id, root, detection)
        return json.dumps({
            **dict(result or {}),
            "thread_id": thread_id,
            "project_root": str(root),
            "detection": detection.as_dict(),
        }, ensure_ascii=False)
    except Exception as exc:
        return f"Code preview failed to start: {exc}"


@tool(
    args_schema=CodePreviewArgs,
    description="Stop the running preview owned by the active Session. Requires explicit approval.",
)
def code_preview_stop() -> str:
    if denied := _tool_scope_denial("code_preview_stop"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_terminal_commands", False):
        return "Code preview is disabled. Enable system actions and terminal commands first."
    context = _tool_execution_context.get() or {}
    thread_id = str(context.get("thread_id") or "").strip()
    if not thread_id:
        return "Code preview blocked: no active Session is bound."
    try:
        from agent.project_preview import get_preview_manager

        result = get_preview_manager().stop(thread_id)
        return json.dumps({
            **dict(result or {}),
            "thread_id": thread_id,
            "preview": get_preview_manager().status(thread_id),
        }, ensure_ascii=False)
    except Exception as exc:
        return f"Code preview failed to stop: {exc}"


def _artifacts_root() -> Path:
    root = Path(getattr(config, "artifacts_dir", "") or "").expanduser()
    if not str(root).strip():
        root = Path.cwd() / "data" / "artifacts"
    try:
        root = root.resolve()
    except Exception:
        root = Path.cwd() / "data" / "artifacts"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return root


def _safe_artifact_filename(name: Optional[str]) -> str:
    raw = (name or "").strip().strip("\"' ")
    raw = raw.replace("\\", "/")
    raw = raw.split("/")[-1]
    raw = re.sub(r"[^a-zA-Z0-9._-]", "_", raw)
    raw = raw.strip("._-")
    if not raw:
        raw = f"artifact_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    if "." not in raw:
        raw = raw + ".txt"
    return raw


@tool(args_schema=ArtifactWriteArgs, description="Write text to a safe artifacts folder and return the file path.")
def artifact_write(filename: Optional[str] = None, content: str = "") -> str:
    if denied := _tool_scope_denial("artifact_write"):
        return denied
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_file_write", False):
        return "Artifact write is disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_FILE_WRITE=true, then restart the API."
    data = str(content or "")
    if len(data) > 200000:
        data = data[:200000].rstrip() + "…"
    root = _artifacts_root()
    fname = _safe_artifact_filename(filename)
    target = root / fname
    if denial := _mutation_precondition_denial("artifact_write"):
        return denial
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if denial := _mutation_precondition_denial("artifact_write"):
            return denial
        target.write_text(data, encoding="utf-8")
        return str(target)
    except Exception as e:
        return f"Failed to write artifact: {str(e)}"


def _normalize_app_token(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _resolve_app_command(app: str, args: Optional[str]) -> Optional[list[str]]:
    a = _normalize_app_token(app)
    mapping: dict[str, list[str]] = {
        "notepad": ["notepad.exe"],
        "calc": ["calc.exe"],
        "calculator": ["calc.exe"],
        "paint": ["mspaint.exe"],
        "explorer": ["explorer.exe"],
        "cmd": ["cmd.exe"],
        "powershell": ["powershell.exe"],
        "terminal": ["wt.exe"],
    }
    cmd = mapping.get(a)
    if cmd is None:
        cmd = [app]
    extra: list[str] = []
    raw = (args or "").strip()
    if raw:
        try:
            import shlex

            extra = shlex.split(raw, posix=False)
        except Exception:
            extra = [raw]
    return [*cmd, *extra]


def _app_blocked_message(app: str, entry: str) -> str:
    return (f"Error: {app} is in Blocked apps ({entry}), so it can't be launched. Only the owner can change "
            "Settings > Permissions > Blocked apps. Do not open it another way (terminal, shortcuts, other tools).")


def _desktop_open_logs() -> Path:
    from config import LOGS_DIR

    return Path(LOGS_DIR) / "desktop-open"


def _open_on_linux_desktop(app: str, args: Optional[str], target: Optional[str]) -> str:
    """Linux (freedesktop) launches: desktop entries, default apps and window checks in agent/desktop_open.py."""
    from agent import app_launcher, desktop_open
    from agent.lean import file_access

    if denied := _tool_scope_denial("open_application"):
        return denied
    if str(args or "").strip():
        return ("Error: On Linux, open_application takes no free-form arguments. Give the file, folder or URL as "
                "target; run other commands with the terminal tool, where its approvals apply.")
    app, target = str(app or "").strip(), str(target or "").strip()
    if not app and not target:
        return "Error: Name the app to open, or give a target file or URL."
    if app and not target and (app.startswith(("/", "~")) or re.match(r"(?i)(?:https?|file)://", app)):
        app, target = "", app            # a path or link given as the app: open it in its default app
    if entry := app_launcher.blocked_by(app) if app else "":
        return _app_blocked_message(app, entry)
    readable: list[Path] = []
    if target and (local := file_access.local_target(target)):
        # A local file or folder is read by whatever shows it (and by the page check): the same folders,
        # approvals and never-readable places as file_read, after symlinks are resolved (#235).
        resolved = _safe_file_path(local, read=True)
        if resolved is None:
            return "Error: " + file_access.explain(local, _file_tool_roots())
        target = str(resolved)
        readable = [*_file_tool_roots(), *_file_read_grants()]

    def blocked(desktop_entry, argv: list[str]) -> str:
        return (app_launcher.blocked_by(desktop_entry.name, command=argv)
                or app_launcher.blocked_by(desktop_entry.id.removesuffix(".desktop")))

    try:
        return desktop_open.open_on_desktop(app, target, log_dir=_desktop_open_logs(), blocked=blocked,
                                            readable=readable, hidden=[p for p, _ in file_access.hidden_places()])
    except Exception as e:
        return f"Error: Failed to open: {e}"


@tool(args_schema=OpenApplicationArgs, description=(
    "Open an installed app, or open a file, folder or web page (target) on the user's screen in its default app "
    "or a named one, and check the window appeared. Use it to show the user what you built (an HTML game or page, "
    "a document, a localhost dev server), not shell commands like xdg-open: the sandbox has no screen. "
    "Apps in the owner's Blocked apps list are refused."))
def open_application(app: str = "", args: Optional[str] = None, target: Optional[str] = None) -> str:
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_open_application", False):
        return "Error: Application launching is disabled. The owner must enable Allow actions on this computer and Open apps in Settings > Permissions."
    if os.name != "nt":
        if sys.platform == "darwin":
            return "Error: open_application is not supported on macOS yet."
        return _open_on_linux_desktop(app, args, target)
    if not str(app or "").strip():
        if not str(target or "").strip():
            return "Error: Name the app to open, or give a target file or URL."
        app, target = str(target), None
    if str(target or "").strip():
        args = (str(args or "") + " " + subprocess.list2cmdline([str(target).strip()])).strip()

    from agent import app_launcher

    if entry := app_launcher.blocked_by(app):
        return _app_blocked_message(app, entry)
    try:
        shortcut = app_launcher.shortcut_path(app)
        if shortcut is not None:
            if entry := app_launcher.blocked_by(app, shortcut=shortcut):
                return _app_blocked_message(app, entry)
            if str(args or "").strip():
                return "Error: Shortcuts open exactly as saved and do not take extra arguments."
            app_launcher.launch_shortcut(shortcut)
            return "Shortcut launch requested. Check desktop_list_windows or take_screenshot before interacting."
    except OSError as e:
        return f"Error: Failed to open the shortcut: {e}"
    cmd = _resolve_app_command(app, args)
    if not cmd:
        return "Error: Failed to resolve application command."
    if entry := app_launcher.blocked_by(app, command=cmd):
        return _app_blocked_message(app, entry)
    if str(args or "").strip() and app_launcher.runs_commands(cmd):
        return (f"Error: {app} runs commands, so open_application does not pass it arguments. "
                "Use the terminal tool, where terminal permissions and approvals apply.")
    try:
        from agent.child_env import child_env

        try:
            subprocess.Popen(cmd, env=child_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except FileNotFoundError:
            app_id = app_launcher.installed_app_id(app)
            if not app_id:
                return (f"Error: Application was not found: {app}. Use its exact Start-menu name, a desktop shortcut "
                        "name or an executable path. The application may need to be installed first.")
            if str(args or "").strip():
                return "Error: Start-menu app launches do not support extra arguments. Use an executable path for arguments."
            os.startfile(f"shell:AppsFolder\\{app_id}")
        return "Application launch requested. Check desktop_list_windows or take_screenshot before interacting."
    except Exception as e:
        return f"Error: Failed to open application: {str(e)}"


@tool(args_schema=NotepadWriteArgs, description="Open Notepad, type text, and save a copy to the artifacts folder (opt-in system action).")
def notepad_write(content: str, filename: Optional[str] = None) -> str:
    if denied := _tool_scope_denial("notepad_write"):
        return denied
    if not getattr(config, "enable_system_actions", False):
        return "System actions are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true, then restart the API."
    if not getattr(config, "allow_open_application", False):
        return "Application launching is disabled. To enable: set ALLOW_OPEN_APPLICATION=true, then restart the API."
    if not getattr(config, "allow_desktop_automation", False):
        return "Desktop automation is disabled. To enable: set ALLOW_DESKTOP_AUTOMATION=true, then restart the API."
    if not getattr(config, "allow_file_write", False):
        return "File write is disabled. To enable: set ALLOW_FILE_WRITE=true, then restart the API."
    if os.name != "nt":
        return "notepad_write is only supported on Windows."

    from agent import app_launcher

    if entry := app_launcher.blocked_by("notepad", command=["notepad.exe"]):
        return _app_blocked_message("Notepad", entry)

    data = str(content or "")
    if data == "":
        return "No content provided."
    if len(data) > 200000:
        data = data[:200000].rstrip() + "…"

    root = _artifacts_root()
    fname = _safe_artifact_filename(filename)
    artifact_path = root / fname
    if denial := _mutation_precondition_denial("notepad_write"):
        return denial
    try:
        if denial := _mutation_precondition_denial("notepad_write"):
            return denial
        artifact_path.write_text(data, encoding="utf-8")
    except Exception as e:
        return f"Failed to write artifact: {str(e)}"

    try:
        subprocess.Popen(["notepad.exe"])
    except Exception as e:
        return f"Failed to open Notepad: {str(e)}"

    focused = False
    try:
        Desktop = _get_desktop_backend()
        if Desktop is not None:
            deadline = time.time() + 5.0
            while time.time() < deadline:
                try:
                    desk = Desktop(backend="uia")
                    win = _find_window_by_title_substring(desk, "Notepad")
                    if win is not None:
                        try:
                            win.set_focus()
                        except Exception:
                            pass
                        focused = True
                        break
                except Exception:
                    pass
                time.sleep(0.2)
    except Exception:
        focused = False

    try:
        import pyautogui  # type: ignore

        if not focused:
            time.sleep(0.6)
        pyautogui.typewrite(data)
    except Exception as e:
        return f"Notepad opened and artifact saved to {artifact_path}, but typing failed: {str(e)}"

    return f"Opened Notepad, typed {len(data)} chars, and saved artifact: {artifact_path}"


@tool(description="This computer: OS, CPU, GPU, RAM, disk, network (VPN or not, Wi-Fi or wired) and installed "
                  "desktop apps.")
def system_info() -> str:
    info = _collect_system_info()
    labels = {"os": "OS", "distro": "Distribution", "cpu": "CPU", "gpu": "GPU", "ram": "RAM",
              "ram_available": "RAM available", "disk_home": "Home disk"}
    lines = []
    for key, label in labels.items():
        val = (info or {}).get(key)
        if val:
            lines.append(f"{label}: {val}")
    if sys.platform.startswith("linux"):
        from agent import env_facts
        try:
            lines.append("Network: " + env_facts.network_summary())
            apps = env_facts.installed_apps()
            if apps:
                lines.append(f"Desktop apps ({len(apps)}): " + ", ".join(apps))
        except Exception:  # noqa: BLE001  extra facts never break the hardware answer
            pass
    return "\n".join(lines) if lines else "System info unavailable."


class DesktopFindControlArgs(BaseModel):
    window_title: str = Field(..., validation_alias=AliasChoices("window_title", "window", "app", "title"))
    control_name: Optional[str] = Field(default=None, validation_alias=AliasChoices("control_name", "control", "name"))
    control_type: Optional[str] = Field(default=None, validation_alias=AliasChoices("control_type", "type"))
    automation_id: Optional[str] = Field(default=None, validation_alias=AliasChoices("automation_id", "auto_id", "id"))
    limit: int = Field(default=8, ge=1, le=25)


def _find_window_by_title_substring(desktop, window_title: str):
    title_q = (window_title or "").strip().lower()
    if not title_q:
        return None
    wins = desktop.windows() or []
    candidates = []
    for w in wins:
        try:
            title = (w.window_text() or "").strip()
            if not title:
                continue
            if title_q in title.lower():
                candidates.append((len(title), w))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def _control_not_found(window, wanted: Optional[str]) -> str:
    """Why a named control can't be reached, and what reaches it instead.

    Games and canvas apps (Minecraft, most launchers, Electron canvases) draw their own
    buttons; Windows UI Automation sees none of them, so asking again by name never works.
    """
    title = (window.window_text() or "").strip() or "that window"
    # Every window's title bar: its buttons, and the bar itself named after the window.
    chrome = {"", title, "Minimize", "Maximize", "Restore", "Close", "System", "System Menu"}
    try:
        named = any((c.window_text() or "").strip() not in chrome for c in window.descendants())
    except Exception:
        named = False
    what = f"'{wanted}'" if wanted else "a matching control"
    if not named:
        return (f"Control not found: {title} reports no named controls at all. It draws its own interface (a game or "
                "canvas app), so desktop_click can't reach anything in it. Take a screenshot of the window, then click "
                "the button with computer_action at the point you see it in that image, or use keys (enter, esc, tab).")
    return (f"Control not found: no control named {what} in {title}. Take a screenshot: it lists the named controls "
            "Windows reports with their points. If the button isn't listed, click it with computer_action at the point "
            "you see it in the image.")


def _find_controls(window, control_name: Optional[str], control_type: Optional[str], automation_id: Optional[str], limit: int):
    kwargs = {}
    if control_name:
        kwargs["title"] = control_name
    if control_type:
        kwargs["control_type"] = control_type
    if automation_id:
        kwargs["automation_id"] = automation_id

    ctrls = []
    try:
        if kwargs:
            ctrls = window.descendants(**kwargs) or []
        else:
            ctrls = window.descendants() or []
    except Exception:
        ctrls = []

    return (ctrls or [])[: max(1, int(limit))]


@tool(args_schema=DesktopFindControlArgs, description="Find UI controls in a target window using Windows UI Automation.")
def desktop_find_control(
    window_title: str,
    control_name: Optional[str] = None,
    control_type: Optional[str] = None,
    automation_id: Optional[str] = None,
    limit: int = 8,
) -> str:
    err = _require_desktop_automation()
    if err:
        return err

    Desktop = _get_desktop_backend()
    if Desktop is None:
        return "pywinauto is not available. Please install pywinauto."

    try:
        desk = Desktop(backend="uia")
        win = _find_window_by_title_substring(desk, window_title)
        if win is None:
            return "Window not found."

        ctrls = _find_controls(win, control_name, control_type, automation_id, limit)
        if not ctrls:
            return "No matching controls found."

        lines = []
        for i, c in enumerate(ctrls, 1):
            try:
                name = (c.window_text() or "").strip()
                ctype = getattr(c, "control_type", lambda: "")()
                aid = getattr(getattr(c, "element_info", None), "automation_id", None)
                rect = ""
                try:
                    rect = _safe_rect_str(c.rectangle())
                except Exception:
                    rect = ""
                lines.append(f"{i}. name={name!r} type={ctype!r} automation_id={aid!r} rect={rect}")
            except Exception:
                continue
        return "\n".join(lines)
    except Exception as e:
        return f"Failed to find controls: {str(e)}"


class DesktopClickArgs(BaseModel):
    window_title: str = Field(..., validation_alias=AliasChoices("window_title", "window", "app", "title"))
    control_name: Optional[str] = Field(default=None, validation_alias=AliasChoices("control_name", "control", "name"))
    control_type: Optional[str] = Field(default=None, validation_alias=AliasChoices("control_type", "type"))
    automation_id: Optional[str] = Field(default=None, validation_alias=AliasChoices("automation_id", "auto_id", "id"))
    dry_run: bool = Field(default=False, validation_alias=AliasChoices("dry_run", "preview"))


@tool(args_schema=DesktopClickArgs, description="Click a UI control inside a window (supports dry_run preview).")
def desktop_click(
    window_title: str,
    control_name: Optional[str] = None,
    control_type: Optional[str] = None,
    automation_id: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    err = _require_desktop_automation()
    if err:
        return err

    Desktop = _get_desktop_backend()
    if Desktop is None:
        return "pywinauto is not available. Please install pywinauto."

    try:
        desk = Desktop(backend="uia")
        win = _find_window_by_title_substring(desk, window_title)
        if win is None:
            return "Window not found."
        ctrls = _find_controls(win, control_name, control_type, automation_id, limit=1)
        if not ctrls:
            return _control_not_found(win, control_name or automation_id)
        c = ctrls[0]
        name = (c.window_text() or "").strip()
        ctype = getattr(c, "control_type", lambda: "")()
        aid = getattr(getattr(c, "element_info", None), "automation_id", None)
        rect_obj = None
        rect_str = ""
        try:
            rect_obj = c.rectangle()
            rect_str = _safe_rect_str(rect_obj)
        except Exception:
            rect_obj = None
            rect_str = ""

        if dry_run:
            return f"Preview: click control name={name!r} type={ctype!r} automation_id={aid!r} rect={rect_str} in window={window_title!r}"

        try:
            win.set_focus()
        except Exception:
            pass

        try:
            c.click_input()
            return "Clicked."
        except Exception:
            try:
                import pyautogui  # type: ignore

                if rect_obj is None:
                    return "Click failed."
                x, y = _rect_center(rect_obj)
                if x <= 0 and y <= 0:
                    return "Click failed."
                pyautogui.click(x, y)
                return "Clicked."
            except Exception as e:
                return f"Click failed: {str(e)}"
    except Exception as e:
        return f"Click failed: {str(e)}"


class DesktopTypeArgs(BaseModel):
    window_title: str = Field(..., validation_alias=AliasChoices("window_title", "window", "app", "title"))
    text: str = Field(..., validation_alias=AliasChoices("text", "value", "input"))
    control_name: Optional[str] = Field(default=None, validation_alias=AliasChoices("control_name", "control", "name"))
    control_type: Optional[str] = Field(default=None, validation_alias=AliasChoices("control_type", "type"))
    automation_id: Optional[str] = Field(default=None, validation_alias=AliasChoices("automation_id", "auto_id", "id"))
    append: bool = Field(default=False, validation_alias=AliasChoices("append", "add"))
    dry_run: bool = Field(default=False, validation_alias=AliasChoices("dry_run", "preview"))


@tool(args_schema=DesktopTypeArgs, description="Type text into a UI control inside a window (supports dry_run preview).")
def desktop_type_text(
    window_title: str,
    text: str,
    control_name: Optional[str] = None,
    control_type: Optional[str] = None,
    automation_id: Optional[str] = None,
    append: bool = False,
    dry_run: bool = False,
) -> str:
    err = _require_desktop_automation()
    if err:
        return err

    Desktop = _get_desktop_backend()
    if Desktop is None:
        return "pywinauto is not available. Please install pywinauto."

    payload = (text or "")
    if payload == "":
        return "No text provided."

    try:
        desk = Desktop(backend="uia")
        win = _find_window_by_title_substring(desk, window_title)
        if win is None:
            return "Window not found."
        ctrls = _find_controls(win, control_name, control_type, automation_id, limit=1)
        if not ctrls:
            return _control_not_found(win, control_name or automation_id)
        c = ctrls[0]
        name = (c.window_text() or "").strip()
        ctype = getattr(c, "control_type", lambda: "")()
        aid = getattr(getattr(c, "element_info", None), "automation_id", None)
        rect_str = ""
        try:
            rect_str = _safe_rect_str(c.rectangle())
        except Exception:
            rect_str = ""

        if dry_run:
            preview_text = payload
            if len(preview_text) > 120:
                preview_text = preview_text[:120].rstrip() + "…"
            return f"Preview: type text={preview_text!r} append={append} into control name={name!r} type={ctype!r} automation_id={aid!r} rect={rect_str} in window={window_title!r}"

        try:
            win.set_focus()
        except Exception:
            pass

        try:
            c.set_focus()
        except Exception:
            pass

        try:
            if append:
                try:
                    from pywinauto.keyboard import send_keys  # type: ignore

                    send_keys("{END}")
                except Exception:
                    pass

            if hasattr(c, "set_edit_text"):
                if append:
                    try:
                        existing = ""
                        try:
                            existing = c.window_text() or ""
                        except Exception:
                            existing = ""
                        c.set_edit_text(existing + payload)
                        return "Typed."
                    except Exception:
                        pass
                c.set_edit_text(payload)
                return "Typed."

            try:
                c.click_input()
            except Exception:
                pass

            from pywinauto.keyboard import send_keys  # type: ignore

            send_keys(payload, with_spaces=True)
            return "Typed."
        except Exception:
            try:
                import pyautogui  # type: ignore

                pyautogui.typewrite(payload)
                return "Typed."
            except Exception as e:
                return f"Type failed: {str(e)}"
    except Exception as e:
        return f"Type failed: {str(e)}"


class DesktopActivateWindowArgs(BaseModel):
    window_title: str = Field(..., validation_alias=AliasChoices("window_title", "window", "app", "title"))
    dry_run: bool = Field(default=False, validation_alias=AliasChoices("dry_run", "preview"))


@tool(args_schema=DesktopActivateWindowArgs, description="Activate/focus a window by title (supports dry_run preview).")
def desktop_activate_window(window_title: str, dry_run: bool = False) -> str:
    err = _require_desktop_automation()
    if err:
        return err

    Desktop = _get_desktop_backend()
    if Desktop is None:
        return "pywinauto is not available. Please install pywinauto."

    try:
        desk = Desktop(backend="uia")
        win = _find_window_by_title_substring(desk, window_title)
        if win is None:
            return "Window not found."
        title = (win.window_text() or "").strip() or window_title

        if dry_run:
            return f"Preview: activate window title={title!r}"

        try:
            if hasattr(win, "restore"):
                try:
                    win.restore()
                except Exception:
                    pass
            win.set_focus()
        except Exception:
            pass
        return f"Activated window: {title}"
    except Exception as e:
        return f"Activate failed: {str(e)}"


class DesktopSendHotkeyArgs(BaseModel):
    hotkey: str = Field(..., validation_alias=AliasChoices("hotkey", "keys", "combo"))
    window_title: Optional[str] = Field(default=None, validation_alias=AliasChoices("window_title", "window", "app", "title"))
    dry_run: bool = Field(default=False, validation_alias=AliasChoices("dry_run", "preview"))


def _parse_hotkey_combo(combo: str) -> list[str]:
    raw = (combo or "").strip().lower()
    if not raw:
        return []
    raw = raw.replace(" ", "")
    parts = [p for p in raw.split("+") if p]
    mapped = []
    for p in parts:
        if p in {"control", "ctl"}:
            p = "ctrl"
        if p in {"windows", "win"}:
            p = "win"
        if p in {"escape"}:
            p = "esc"
        mapped.append(p)
    return mapped


@tool(args_schema=DesktopSendHotkeyArgs, description="Send a hotkey combo like ctrl+l or alt+f4 (supports dry_run preview).")
def desktop_send_hotkey(hotkey: str, window_title: Optional[str] = None, dry_run: bool = False) -> str:
    err = _require_desktop_automation()
    if err:
        return err

    keys = _parse_hotkey_combo(hotkey)
    if not keys:
        return "Invalid hotkey. Use a format like ctrl+l or alt+f4."

    display = "+".join(keys)
    if dry_run:
        if window_title:
            return f"Preview: activate window={window_title!r}, then send hotkey={display}"
        return f"Preview: send hotkey={display}"

    if window_title:
        try:
            _ = desktop_activate_window(window_title=window_title, dry_run=False)
        except Exception:
            pass

    try:
        import pyautogui  # type: ignore

        pyautogui.hotkey(*keys)
        return f"Sent hotkey: {display}"
    except Exception as e:
        return f"Hotkey failed: {str(e)}"


def _clamp_vision_summary(text: str, max_chars: int = 700) -> str:
    s = (text or "").strip()
    if not s:
        return ""

    s = re.sub(r"^the image depicts\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^in summary[:,\s-]*", "", s, flags=re.IGNORECASE)

    # Remove common markdown formatting produced by VLMs.
    s = re.sub(r"\*\*(.*?)\*\*", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)

    raw_lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    lines = []
    for ln in raw_lines:
        ln = re.sub(r"^#{1,6}\s*", "", ln)
        ln = re.sub(r"\s+", " ", ln).strip()
        if ln:
            lines.append(ln)

    bullet_re = re.compile(r"^(?:[-*]|\d+[\.)])\s+")
    bullets = [ln for ln in lines if bullet_re.match(ln)]
    bullets = bullets[:3]

    intro = ""
    for ln in lines:
        if not bullet_re.match(ln):
            intro = ln
            break

    out_lines = []
    if intro:
        out_lines.append(intro)

    for b in bullets:
        b = re.sub(r"^\d+[\.)]\s+", "- ", b)
        out_lines.append(b)

    out = "\n".join(out_lines) if out_lines else " ".join(lines)
    out = out.strip()

    if len(out) <= max_chars:
        return out

    head = out[:max_chars].rstrip()
    for sep in (". ", "; ", ": ", ", ", " "):
        cut = head.rfind(sep)
        if cut >= max(40, max_chars // 3):
            return head[:cut].rstrip(" ,;:") + "…"
    return head.rstrip(" ,;:") + "…"


def _split_live_desktop_context(t: str) -> tuple[str, str]:
    s = (t or "").strip()
    if not s:
        return "", ""

    marker = "live desktop context:"
    low = s.lower()
    idx = low.find(marker)
    if idx == -1:
        return s, ""

    q = s[:idx].strip()
    ctx = s[idx + len(marker):].strip()
    return q, ctx


def _resize_for_vision(img: "np.ndarray", max_dim: int = 1024) -> "np.ndarray":
    try:
        h, w = img.shape[:2]
        if h <= 0 or w <= 0:
            return img
        m = max(h, w)
        if m <= max_dim:
            return img
        scale = float(max_dim) / float(m)
        nh = max(1, int(round(h * scale)))
        nw = max(1, int(round(w * scale)))
        return cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    except Exception:
        return img


def _encode_image_b64(img: "np.ndarray") -> str:
    """Encode an image to a compact JPEG base64 string for vision models."""
    try:
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ok:
            ok, buf = cv2.imencode(".png", img)
        if not ok:
            return ""
        return base64.b64encode(buf.tobytes()).decode("utf-8")
    except Exception:
        return ""


class SportsLiveArgs(BaseModel):
    query: str = Field(description="Sports subject, team, or competition request")
    operation: Literal[
        "schedule", "live_scores", "standings", "results",
        "team_next_event", "competition_next_event", "odds",
    ] = Field(default="live_scores", description="Exact structured sports operation")


class WeatherLiveArgs(BaseModel):
    location: str = Field(description="City or location whose current weather should be retrieved")


@tool(
    args_schema=SportsLiveArgs,
    description=(
        "Live and recent scores, schedules, results and standings for a team or league (NBA, NFL, MLB, NHL, "
        "college, Premier League and other soccer, F1, UFC), from ESPN. Shows a score card. Pass the team or "
        "league in query; betting lines appear when available."
    ),
)
def sports_live(query: str, operation: str = "live_scores") -> str:
    """Scores, schedules and standings from ESPN (keyless); The Odds API only for odds when a key is set."""
    try:
        from agent.sports_data import get_sports_data_client

        client = get_sports_data_client()
        if operation == "odds" and client.available:
            result = client.query(query or "", operation=operation)
        else:
            # ESPN's public feeds: no key, any team or league name.
            from agent.sports_espn import query as espn_query

            result = espn_query(query or "", operation=operation)
        return result.as_tool_text()
    except Exception as exc:
        logger.exception("sports_live provider request failed")
        return (
            "[SPORTS_LIVE] ok=false execution_status=error "
            "result_state=provider_unavailable provider=sports_live retryable=false\n"
            "DETAIL: the structured sports provider request failed safely\n"
            "NEXT_ACTION: use an allowed grounded web_search fallback when available."
        )


@tool(
    args_schema=WeatherLiveArgs,
    description=(
        "Current weather from the structured Open-Meteo geocoding and forecast APIs. "
        "Prefer this over web_search when a location is known."
    ),
)
def weather_live(location: str) -> str:
    """Keyless structured current weather with bounded network responses."""
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen

    place = str(location or "").strip()
    if not place:
        return "[WEATHER_LIVE] ok=false error=missing_location"

    def _read_json(url: str) -> dict[str, Any]:
        request = Request(url, headers={"Accept": "application/json", "User-Agent": "EchoSpeak/8.0"})
        with urlopen(request, timeout=8) as response:
            body = response.read(512_001)
        if len(body) > 512_000:
            raise ValueError("weather response exceeded 512 KB")
        payload = json.loads(body.decode("utf-8")) if body else {}
        if not isinstance(payload, dict):
            raise ValueError("weather response was not an object")
        return payload

    try:
        geo = _read_json(
            "https://geocoding-api.open-meteo.com/v1/search?"
            + urlencode({"name": place, "count": 1, "language": "en", "format": "json"})
        )
        rows = geo.get("results") or []
        if not rows or not isinstance(rows[0], dict):
            return f"[WEATHER_LIVE] ok=false error=location_not_found location={place}"
        match = rows[0]
        latitude = float(match["latitude"])
        longitude = float(match["longitude"])
        us = str(match.get("country_code") or "").upper() in {"US", "PR", "GU", "LR"}
        forecast = _read_json(
            "https://api.open-meteo.com/v1/forecast?"
            + urlencode({
                "latitude": latitude,
                "longitude": longitude,
                "current": (
                    "temperature_2m,apparent_temperature,relative_humidity_2m,"
                    "precipitation,weather_code,wind_speed_10m"
                ),
                "hourly": "temperature_2m,weather_code,precipitation_probability",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "forecast_days": 7,
                "forecast_hours": 24,
                "temperature_unit": "fahrenheit" if us else "celsius",
                "wind_speed_unit": "mph" if us else "kmh",
                "timezone": "auto",
            })
        )
        current = forecast.get("current")
        if not isinstance(current, dict):
            raise ValueError("forecast did not include current conditions")

        def _to_c(value: Any) -> Any:
            return round((float(value) - 32) * 5 / 9, 1) if us and isinstance(value, (int, float)) else value

        hourly_raw = forecast.get("hourly") or {}
        hourly = [
            {"time": t, "temp": temp, "code": code, "precip": pp}
            for t, temp, code, pp in zip(
                hourly_raw.get("time") or [], hourly_raw.get("temperature_2m") or [],
                hourly_raw.get("weather_code") or [], hourly_raw.get("precipitation_probability") or [],
            )
        ][:24]
        daily_raw = forecast.get("daily") or {}
        daily = [
            {"date": d, "max": hi, "min": lo, "code": code, "precip": pp}
            for d, hi, lo, code, pp in zip(
                daily_raw.get("time") or [], daily_raw.get("temperature_2m_max") or [],
                daily_raw.get("temperature_2m_min") or [], daily_raw.get("weather_code") or [],
                daily_raw.get("precipitation_probability_max") or [],
            )
        ]
        unit = "F" if us else "C"
        place_label = ", ".join(x for x in (match.get("name") or place, match.get("admin1") or "", match.get("country") or "") if x)
        result = {
            "ok": True,
            "source": "open-meteo",
            "location": {
                "name": match.get("name") or place,
                "admin1": match.get("admin1") or "",
                "country": match.get("country") or "",
                "latitude": latitude,
                "longitude": longitude,
            },
            "observed_at": current.get("time"),
            "timezone": forecast.get("timezone"),
            "unit": unit,
            "temperature": current.get("temperature_2m"),
            "temperature_c": _to_c(current.get("temperature_2m")),
            "apparent_temperature_c": _to_c(current.get("apparent_temperature")),
            "relative_humidity_percent": current.get("relative_humidity_2m"),
            "precipitation_mm": current.get("precipitation"),
            "weather_code": current.get("weather_code"),
            "wind_speed": current.get("wind_speed_10m"),
            "wind_unit": "mph" if us else "km/h",
            "daily_forecast": [
                f"{row['date']}: {row['min']}-{row['max']}°{unit}, code {row['code']}, rain {row['precip']}%" for row in daily
            ],
            "weather_codes": "0 clear, 1-3 partly cloudy, 45/48 fog, 51-57 drizzle, 61-67 rain, 71-77 snow, 80-82 showers, 95-99 thunderstorm",
        }
        try:
            from agent.lean.widgets import attach, now_label

            attach({"type": "weather", "data": {
                "location": place_label,
                "units": unit,
                "current": {
                    "temp": current.get("temperature_2m"), "feels": current.get("apparent_temperature"),
                    "code": current.get("weather_code"), "humidity": current.get("relative_humidity_2m"),
                    "wind": current.get("wind_speed_10m"), "wind_unit": "mph" if us else "km/h",
                },
                "hourly": hourly,
                "daily": daily,
                "as_of": now_label(),
                "source": "Open-Meteo",
            }})
        except Exception:
            logger.debug("weather widget skipped", exc_info=True)
        return "[WEATHER_LIVE] " + json.dumps(result, ensure_ascii=False, sort_keys=True)
    except Exception as exc:
        return f"[WEATHER_LIVE] ok=false error={type(exc).__name__}: {exc}"


@tool(args_schema=WebSearchArgs, description="Search the web for current information.")
def web_search(
    query: str,
    objective: str = "",
    local_first: bool = False,
    freshness: str = "",
) -> str:
    """Search the web via pluggable providers (DuckDuckGo default; optional Tavily/Brave).

    Free-path engineering: news channel, query variants, empty-result retry,
    thin-snippet URL extract. Cascade controlled by WEB_SEARCH_PROVIDER.
    """
    try:
        from urllib.parse import urlparse
        from agent.web_search_providers import (
            SearchProviderResult,
            describe_search_failure,
            format_hits_for_tool,
            run_web_search,
        )

        def _split_queries(q: str) -> list:
            raw = (q or "").strip()
            if not raw:
                return []
            if "\n" in raw:
                parts = [p.strip() for p in raw.splitlines() if p.strip()]
            elif re.search(r"\sOR\s", raw, flags=re.IGNORECASE):
                parts = [p.strip() for p in re.split(r"\s+OR\s+", raw, flags=re.IGNORECASE) if p.strip()]
                if len(parts) <= 1:
                    parts = [raw]
            else:
                parts = [raw]
            out, seen = [], set()
            for p in parts:
                if p.lower() in seen:
                    continue
                seen.add(p.lower())
                out.append(p)
                if len(out) >= 4:
                    break
            return out

        blocked_domains = set(
            str(d).strip().lower().lstrip(".")
            for d in (getattr(config, "web_search_blocked_domains", None) or [])
            if str(d).strip()
        )

        def _url_is_blocked(url: str) -> bool:
            if not blocked_domains:
                return False
            try:
                host = (urlparse(url).netloc or "").lower()
            except Exception:
                return False
            if not host:
                return False
            if ":" in host:
                host = host.split(":", 1)[0]
            host = host.lstrip(".")
            if host.startswith("www."):
                host = host[4:]
            for d in blocked_domains:
                if host == d or host.endswith("." + d):
                    return True
            return False

        queries = _split_queries(query)
        if not queries:
            return "No search results found."

        merged_hits = []
        errors = []
        providers_used = []

        # Search discovery is read-only and has no shared TaskRun/ToolRun
        # authority.  Independent query variants may therefore run in
        # parallel inside this one governed ToolRun, while their results are
        # consumed in original query order for deterministic evidence.
        search_results = []
        if len(queries) == 1:
            search_results = [run_web_search(queries[0], config=config, enrich_extract=True, max_hits=10)]
        else:
            from concurrent.futures import ThreadPoolExecutor

            configured_limit = max(1, int(getattr(config, "research_max_concurrency", 4) or 4))
            with ThreadPoolExecutor(max_workers=min(configured_limit, len(queries))) as executor:
                futures = [
                    executor.submit(run_web_search, q, config=config, enrich_extract=True, max_hits=10)
                    for q in queries
                ]
                search_results = [future.result() for future in futures]

        lists = []
        for res in search_results:
            if res.provider:
                providers_used.append(res.provider)
            errors.extend(res.errors or [])
            kept = [h for h in res.hits if not _url_is_blocked(h.url)]
            merged_hits.extend(kept)
            lists.append(kept)

        # Several queries: fuse and rank their results together (agent/search_rank.py) instead of
        # listing the first query's results first.
        from agent.search_rank import rank_hits
        deduped = rank_hits(query, lists, limit=12) if len(lists) > 1 else [h for h in lists[0]][:12] if lists else []

        if not deduped:
            if errors:
                return describe_search_failure(errors)
            return "No search results found."

        result = SearchProviderResult(
            hits=deduped,
            provider=",".join(dict.fromkeys(providers_used)) or "unknown",
            errors=errors[:5],
            queries_used=queries,
        )
        source_ids = []
        from agent.research_notebook import ResearchNotebook, current_session
        from agent.safe_web_retrieval import SafeWebRetrievalError
        if current_session():
            book = ResearchNotebook()
            for hit in result.hits:
                try:
                    source_ids.append(book.retain(current_session(), url=hit.url, title=hit.title,
                        text=hit.snippet + "\n" + hit.extract, metadata={"query": hit.query, "date": hit.date}))
                except (ValueError, SafeWebRetrievalError):
                    source_ids.append("")
        # No source chips for search results: they're leads, not support. Chips come from pages
        # actually read and judged usable (safe_web_fetch).
        return format_hits_for_tool(result, multi_query=len(queries) > 1) + (
            "\nNotebook source IDs (search leads, not inspected pages): " + ", ".join(source_ids) if source_ids else "")
    except Exception as e:
        logger.error(f"Web search failed: {e}")
        from agent.web_search_providers import describe_search_failure

        return describe_search_failure([str(e)])


@tool(args_schema=AnalyzeScreenArgs, description="Capture the screen, run OCR, and return relevant text.")
def analyze_screen(context: str = "") -> str:
    """
    Capture the screen, perform OCR, and analyze the content.

    Args:
        context: Additional context about what to look for.

    Returns:
        OCR text content from the screen.
    """
    if not VISION_AVAILABLE or not CV2_AVAILABLE:
        return "Screen analysis is not available. Please ensure OpenCV and Pillow are installed."

    try:
        logger.info("Capturing screen for analysis")

        screen_image = capture_screen()
        if screen_image is None:
            from io_module.vision import last_capture_error

            return "Failed to capture screen: " + last_capture_error() if last_capture_error() else "Failed to capture screen."

        # Desktop screenshots can be very large; downscale to improve VLM reliability.
        screen_image = _resize_for_vision(screen_image, max_dim=1024)

        ocr_text = perform_ocr(screen_image)

        if not ocr_text or not ocr_text.strip():
            return "No text detected on screen."

        if context:
            relevant_text = f"Context: {context}\n\nScreen Text:\n{ocr_text}"
        else:
            relevant_text = ocr_text

        logger.info(f"Screen analysis complete: {len(ocr_text)} characters found")
        return relevant_text

    except Exception as e:
        logger.error(f"Screen analysis failed: {e}")
        return f"Screen analysis failed: {str(e)}"


@tool
def get_system_time() -> str:
    """
    Get the current system time and date.

    Returns:
        Formatted current date and time.
    """
    from datetime import datetime

    now = datetime.now()
    return now.strftime("%Y-%m-%d %H:%M:%S")


class CalculateArgs(BaseModel):
    expression: str = Field(
        ...,
        validation_alias=AliasChoices("expression", "expr", "equation", "input"),
        description="Mathematical expression to evaluate.",
    )


@tool(args_schema=CalculateArgs)
def calculate(expression: str) -> str:
    """
    Perform a mathematical calculation.

    Args:
        expression: Mathematical expression to evaluate.

    Returns:
        Result of the calculation.
    """
    try:
        return _format_number(_safe_math(str(expression or "")))
    except Exception as e:
        return f"Calculation error: {str(e)}"


_MATH_FUNCS = {
    "abs": abs, "max": max, "min": min, "round": round, "sum": lambda *a: sum(a[0] if len(a) == 1 else a),
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin,
    "acos": math.acos, "atan": math.atan, "log": math.log, "log10": math.log10, "log2": math.log2,
    "exp": math.exp, "floor": math.floor, "ceil": math.ceil, "factorial": math.factorial,
    "pow": None,  # handled as the ** operator so the same limits apply
}
_MATH_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
_MAX_NUMBER = 10 ** 100
_MAX_EXPONENT = 1000


def _safe_math(expression: str) -> float | int:
    """Evaluate arithmetic without eval(): numbers, + - * / // % **, and a few math functions.

    eval() with empty builtins is escapable (``().__class__.__mro__...``), and this tool is
    reachable from guest channels and from prompt-injected text.
    """
    import ast
    import operator

    if len(expression) > 500:
        raise ValueError("expression is too long")
    binops = {
        ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
    }

    def check(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("only numbers are allowed")
        if isinstance(value, int) and abs(value) > _MAX_NUMBER:
            raise ValueError("number is too large")
        return value

    def power(base, exponent):
        if abs(exponent) > _MAX_EXPONENT:
            raise ValueError("exponent is too large")
        return check(operator.pow(base, exponent))

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return check(node.value)
        if isinstance(node, ast.Name) and node.id in _MATH_CONSTS:
            return _MATH_CONSTS[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = ev(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and type(node.op) in binops:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow):
                return power(left, right)
            return check(binops[type(node.op)](left, right))
        if isinstance(node, (ast.List, ast.Tuple)):
            return [ev(item) for item in node.elts]
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _MATH_FUNCS
                and not node.keywords):
            args = [ev(arg) for arg in node.args]
            if node.func.id == "pow":
                if len(args) != 2:
                    raise ValueError("pow takes two numbers")
                return power(*args)
            if node.func.id == "factorial" and (not args or args[0] > 1000):
                raise ValueError("factorial argument is too large")
            return check(_MATH_FUNCS[node.func.id](*args))
        raise ValueError(f"unsupported expression: {type(node).__name__}")

    return ev(ast.parse(expression.strip(), mode="eval"))


def _format_number(value) -> str:
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return str(value)


class YouTubeTranscriptArgs(BaseModel):
    url: str = Field(
        ...,
        validation_alias=AliasChoices("url", "video_url", "link"),
        description="YouTube video URL.",
    )
    language: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("language", "lang"),
        description="Optional language code (e.g., 'en').",
    )


def _extract_youtube_video_id(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""

    m = re.search(r"(?:youtu\.be/)([A-Za-z0-9_-]{6,})", u)
    if m:
        return m.group(1)
    m = re.search(r"[?&]v=([A-Za-z0-9_-]{6,})", u)
    if m:
        return m.group(1)
    m = re.search(r"/shorts/([A-Za-z0-9_-]{6,})", u)
    if m:
        return m.group(1)
    m = re.search(r"/embed/([A-Za-z0-9_-]{6,})", u)
    if m:
        return m.group(1)
    return ""


@tool(args_schema=YouTubeTranscriptArgs, description="Fetch a YouTube video transcript as plain text.")
def youtube_transcript(url: str, language: Optional[str] = None) -> str:
    try:
        from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore
    except Exception:
        return "YouTube transcript is not available. Please install youtube-transcript-api."

    video_id = _extract_youtube_video_id(url)
    if not video_id:
        return "Invalid YouTube URL."

    try:
        langs = [language] if (language or "").strip() else None
        if langs is None:
            items = YouTubeTranscriptApi.get_transcript(video_id)
        else:
            items = YouTubeTranscriptApi.get_transcript(video_id, languages=langs)
        text = " ".join([(x.get("text") or "").strip() for x in (items or []) if (x.get("text") or "").strip()])
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return "No transcript text was returned."
        if len(text) > 20000:
            return text[:20000].rstrip() + "…"
        return text
    except Exception as e:
        return f"Failed to fetch transcript: {str(e)}"


class BrowseTaskArgs(BaseModel):
    url: str = Field(
        ...,
        validation_alias=AliasChoices("url", "link", "website"),
        description="The URL to browse.",
    )
    task: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("task", "goal", "instructions"),
        description="Optional task/instructions for the browsing operation.",
    )


class SafeWebFetchArgs(BaseModel):
    url: str = Field(
        ...,
        validation_alias=AliasChoices("url", "link", "source_url"),
        description="A public HTTP or HTTPS source URL discovered during research.",
    )
    objective: str = Field(
        default="",
        validation_alias=AliasChoices("objective", "goal", "question"),
        description="The unresolved information field this page should help answer.",
    )
    max_text_chars: int = Field(default=24000, ge=1000, le=40000)


@tool(
    args_schema=SafeWebFetchArgs,
    description=(
        "Safely fetch and extract a public webpage without browser cookies or interaction. "
        "Use after search discovery when snippets do not contain the requested information. "
        "Returns visible text plus bounded JSON-LD, microdata/RDFa attributes, metadata, and tables."
    ),
)
def safe_web_fetch(url: str, objective: str = "", max_text_chars: int = 24000) -> str:
    """Read one public source, the way it's meant to be read (agent/source_router.py).

    A source with an official API (GitHub pull requests, issues, releases, commits, files;
    PyPI; npm; Reddit threads) is read through that API; anything else is fetched as a page.
    Either way the result is graded (JavaScript-only, login wall, blocked, not found, thin,
    stale, off-topic for the objective), so a page that loaded isn't mistaken for evidence.
    """
    import json as _json

    from agent import source_router
    from agent.safe_web_retrieval import SafePageResult, SafeWebRetrievalError, fetch_public_page

    try:
        plan = source_router.resolve(url)
        fallback_note = ""
        result = None
        if plan.kind != "page":
            try:
                doc = source_router.fetch_structured(plan)
                result = SafePageResult(
                    url=url, final_url=doc.url, title=doc.title, text=doc.text,
                    links=[{"url": item["url"], "title": item["title"]} for item in doc.items if item.get("url")][:30],
                    metadata={"source": doc.source, "published": doc.published}, content_type="application/json",
                    status_code=200,
                )
                published = doc.published
            except source_router.StructuredUnavailable as exc:
                fallback_note = f"The {plan.kind.replace('_', ' ')} API couldn't answer ({exc}), so the page itself was read."
        if result is None:
            result = fetch_public_page(url, max_text_chars=100000)
            published = source_router.published_date(metadata=result.metadata, json_ld=result.json_ld,
                                                      last_modified=result.last_modified)
        quality = source_router.assess(title=result.title, text=result.text, objective=objective, published=published,
                                       structured=result.metadata.get("source", "page") != "page")
        quality["source"] = result.metadata.get("source", "page")
        usable = quality["status"] == "ok" and (not objective or quality.get("relevance", 1.0) >= 0.2)
        from agent.research_notebook import ResearchNotebook, current_session
        source_id = ""
        if current_session():
            source_id = ResearchNotebook().retain(current_session(), url=result.final_url, title=result.title,
                text=result.text, inspected=quality["status"] == "ok", metadata={"links": result.links[:60], "objective": objective,
                    "retrieved_at": result.retrieved_at, "content_type": result.content_type, "quality": quality})
        total_chars = len(result.text)
        # Hundreds of navigation links drown a small model; keep the ones that match the objective.
        links = result.links
        if len(links) > 20:
            from agent.search_rank import coverage
            links = sorted(links, key=lambda link: -coverage(objective, f"{link.get('title', '')} {link.get('url', '')}"))[:20] \
                if objective else links[:20]
        result = result.model_copy(update={"text": result.text[:max_text_chars], "links": links})
        if usable:
            try:
                from agent.lean.widgets import attach

                # Source chips show pages that can support the answer, not every page that was opened.
                attach({"type": "citations", "data": {"items": [{"title": result.title, "url": result.final_url or result.url}]}})
            except Exception:
                logger.debug("citation widget skipped", exc_info=True)
        note = " ".join(part for part in (fallback_note, source_router.retrieval_note(quality)) if part)
        return (result.tool_text()
                + f"\nquality={_json.dumps(quality, sort_keys=True)}"
                + (f"\nnote={note}" if note else "")
                + (f"\nsource_id={source_id}; total_chars={total_chars}. "
                   "Use research_notebook read with offset to read later passages." if source_id else ""))
    except SafeWebRetrievalError as exc:
        return (
            "execution_status=error\nresult_state=insufficient_evidence\n"
            f"safe_fetch_error={exc.code}: {exc}"
        )
    except Exception as exc:
        return (
            "execution_status=error\nresult_state=insufficient_evidence\n"
            f"safe_fetch_error={type(exc).__name__}: {exc}"
        )


@tool(args_schema=BrowseTaskArgs, description="Browse a URL with Playwright and return extracted page text.")
def browse_task(url: str, task: Optional[str] = None) -> str:
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_playwright", False):
        return "System actions are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_PLAYWRIGHT=true, then restart the API."

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except Exception:
        return "Playwright is not available. Please install playwright and run 'playwright install'."

    target = (url or "").strip().strip("\"' ")
    if not target:
        return "Invalid URL."
    if target.startswith("www."):
        target = "https://" + target
    if not re.match(r"^https?://", target, flags=re.IGNORECASE):
        if re.match(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/\S*)?$", target, flags=re.IGNORECASE):
            target = "https://" + target
        else:
            return "Invalid URL."

    goal = (task or "").strip()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(target, wait_until="domcontentloaded", timeout=45000)
            title = ""
            try:
                title = page.title() or ""
            except Exception:
                title = ""
            try:
                body_text = page.inner_text("body")
            except Exception:
                body_text = page.content() or ""
            browser.close()

        body_text = re.sub(r"\s+", " ", (body_text or "")).strip()
        if len(body_text) > 12000:
            body_text = body_text[:12000].rstrip() + "…"

        if goal:
            return f"Title: {title}\nURL: {target}\nTask: {goal}\n\nContent:\n{body_text}"
        return f"Title: {title}\nURL: {target}\n\nContent:\n{body_text}"
    except Exception as e:
        return f"Browse failed: {str(e)}"


class DiscordWebSendArgs(BaseModel):
    url: str = Field(
        default="",
        validation_alias=AliasChoices("url", "channel_url", "dm_url", "link"),
        description="Discord channel/DM URL (ex: https://discord.com/channels/<guild>/<channel>).",
    )
    recipient: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("recipient", "to", "user", "person", "name"),
        description="Optional recipient key to resolve via DISCORD_CONTACTS_JSON / DISCORD_CONTACTS_PATH (ex: mayo).",
    )
    message: str = Field(
        ...,
        validation_alias=AliasChoices("message", "content", "text", "msg"),
        description="Message content to send.",
    )
    headless: bool = Field(
        default=False,
        validation_alias=AliasChoices("headless", "hidden"),
        description="Run browser headless. If false, the window may appear and can be used for login.",
    )


class DiscordWebReadRecentArgs(BaseModel):
    url: str = Field(
        default="",
        validation_alias=AliasChoices("url", "channel_url", "dm_url", "link"),
        description="Discord channel/DM URL (ex: https://discord.com/channels/<guild>/<channel>).",
    )
    recipient: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("recipient", "to", "user", "person", "name"),
        description="Optional recipient key to resolve via DISCORD_CONTACTS_JSON / DISCORD_CONTACTS_PATH (ex: mayo).",
    )
    limit: int = Field(
        default=20,
        ge=1,
        le=50,
        validation_alias=AliasChoices("limit", "n", "count"),
        description="Number of most recent messages to return (max 50).",
    )
    headless: bool = Field(
        default=True,
        validation_alias=AliasChoices("headless", "hidden"),
        description="Run browser headless. If false, the window may appear and can be used for login.",
    )


class DiscordContactsAddArgs(BaseModel):
    key: str = Field(
        ...,
        validation_alias=AliasChoices("key", "name", "recipient", "user", "to"),
        description="Contact key to add/update (ex: mayo).",
    )
    url: str = Field(
        default="",
        validation_alias=AliasChoices("url", "link", "dm_url", "channel_url"),
        description="Discord DM/channel URL to store for this key (ex: https://discord.com/channels/@me/<dm_id>).",
    )
    message_link: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("message_link", "message_url", "copy_link", "message"),
        description="Optional Discord 'Copy Message Link' URL. If provided, the tool will derive the channel/DM URL automatically.",
    )


class DiscordContactsDiscoverArgs(BaseModel):
    key: str = Field(
        ...,
        validation_alias=AliasChoices("key", "name", "recipient", "user", "to"),
        description="Contact name to discover (ex: mayo).",
    )
    headless: bool = Field(
        default=False,
        validation_alias=AliasChoices("headless", "hidden"),
        description="Run browser headless. If false, the window may appear and can be used for login.",
    )


@tool(args_schema=DiscordContactsAddArgs, description="Add/update a Discord contact mapping (recipient -> DM/channel URL).")
def discord_contacts_add(key: str, url: str = "", message_link: Optional[str] = None) -> str:
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_file_write", False):
        return "Discord contacts update is disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_FILE_WRITE=true, then restart the API."

    k = (key or "").strip()
    v = (url or "").strip().strip('"\' ')
    if not k:
        return "Missing contact key."

    if (message_link or "").strip() and not v:
        ml = str(message_link or "").strip().strip('"\' ')
        m = re.match(r"^https?://(?:www\.)?discord\.com/channels/([^/]+)/([^/]+)(?:/([^/?#]+))?", ml, flags=re.IGNORECASE)
        if not m:
            return "Invalid Discord message link. Expected a discord.com/channels/... URL."
        guild = (m.group(1) or "").strip()
        channel = (m.group(2) or "").strip()
        if not guild or not channel:
            return "Invalid Discord message link."
        v = f"https://discord.com/channels/{guild}/{channel}"

    if not v:
        return "Missing Discord URL (or message_link)."
    if not re.match(r"^https?://(?:www\.)?discord\.com/", v, flags=re.IGNORECASE):
        return "Invalid Discord URL. Expected a discord.com URL."

    contacts_path = (os.getenv("DISCORD_CONTACTS_PATH", "") or "").strip()
    if not contacts_path:
        root = Path(getattr(config, "artifacts_dir", "") or "").expanduser()
        if not str(root).strip():
            root = Path(DATA_DIR) / "artifacts"
        contacts_path = str(root.parent / "discord_contacts.json")

    p = Path(contacts_path).expanduser()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    data: dict = {}
    try:
        if p.exists():
            loaded = json.loads(p.read_text(encoding="utf-8") or "{}")
            if isinstance(loaded, dict):
                data = loaded
    except Exception:
        data = {}

    data[k] = v
    try:
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return f"Saved Discord contact '{k}' -> {v}"
    except Exception as e:
        return f"Failed to write contacts: {str(e)}"


@tool(args_schema=DiscordContactsDiscoverArgs, description="Discover a Discord contact automatically via Playwright by searching for the user and extracting a DM message link.")
def discord_contacts_discover(key: str, headless: bool = False) -> str:
    """Automatically discover a Discord contact by navigating Discord Web UI.

    Flow:
    1. Open Discord Web with persistent profile
    2. Check if logged in
    3. Use search (Ctrl+K) to find user
    4. Open DM channel
    5. Find a message, right-click, and extract "Copy Message Link"
    6. Derive channel URL and save to contacts

    Args:
        key: Contact name to search for.
        headless: Run browser headless.

    Returns:
        Status message with discovered URL or error.
    """
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_playwright", False):
        return "System actions are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_PLAYWRIGHT=true, then restart the API."

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except Exception:
        return "Playwright is not available. Please install playwright and run 'playwright install'."

    # Ensure Playwright browsers are installed
    _ensure_playwright_browsers()

    k = (key or "").strip()
    if not k:
        return "Missing contact name."

    root = Path(getattr(config, "artifacts_dir", "") or "").expanduser()
    if not str(root).strip():
        root = Path(DATA_DIR) / "artifacts"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    profile_dir = Path(os.getenv("DISCORD_PLAYWRIGHT_PROFILE_DIR", str(root.parent / "discord_profile"))).expanduser()
    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=bool(headless),
            )
            page = context.new_page()

            # Navigate to Discord
            page.goto("https://discord.com/app", wait_until="domcontentloaded", timeout=60000)

            # Check for login page
            try:
                if page.locator('input[name="email"]').count() > 0 or page.locator('input[type="email"]').count() > 0:
                    context.close()
                    return (
                        "Discord Web is not logged in. Re-run with headless=false, log in once in the opened browser, then retry. "
                        f"Profile dir: {profile_dir}"
                    )
            except Exception:
                pass

            # Wait for Discord to load
            try:
                page.wait_for_selector('div[class*="sidebar"]', timeout=30000)
            except Exception:
                context.close()
                return "Discord UI did not load properly. Try again or run with headless=false."

            # Open quick switcher (Ctrl+K)
            page.keyboard.press("Control+K")
            page.wait_for_timeout(500)  # Wait for quick switcher to open

            # Type the username to search directly (focus is automatically on the input)
            page.keyboard.type(k, delay=50)
            page.wait_for_timeout(1500)  # Wait for results

            # Look for user in results - try to find a DM or user entry
            # Discord's quick switcher shows users with @ prefix or DM icon
            found = False
            dm_url = None

            # Try clicking on the first result that looks like a user/DM
            try:
                # Results appear in a list - look for clickable items
                results = page.locator('div[role="option"], div[class*="result"]').all()
                for i, result in enumerate(results[:5]):  # Check first 5 results
                    text = result.inner_text(timeout=500) or ""
                    # Look for the username in the result text
                    if k.lower() in text.lower():
                        result.click()
                        found = True
                        page.wait_for_timeout(1000)
                        break
            except Exception:
                pass

            if not found:
                # Try pressing Enter to select first result
                try:
                    page.keyboard.press("Enter")
                    page.wait_for_timeout(1000)
                    found = True
                except Exception:
                    pass

            if not found:
                context.close()
                return f"Could not find user '{k}' in Discord search results."

            # Now we should be in the DM - wait for the page to navigate/render
            page.wait_for_timeout(2000)

            current_url = page.url
            if "discord.com/channels/@me/" in current_url:
                dm_url = current_url.split("?")[0].split("#")[0]  # Clean URL
            else:
                # Try to extract from the page
                try:
                    # Look for message elements and wait for at least one to be visible
                    try:
                        page.wait_for_selector('div[class*="message"]', timeout=5000)
                    except Exception:
                        pass
                        
                    messages = page.locator('div[class*="message"]').all()
                    if len(messages) == 0:
                        context.close()
                        return f"Found user '{k}' but no messages in DM. Send a message first, then retry."

                    # Right-click on the first message
                    first_msg = messages[0]
                    first_msg.click(button="right")
                    page.wait_for_timeout(1000)

                    # Look for "Copy Message Link" option in context menu
                    context_menu = page.locator('div[id*="menu"], div[class*="menu"]').first
                    try:
                        context_menu.wait_for(timeout=2000)
                    except Exception:
                        context.close()
                        return "Failed to open message context menu."

                    # Find and click "Copy Message Link"
                    copy_link_option = None
                    menu_items = context_menu.locator('div[role="menuitem"]').all()
                    for item in menu_items:
                        text = item.inner_text(timeout=200) or ""
                        if "copy message link" in text.lower():
                            copy_link_option = item
                            break

                    if copy_link_option:
                        copy_link_option.click()
                        page.wait_for_timeout(500)

                        # Read clipboard - this requires special handling
                        # Discord copies the link to clipboard, we need to read it
                        # Use a workaround: paste into a text area
                        page.evaluate("navigator.clipboard.readText().then(t => window.__discord_clipboard = t)")
                        page.wait_for_timeout(300)
                        clipboard_text = page.evaluate("window.__discord_clipboard") or ""

                        if clipboard_text and "discord.com/channels/" in clipboard_text:
                            # Parse the message link to get DM URL
                            m = re.match(r"^https?://(?:www\.)?discord\.com/channels/([^/]+)/([^/]+)", clipboard_text, flags=re.IGNORECASE)
                            if m:
                                guild = (m.group(1) or "").strip()
                                channel = (m.group(2) or "").strip()
                                dm_url = f"https://discord.com/channels/{guild}/{channel}"
                        else:
                            # Alternative: get URL from address bar after clicking message
                            dm_url = page.url.split("?")[0].split("#")[0]
                    else:
                        # Fallback: just use current URL
                        dm_url = page.url.split("?")[0].split("#")[0]
                except Exception as e:
                    context.close()
                    return f"Failed to extract message link: {str(e)}"

            context.close()

            if not dm_url or "discord.com/channels" not in dm_url:
                return f"Failed to discover DM URL for '{k}'."

            # Now save to contacts using the same logic as discord_contacts_add
            contacts_path = (os.getenv("DISCORD_CONTACTS_PATH", "") or "").strip()
            if not contacts_path:
                contacts_path = str(root.parent / "discord_contacts.json")

            p = Path(contacts_path).expanduser()
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass

            data: dict = {}
            try:
                if p.exists():
                    loaded = json.loads(p.read_text(encoding="utf-8") or "{}")
                    if isinstance(loaded, dict):
                        data = loaded
            except Exception:
                data = {}

            data[k] = dm_url
            try:
                p.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
                return f"Discovered and saved Discord contact '{k}' -> {dm_url}"
            except Exception as e:
                return f"Discovered DM URL {dm_url} but failed to save: {str(e)}"

    except Exception as e:
        return f"Discord contact discovery failed: {str(e)}"


class DiscordReadChannelArgs(BaseModel):
    channel: str = Field(
        ...,
        validation_alias=AliasChoices("channel", "channel_name", "name", "channel_id"),
        description="Discord channel name (e.g., 'general') or channel ID to read messages from.",
    )
    server: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("server", "guild", "guild_id", "server_name"),
        description="Optional server/guild name or ID. If not provided, uses the first available server.",
    )
    limit: int = Field(
        default=25,
        ge=1,
        le=100,
        validation_alias=AliasChoices("limit", "n", "count"),
        description="Number of most recent messages to return (max 100).",
    )


@tool(args_schema=DiscordReadChannelArgs, description="Read recent messages from a Discord server channel. CALL THIS TOOL whenever the user asks about Discord messages, what people are saying on Discord, or to check/read a Discord channel. The bot must be running. Parameters: channel (e.g., 'general' or 'updates'), optional server name, limit (default 25). Returns recent human messages with author names.")
def discord_read_channel(channel: str, server: Optional[str] = None, limit: int = 25) -> str:
    """
    Read recent messages from a Discord channel via the bot's direct API access.
    This works from the Web UI without needing browser automation.
    """
    # Check if Discord bot is enabled
    if not getattr(config, "allow_discord_bot", False):
        return "Discord bot is not enabled. To enable: set ALLOW_DISCORD_BOT=true and configure DISCORD_BOT_TOKEN, then restart the API."

    # Get the bot instance
    try:
        from discord_bot import get_bot
        bot = get_bot()
    except ImportError:
        return "Discord bot module not available."
    
    if bot is None or not bot.is_running():
        return "Discord bot is not running. Make sure the bot is started and connected to Discord."
    
    client = getattr(bot, "client", None)
    if client is None:
        return "Discord bot client not available."
    try:
        if hasattr(client, "is_ready") and not client.is_ready():
            return "Discord bot is still connecting. Try again in a few seconds."
    except Exception:
        pass

    try:
        import asyncio
        import discord
        import concurrent.futures

        read_timeout_seconds = 6.0

        # Find the target guild (server)
        guild = None
        if server:
            # Try to find by ID first
            if server.isdigit():
                guild = client.get_guild(int(server))
            # Then by name
            if guild is None:
                guild = next((g for g in client.guilds if (g.name or "").lower() == server.lower()), None)
        else:
            # Use first available guild
            guild = next(iter(client.guilds), None) if client.guilds else None

        if guild is None:
            available = [g.name for g in client.guilds] if client.guilds else []
            if available:
                return f"Server '{server}' not found. Available servers: {', '.join(available)}"
            return "The bot is not connected to any Discord servers."

        # Find the target channel
        target_channel = None
        channel_lower = (channel or "").lower().strip()
        
        # Remove # prefix if present
        if channel_lower.startswith("#"):
            channel_lower = channel_lower[1:]
        
        # Try to find by ID first
        if channel.isdigit():
            target_channel = guild.get_channel(int(channel))
        
        # Helper to strip emojis and special chars for fuzzy matching
        def strip_emojis(name: str) -> str:
            # Discord channel names may start with emojis/symbols like "💬-general".
            # For fuzzy matching, drop leading non-alphanumeric characters and normalize separators.
            cleaned = (name or "").lower().strip()
            cleaned = re.sub(r"^[^a-z0-9]+", "", cleaned)
            cleaned = re.sub(r"[-_]", " ", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            return cleaned
        
        # Then by exact name match
        if target_channel is None:
            for ch in guild.text_channels:
                if (ch.name or "").lower() == channel_lower:
                    target_channel = ch
                    break
        
        # Fuzzy match: channel name contains the search term
        if target_channel is None:
            for ch in guild.text_channels:
                ch_name_lower = (ch.name or "").lower()
                if channel_lower in ch_name_lower:
                    target_channel = ch
                    break
        
        # Fuzzy match: search term contains the channel name (after stripping emojis)
        if target_channel is None:
            for ch in guild.text_channels:
                stripped = strip_emojis(ch.name or "")
                if stripped and (channel_lower in stripped or stripped in channel_lower):
                    target_channel = ch
                    break
        
        # Fuzzy match: stripped channel name equals search term
        if target_channel is None:
            for ch in guild.text_channels:
                stripped = strip_emojis(ch.name or "")
                if stripped == channel_lower:
                    target_channel = ch
                    break

        if target_channel is None:
            available = [f"#{ch.name}" for ch in guild.text_channels]
            return f"Channel '{channel}' not found in server '{guild.name}'. Available channels: {', '.join(available[:10])}"

        if not isinstance(target_channel, discord.TextChannel):
            return f"'{channel}' is not a text channel."

        async def _collect_messages():
            lines = []
            max_chars = 3000
            total_chars = 0
            async for msg in target_channel.history(limit=limit, oldest_first=False):
                if getattr(msg, "author", None) is None:
                    continue
                if getattr(msg.author, "bot", False):
                    continue
                text = (msg.content or "").strip()
                if not text:
                    continue
                author = getattr(msg.author, "display_name", None) or getattr(msg.author, "name", "unknown")
                # Basic cleanup
                text_clean = re.sub(r"\s+", " ", text)
                line = f"- {author}: {text_clean}"
                lines.append(line)
                total_chars += len(line)
                if total_chars > max_chars:
                    break
            return lines

        async def _fetch_messages():
            return await asyncio.wait_for(_collect_messages(), timeout=read_timeout_seconds)

        # Run the coroutine on the Discord client's event loop.
        # The agent runs in a worker thread (via run_in_executor), so we need to
        # schedule the coroutine on the Discord client's loop using run_coroutine_threadsafe.
        # Note: client.loop is a sentinel in discord.py 2.0+, so we use bot.get_loop() instead.
        bot_loop = bot.get_loop() if bot else None
        
        if bot_loop is not None:
            try:
                if hasattr(bot_loop, "is_closed") and bot_loop.is_closed():
                    return "Discord bot event loop is unavailable right now."
                if hasattr(bot_loop, "is_running") and not bot_loop.is_running():
                    return "Discord bot loop is not running right now."
            except Exception:
                pass
            # We're in a worker thread, schedule on the bot's loop
            try:
                fut = asyncio.run_coroutine_threadsafe(_fetch_messages(), bot_loop)
                lines = fut.result(timeout=read_timeout_seconds + 1.0)
            except concurrent.futures.TimeoutError:
                try:
                    fut.cancel()
                except Exception:
                    pass
                return f"Timed out reading messages from #{target_channel.name} on '{guild.name}' after {int(read_timeout_seconds)} seconds."
            except Exception as e:
                if isinstance(e, asyncio.TimeoutError):
                    try:
                        fut.cancel()
                    except Exception:
                        pass
                    return f"Timed out reading messages from #{target_channel.name} on '{guild.name}' after {int(read_timeout_seconds)} seconds."
                logger.error(f"Discord read channel coroutine error: {e}")
                return f"Failed to read Discord channel: {str(e)}"
        else:
            # Fallback: try to get the running loop
            try:
                loop = asyncio.get_running_loop()
                fut = asyncio.run_coroutine_threadsafe(_fetch_messages(), loop)
                lines = fut.result(timeout=read_timeout_seconds + 1.0)
            except RuntimeError:
                # No running loop, create one
                lines = asyncio.run(_fetch_messages())
            except concurrent.futures.TimeoutError:
                try:
                    fut.cancel()
                except Exception:
                    pass
                return f"Timed out reading messages from #{target_channel.name} on '{guild.name}' after {int(read_timeout_seconds)} seconds."
            except Exception as e:
                if isinstance(e, asyncio.TimeoutError):
                    try:
                        fut.cancel()
                    except Exception:
                        pass
                    return f"Timed out reading messages from #{target_channel.name} on '{guild.name}' after {int(read_timeout_seconds)} seconds."
                logger.error(f"Discord read channel fallback error: {e}")
                return f"Failed to read Discord channel: {str(e)}"

        if not lines:
            return f"No recent human messages found in #{target_channel.name} on '{guild.name}'."

        return f"Recent messages in #{target_channel.name} on '{guild.name}' (most recent first):\n" + "\n".join(lines)

    except Exception as e:
        logger.error(f"Discord read channel error: {e}")
        return f"Failed to read Discord channel: {str(e)}"


class DiscordSendChannelArgs(BaseModel):
    channel: str = Field(
        ...,
        validation_alias=AliasChoices("channel", "channel_name", "name", "channel_id"),
        description="Discord channel name (e.g., 'general') or channel ID to send message to.",
    )
    message: str = Field(
        ...,
        validation_alias=AliasChoices("message", "content", "text", "msg"),
        description="Message content to send to the channel.",
    )
    server: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("server", "guild", "guild_id", "server_name"),
        description="Optional server/guild name or ID. If not provided, uses the first available server.",
    )


@tool(args_schema=DiscordSendChannelArgs, description="Send a message to a Discord server channel. CALL THIS TOOL whenever the user asks to post, send, announce, or say something on Discord. The message is sent as the bot account. Parameters: channel (e.g., 'general'), message content, optional server name.")
def discord_send_channel(channel: str, message: str, server: Optional[str] = None) -> str:
    """
    Send a message to a Discord channel via the bot's direct API access.
    This works from the Web UI without needing browser automation.
    The message is sent as the bot, not as the user's personal account.
    """
    # Check if Discord bot is enabled
    if not getattr(config, "allow_discord_bot", False):
        return "Discord bot is not enabled. To enable: set ALLOW_DISCORD_BOT=true and configure DISCORD_BOT_TOKEN, then restart the API."

    # Get the bot instance
    try:
        from discord_bot import get_bot
        bot = get_bot()
    except ImportError:
        return "Discord bot module not available."
    
    if bot is None or not bot.is_running():
        return "Discord bot is not running. Make sure the bot is started and connected to Discord."
    
    client = getattr(bot, "client", None)
    if client is None:
        return "Discord bot client not available."

    # Validate message
    msg = (message or "").strip()
    if not msg:
        return "Message content is required."
    
    if len(msg) > 2000:
        msg = msg[:1997] + "..."

    try:
        import asyncio
        import discord

        # Find the target guild (server)
        guild = None
        if server:
            # Try to find by ID first
            if server.isdigit():
                guild = client.get_guild(int(server))
            # Then by name
            if guild is None:
                guild = next((g for g in client.guilds if (g.name or "").lower() == server.lower()), None)
        else:
            # Use first available guild
            guild = next(iter(client.guilds), None) if client.guilds else None

        if guild is None:
            available = [g.name for g in client.guilds] if client.guilds else []
            if available:
                return f"Server '{server}' not found. Available servers: {', '.join(available)}"
            return "The bot is not connected to any Discord servers."

        # Find the target channel
        target_channel = None
        channel_lower = (channel or "").lower().strip()
        
        # Remove # prefix if present
        if channel_lower.startswith("#"):
            channel_lower = channel_lower[1:]
        
        # Try to find by ID first
        if channel.isdigit():
            target_channel = guild.get_channel(int(channel))
        
        # Helper to strip emojis and special chars for fuzzy matching
        def strip_emojis(name: str) -> str:
            # Discord channel names may start with emojis/symbols like "💬-general".
            # For fuzzy matching, drop leading non-alphanumeric characters and normalize separators.
            cleaned = (name or "").lower().strip()
            cleaned = re.sub(r"^[^a-z0-9]+", "", cleaned)
            cleaned = re.sub(r"[-_]", " ", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            return cleaned
        
        # Then by exact name match
        if target_channel is None:
            for ch in guild.text_channels:
                if (ch.name or "").lower() == channel_lower:
                    target_channel = ch
                    break
        
        # Fuzzy match: channel name contains the search term
        if target_channel is None:
            for ch in guild.text_channels:
                ch_name_lower = (ch.name or "").lower()
                if channel_lower in ch_name_lower:
                    target_channel = ch
                    break
        
        # Fuzzy match: search term contains the channel name (after stripping emojis)
        if target_channel is None:
            for ch in guild.text_channels:
                stripped = strip_emojis(ch.name or "")
                if stripped and (channel_lower in stripped or stripped in channel_lower):
                    target_channel = ch
                    break
        
        # Fuzzy match: stripped channel name equals search term
        if target_channel is None:
            for ch in guild.text_channels:
                stripped = strip_emojis(ch.name or "")
                if stripped == channel_lower:
                    target_channel = ch
                    break

        if target_channel is None:
            available = [f"#{ch.name}" for ch in guild.text_channels]
            return f"Channel '{channel}' not found in server '{guild.name}'. Available channels: {', '.join(available[:10])}"

        if not isinstance(target_channel, discord.TextChannel):
            return f"'{channel}' is not a text channel."

        async def _send_message():
            await target_channel.send(msg)
            return True

        # Run the coroutine on the Discord client's event loop.
        # The agent runs in a worker thread (via run_in_executor), so we need to
        # schedule the coroutine on the Discord client's loop using run_coroutine_threadsafe.
        # Note: client.loop is a sentinel in discord.py 2.0+, so we use bot.get_loop() instead.
        bot_loop = bot.get_loop() if bot else None
        
        if bot_loop is not None:
            # We're in a worker thread, schedule on the bot's loop
            import concurrent.futures
            try:
                fut = asyncio.run_coroutine_threadsafe(_send_message(), bot_loop)
                fut.result(timeout=30)
            except concurrent.futures.TimeoutError:
                fut.cancel()
                return (f"Timed out sending message to #{target_channel.name} on '{guild.name}'. It may still have been "
                        "sent: check the channel before sending it again.")
            except Exception as e:
                logger.error(f"Discord send channel coroutine error: {e}")
                err = str(e) or ""
                if "403" in err and "Missing Permissions" in err:
                    return (
                        "Failed to send Discord message: 403 Forbidden (Missing Permissions). "
                        "This happens in the Web UI too because it uses the same Discord bot API. "
                        "Fix: in your Discord server, open #"
                        f"{target_channel.name} -> Edit Channel -> Permissions, and ensure the bot role has: "
                        "View Channel, Send Messages, and Read Message History. Also check role hierarchy: the bot's role must be above any roles it needs to interact with."
                    )
                return f"Failed to send Discord message: {err}"
        else:
            # Fallback: try to get the running loop
            try:
                loop = asyncio.get_running_loop()
                import concurrent.futures
                fut = asyncio.run_coroutine_threadsafe(_send_message(), loop)
                fut.result(timeout=30)
            except RuntimeError:
                # No running loop, create one
                asyncio.run(_send_message())
            except Exception as e:
                logger.error(f"Discord send channel fallback error: {e}")
                err = str(e) or ""
                if "403" in err and "Missing Permissions" in err:
                    return (
                        "Failed to send Discord message: 403 Forbidden (Missing Permissions). "
                        "This happens in the Web UI too because it uses the same Discord bot API. "
                        "Fix: in your Discord server, open #"
                        f"{target_channel.name} -> Edit Channel -> Permissions, and ensure the bot role has: "
                        "View Channel, Send Messages, and Read Message History. Also check role hierarchy: the bot's role must be above any roles it needs to interact with."
                    )
                return f"Failed to send Discord message: {err}"

        return f"Message sent to #{target_channel.name} on '{guild.name}' via bot account."

    except Exception as e:
        logger.error(f"Discord send channel error: {e}")
        return f"Failed to send message to Discord channel: {str(e)}"


@tool(args_schema=DiscordWebReadRecentArgs, description="Read recent Discord messages from a DM or channel using Playwright browser automation. USE THIS TOOL when the user asks to read/check/view Discord messages and discord_read_channel is not available. Provide either a Discord channel/DM URL or a recipient key from saved contacts. Returns the last N messages with author and content.")
def discord_web_read_recent(url: str = "", recipient: Optional[str] = None, limit: int = 20, headless: bool = True) -> str:
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_playwright", False):
        return "System actions are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_PLAYWRIGHT=true, then restart the API."

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except Exception:
        return "Playwright is not available. Please install playwright and run 'playwright install'."

    # Ensure Playwright browsers are installed
    _ensure_playwright_browsers()

    root = Path(getattr(config, "artifacts_dir", "") or "").expanduser()
    if not str(root).strip():
        root = Path(DATA_DIR) / "artifacts"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    def _load_contacts() -> dict:
        raw_json = (os.getenv("DISCORD_CONTACTS_JSON", "") or "").strip()
        if raw_json:
            try:
                data = json.loads(raw_json)
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

        contacts_path = (os.getenv("DISCORD_CONTACTS_PATH", "") or "").strip()
        if not contacts_path:
            contacts_path = str(root.parent / "discord_contacts.json")
        try:
            p = Path(contacts_path).expanduser()
            if not p.exists():
                return {}
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    target = (url or "").strip().strip("\"' ")
    if not target:
        key = (recipient or "").strip()
        if not key:
            return (
                "Missing Discord target. Provide a channel/DM url=... or set a recipient mapping via "
                "DISCORD_CONTACTS_PATH / DISCORD_CONTACTS_JSON and call with recipient=..."
            )
        contacts = _load_contacts()
        raw = contacts.get(key)
        if raw is None:
            raw = contacts.get(key.lower())
        target = str(raw or "").strip()
        if raw is None:
            return (
                f"Unknown Discord recipient '{key}'. Add it via discord_contacts_add(key=\"{key}\", url=\"https://discord.com/channels/...\") "
                "or pass url=... directly."
            )
        if not target:
            return (
                f"Discord recipient '{key}' exists but has a blank URL in DISCORD_CONTACTS_PATH. "
                f"Update it via discord_contacts_add(key=\"{key}\", url=\"https://discord.com/channels/...\")."
            )

    try:
        limit_n = int(limit)
    except Exception:
        limit_n = 20
    limit_n = max(1, min(50, limit_n))

    profile_dir = Path(os.getenv("DISCORD_PLAYWRIGHT_PROFILE_DIR", str(root.parent / "discord_profile"))).expanduser()
    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=bool(headless),
            )
            page = context.new_page()
            page.goto(target, wait_until="domcontentloaded", timeout=60000)

            try:
                if page.locator('input[name="email"]').count() > 0 or page.locator('input[type="email"]').count() > 0:
                    context.close()
                    return (
                        "Discord Web is not logged in. Re-run with headless=false, log in once in the opened browser, then retry. "
                        f"Profile dir: {profile_dir}"
                    )
            except Exception:
                pass

            page.wait_for_timeout(1200)

            selectors = [
                'li[id^="chat-messages-"]',
                'div[class*="messageListItem"]',
                'div[class*="message"]',
            ]
            msg_locator = None
            for sel in selectors:
                try:
                    loc = page.locator(sel)
                    if loc.count() > 0:
                        msg_locator = loc
                        break
                except Exception:
                    continue

            if msg_locator is None:
                context.close()
                return "No messages found (Discord UI not loaded or selectors changed)."

            total = msg_locator.count()
            if total <= 0:
                context.close()
                return "No messages found."

            start = max(0, total - limit_n)
            lines: list[str] = []
            for i in range(start, total):
                msg = msg_locator.nth(i)
                author = ""
                content = ""
                timestamp = ""

                for sel in ['span[class*="username"]', 'h3 span', 'strong']:
                    try:
                        a = (msg.locator(sel).first.inner_text(timeout=200) or "").strip()
                        if a:
                            author = a
                            break
                    except Exception:
                        continue

                try:
                    t = msg.locator("time").first
                    timestamp = (t.get_attribute("datetime") or "").strip()
                except Exception:
                    timestamp = ""

                for sel in ['div[id^="message-content-"]', 'div[class*="markup"]']:
                    try:
                        c = (msg.locator(sel).first.inner_text(timeout=200) or "").strip()
                        if c:
                            content = c
                            break
                    except Exception:
                        continue

                if not author and not content:
                    continue

                # Just collect author and content, no timestamps
                if author and content:
                    lines.append(f"{author}: {content}")
                elif content:
                    lines.append(content)

            context.close()

            if not lines:
                return "No messages found."
            
            # Return simple format for agent to summarize naturally
            return "\n".join(lines[-limit_n:])
    except Exception as e:
        return f"Discord web read failed: {str(e)}"


@tool(args_schema=DiscordWebSendArgs, description="Send a Discord message via Playwright (requires a logged-in browser profile).")
def discord_web_send(url: str = "", recipient: Optional[str] = None, message: str = "", headless: bool = False) -> str:
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_playwright", False):
        return "System actions are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_PLAYWRIGHT=true, then restart the API."

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except Exception:
        return "Playwright is not available. Please install playwright and run 'playwright install'."

    # Ensure Playwright browsers are installed
    _ensure_playwright_browsers()

    root = Path(getattr(config, "artifacts_dir", "") or "").expanduser()
    if not str(root).strip():
        root = Path(DATA_DIR) / "artifacts"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    def _load_contacts() -> dict:
        raw_json = (os.getenv("DISCORD_CONTACTS_JSON", "") or "").strip()
        if raw_json:
            try:
                data = json.loads(raw_json)
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

        contacts_path = (os.getenv("DISCORD_CONTACTS_PATH", "") or "").strip()
        if not contacts_path:
            contacts_path = str(root.parent / "discord_contacts.json")
        try:
            p = Path(contacts_path).expanduser()
            if not p.exists():
                return {}
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    target = (url or "").strip().strip("\"' ")
    if not target:
        key = (recipient or "").strip()
        if not key:
            return (
                "Missing Discord target. Provide a channel/DM url=... or set a recipient mapping via "
                "DISCORD_CONTACTS_PATH / DISCORD_CONTACTS_JSON and call with recipient=..."
            )
        contacts = _load_contacts()
        raw = contacts.get(key)
        if raw is None:
            raw = contacts.get(key.lower())
        target = str(raw or "").strip()
        if raw is None:
            return (
                f"Unknown Discord recipient '{key}'. Add it via discord_contacts_add(key=\"{key}\", url=\"https://discord.com/channels/...\") "
                "or pass url=... directly."
            )
        if not target:
            return (
                f"Discord recipient '{key}' exists but has a blank URL in DISCORD_CONTACTS_PATH. "
                f"Update it via discord_contacts_add(key=\"{key}\", url=\"https://discord.com/channels/...\")."
            )
    msg = (message or "").strip()
    if not msg:
        return "Message is empty."
    profile_dir = Path(os.getenv("DISCORD_PLAYWRIGHT_PROFILE_DIR", str(root.parent / "discord_profile"))).expanduser()
    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=bool(headless),
            )
            page = context.new_page()
            page.goto(target, wait_until="domcontentloaded", timeout=60000)

            try:
                if page.locator('input[name="email"]').count() > 0 or page.locator('input[type="email"]').count() > 0:
                    context.close()
                    return (
                        "Discord Web is not logged in. Re-run with headless=false, log in once in the opened browser, then retry. "
                        f"Profile dir: {profile_dir}"
                    )
            except Exception:
                pass

            page.wait_for_timeout(750)
            box = page.locator('div[role="textbox"][contenteditable="true"][aria-label*="Message"]')
            if box.count() <= 0:
                box = page.locator('div[role="textbox"][contenteditable="true"]')
            if box.count() <= 0:
                box = page.locator('div[role="textbox"]')
            box = box.first
            box.wait_for(timeout=45000)
            box.scroll_into_view_if_needed()
            box.click(force=True)
            page.wait_for_timeout(100)
            try:
                box.press("Control+A")
                box.press("Backspace")
            except Exception:
                try:
                    page.keyboard.press("Control+A")
                    page.keyboard.press("Backspace")
                except Exception:
                    pass
            try:
                page.evaluate(
                    """(el) => {
                      try {
                        if (!el) return;
                        el.focus();
                        el.textContent = '';
                      } catch (e) {}
                    }""",
                    box,
                )
            except Exception:
                pass
            page.wait_for_timeout(100)
            box.type(msg, delay=15)
            page.wait_for_timeout(100)
            page.keyboard.press("Enter")
            context.close()
            return f"Sent Discord message ({len(msg)} chars) via Playwright."
    except Exception as e:
        return f"Discord web send failed: {str(e)}"


def _find_chrome_exe() -> Optional[str]:
    candidates = []
    pf = os.environ.get("ProgramFiles", "")
    pfx = os.environ.get("ProgramFiles(x86)", "")
    la = os.environ.get("LOCALAPPDATA", "")
    for root in (pf, pfx, la):
        if not root:
            continue
        candidates.append(os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"))
    for p in candidates:
        try:
            if p and os.path.exists(p):
                return p
        except Exception:
            continue
    return None


@tool(args_schema=OpenChromeArgs, description="Open Google Chrome (opt-in system action).")
def open_chrome(url: Optional[str] = None) -> str:
    """Open Google Chrome on Windows (optionally to a website).

    This is an opt-in system action. It is disabled unless ENABLE_SYSTEM_ACTIONS=true
    and ALLOW_OPEN_CHROME=true are set in the environment and the API is restarted.

    Args:
        url: Optional URL/website to open (supports https://..., www..., example.com/path, or a single-word site like "reddit").

    Returns:
        Status message.
    """
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_open_chrome", False):
        return "System actions are disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_OPEN_CHROME=true, then restart the API."

    if os.name != "nt":
        return "open_chrome is only supported on Windows."

    raw = (url or "").strip().strip("\"' ")
    target = ""
    if raw:
        candidate = raw
        if candidate.startswith("www."):
            candidate = "https://" + candidate

        if re.match(r"^https?://", candidate, flags=re.IGNORECASE):
            target = candidate
        else:
            domain_or_path = candidate
            if re.match(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/\S*)?$", domain_or_path, flags=re.IGNORECASE):
                target = "https://" + domain_or_path
            elif re.match(r"^[a-z0-9][a-z0-9-]{1,62}$", domain_or_path, flags=re.IGNORECASE):
                target = f"https://{domain_or_path}.com"
            else:
                target = ""

    exe = _find_chrome_exe()
    try:
        if exe:
            args = [exe]
            if target:
                args.append(target)
            subprocess.Popen(args)
            return "Opened Google Chrome."

        cmd = ["cmd", "/c", "start", "", "chrome"]
        if target:
            cmd.append(target)
        subprocess.Popen(cmd)
        return "Opened Google Chrome."
    except Exception as e:
        return f"Failed to open Google Chrome: {str(e)}"


# Tool metadata for capabilities panel and safety UI
# risk_level: "safe" (read-only), "moderate" (writes/changes), "destructive" (deletes/irreversible)
# requires_confirmation: True for action tools that need user approval
# policy_flags: env flags required to enable this tool (for action tools)
# ============================================================================
# EMAIL TOOLS (v5.4.0 — IMAP / SMTP)
# ============================================================================

class EmailReadInboxArgs(BaseModel):
    count: int = Field(default=10, ge=1, le=50, description="Number of most recent emails to return")
    unread_only: bool = Field(default=False, description="If true, only return unread emails")


class EmailSearchArgs(BaseModel):
    query: str = Field(..., description="Search term to look for in emails (sender, subject, or body)")
    folder: str = Field(default="INBOX", description="Mail folder to search")
    count: int = Field(default=10, ge=1, le=50, description="Max results")


class EmailGetThreadArgs(BaseModel):
    message_id: str = Field(..., description="Message-ID to fetch the full thread for")


class EmailSendArgs(BaseModel):
    to: str = Field(..., description="Recipient email address")
    subject: str = Field(..., description="Email subject line")
    body: str = Field(..., description="Email body text")


class EmailReplyArgs(BaseModel):
    message_id: str = Field(..., description="Message-ID or UID of the email to reply to")
    body: str = Field(..., description="Reply body text")


# Seconds a mail server may stay silent before the call gives up; without it a dead connection held the turn for good.
_EMAIL_TIMEOUT_S = 20


class _EmailMayBeSent(RuntimeError):
    """The connection was lost while a message was going out. Raised past the tool, so the call counts as uncertain
    (agent/lean/toolbox.py uncertain_after) and isn't repeated by itself: it could arrive twice."""


def _smtp_send(server, msg) -> None:
    import smtplib

    try:
        server.send_message(msg)
    except (smtplib.SMTPServerDisconnected, TimeoutError) as exc:  # smtplib turns a timeout into "disconnected"
        raise _EmailMayBeSent(f"The mail server stopped answering while the email was going out, so it may have been "
                              f"sent ({exc}). Check the Sent folder before sending it again.") from exc


def _retry_email(max_retries: int = 3, base_delay: float = 1.0):
    """Decorator that retries email operations with exponential backoff."""
    import functools
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except (ConnectionError, TimeoutError, OSError) as exc:
                    last_exc = exc
                    if attempt < max_retries:
                        delay = base_delay * (2 ** attempt)
                        logger.warning(f"Email retry {attempt + 1}/{max_retries} for {func.__name__}: {exc} (wait {delay}s)")
                        time.sleep(delay)
                except Exception as exc:
                    # Check for IMAP/SMTP specific transient errors
                    exc_str = str(type(exc).__name__).lower()
                    if any(k in exc_str for k in ("imap", "smtp", "connection", "timeout")):
                        last_exc = exc
                        if attempt < max_retries:
                            delay = base_delay * (2 ** attempt)
                            logger.warning(f"Email retry {attempt + 1}/{max_retries} for {func.__name__}: {exc} (wait {delay}s)")
                            time.sleep(delay)
                    else:
                        raise
            raise last_exc  # type: ignore[misc]  # always set after loop
        return wrapper
    return decorator


@_retry_email(max_retries=3, base_delay=1.0)
def _get_imap_connection():
    """Connect to IMAP server using config credentials (with automatic retry)."""
    import imaplib
    host = getattr(config, "email_imap_host", "imap.gmail.com")
    port = int(getattr(config, "email_imap_port", 993))
    username = getattr(config, "email_username", "")
    password = getattr(config, "email_password", "")
    if not username or not password:
        raise ValueError("EMAIL_USERNAME and EMAIL_PASSWORD must be set")
    use_tls = getattr(config, "email_use_tls", True)
    if use_tls:
        conn = imaplib.IMAP4_SSL(host, port, timeout=_EMAIL_TIMEOUT_S)
    else:
        conn = imaplib.IMAP4(host, port, timeout=_EMAIL_TIMEOUT_S)
    conn.login(username, password)
    return conn


def _message_bytes(fetched):
    """The message in an IMAP FETCH answer. The server may send other lines first, such as a flag change."""
    return next((part[1] for part in fetched or [] if isinstance(part, tuple)), None)


def _parse_email_message(raw_msg_bytes):
    """Parse raw email bytes into a summary dict."""
    import email
    from email.header import decode_header
    msg = email.message_from_bytes(raw_msg_bytes)

    def _decode_hdr(hdr):
        parts = decode_header(hdr or "")
        result = []
        for part, charset in parts:
            if isinstance(part, bytes):
                result.append(part.decode(charset or "utf-8", errors="replace"))
            else:
                result.append(str(part))
        return " ".join(result)

    subject = _decode_hdr(msg.get("Subject", ""))
    sender = _decode_hdr(msg.get("From", ""))
    date_str = msg.get("Date", "")
    message_id = msg.get("Message-ID", "")
    in_reply_to = msg.get("In-Reply-To", "")

    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    body = payload.decode("utf-8", errors="replace")
                    break
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            body = payload.decode("utf-8", errors="replace")

    # Truncate long bodies
    if len(body) > 1500:
        body = body[:1500] + "..."

    return {
        "subject": subject,
        "from": sender,
        "date": date_str,
        "message_id": message_id,
        "in_reply_to": in_reply_to,
        "body_preview": body.strip(),
    }


@tool(args_schema=EmailReadInboxArgs, description="Read recent emails from your inbox. Returns subject, sender, date, and a body preview for each email.")
def email_read_inbox(count: int = 10, unread_only: bool = False) -> str:
    """Read recent emails from the inbox."""
    if not getattr(config, "allow_email", False):
        return "Email integration is not enabled. Set ALLOW_EMAIL=true and configure EMAIL_* settings."
    try:
        conn = _get_imap_connection()
        conn.select("INBOX", readonly=True)  # looking at mail must not mark it read
        search_criteria = "UNSEEN" if unread_only else "ALL"
        _, data = conn.search(None, search_criteria)
        msg_ids = data[0].split()
        if not msg_ids:
            return "No emails found." if not unread_only else "No unread emails."
        # Get most recent N
        recent_ids = msg_ids[-count:]
        recent_ids.reverse()
        results = []
        for mid in recent_ids:
            _, raw = conn.fetch(mid, "(BODY.PEEK[])")
            message = _message_bytes(raw)
            if message:
                parsed = _parse_email_message(message)
                results.append(parsed)
        conn.close()
        conn.logout()
        if not results:
            return "No emails found."
        lines = []
        for i, e in enumerate(results, 1):
            lines.append(f"--- Email {i} ---")
            lines.append(f"From: {e['from']}")
            lines.append(f"Subject: {e['subject']}")
            lines.append(f"Date: {e['date']}")
            lines.append(f"ID: {e['message_id']}")
            lines.append(f"Preview: {e['body_preview'][:300]}")
            lines.append("")
        return "\n".join(lines)
    except Exception as exc:
        return f"Email read failed: {exc}"


@tool(args_schema=EmailSearchArgs, description="Search emails by keyword in sender, subject, or body.")
def email_search(query: str, folder: str = "INBOX", count: int = 10) -> str:
    """Search emails by keyword."""
    if not getattr(config, "allow_email", False):
        return "Email integration is not enabled. Set ALLOW_EMAIL=true."
    try:
        conn = _get_imap_connection()
        conn.select(folder, readonly=True)
        # IMAP search — OR across subject, from, body
        _, data = conn.search(None, f'(OR OR SUBJECT "{query}" FROM "{query}" BODY "{query}")')
        msg_ids = data[0].split()
        if not msg_ids:
            conn.close()
            conn.logout()
            return f"No emails matching '{query}' found."
        recent_ids = msg_ids[-count:]
        recent_ids.reverse()
        results = []
        for mid in recent_ids:
            _, raw = conn.fetch(mid, "(BODY.PEEK[])")
            message = _message_bytes(raw)
            if message:
                parsed = _parse_email_message(message)
                results.append(parsed)
        conn.close()
        conn.logout()
        lines = [f"Found {len(results)} email(s) matching '{query}':"]
        for i, e in enumerate(results, 1):
            lines.append(f"{i}. {e['from']} — {e['subject']} ({e['date']})")
            lines.append(f"   ID: {e['message_id']}")
        return "\n".join(lines)
    except Exception as exc:
        return f"Email search failed: {exc}"


@tool(args_schema=EmailGetThreadArgs, description="Get the full email thread by Message-ID.")
def email_get_thread(message_id: str) -> str:
    """Get full email thread."""
    if not getattr(config, "allow_email", False):
        return "Email integration is not enabled."
    try:
        conn = _get_imap_connection()
        conn.select("INBOX", readonly=True)
        # Search for the specific message and any replies
        _, data = conn.search(None, f'(OR HEADER Message-ID "{message_id}" HEADER In-Reply-To "{message_id}")')
        msg_ids = data[0].split()
        if not msg_ids:
            conn.close()
            conn.logout()
            return f"No emails found for thread {message_id}"
        results = []
        for mid in msg_ids:
            _, raw = conn.fetch(mid, "(BODY.PEEK[])")
            message = _message_bytes(raw)
            if message:
                parsed = _parse_email_message(message)
                results.append(parsed)
        conn.close()
        conn.logout()
        lines = [f"Thread ({len(results)} message(s)):"]
        for e in results:
            lines.append(f"\n--- {e['from']} ({e['date']}) ---")
            lines.append(f"Subject: {e['subject']}")
            lines.append(e['body_preview'])
        return "\n".join(lines)
    except Exception as exc:
        return f"Email get_thread failed: {exc}"


@tool(args_schema=EmailSendArgs, description="Send a new email. Requires recipient, subject, and body.")
def email_send(to: str, subject: str, body: str) -> str:
    """Send a new email via SMTP."""
    if not getattr(config, "allow_email", False):
        return "Email integration is not enabled."
    try:
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart

        host = getattr(config, "email_smtp_host", "smtp.gmail.com")
        port = int(getattr(config, "email_smtp_port", 587))
        username = getattr(config, "email_username", "")
        password = getattr(config, "email_password", "")

        msg = MIMEMultipart()
        msg["From"] = username
        msg["To"] = to
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        with smtplib.SMTP(host, port, timeout=_EMAIL_TIMEOUT_S) as server:
            server.ehlo()
            if getattr(config, "email_use_tls", True):
                server.starttls()
            server.login(username, password)
            _smtp_send(server, msg)

        return f"Email sent to {to}: '{subject}'"
    except _EmailMayBeSent:
        raise
    except Exception as exc:
        return f"Email send failed: {exc}"


@tool(args_schema=EmailReplyArgs, description="Reply to an email by its Message-ID.")
def email_reply(message_id: str, body: str) -> str:
    """Reply to an existing email."""
    if not getattr(config, "allow_email", False):
        return "Email integration is not enabled."
    try:
        # First, fetch the original message to get sender and subject
        conn = _get_imap_connection()
        conn.select("INBOX", readonly=True)
        _, data = conn.search(None, f'(HEADER Message-ID "{message_id}")')
        msg_ids = data[0].split()
        if not msg_ids:
            conn.close()
            conn.logout()
            return f"Original email {message_id} not found."
        _, raw = conn.fetch(msg_ids[0], "(BODY.PEEK[])")
        message = _message_bytes(raw)
        if not message:
            raise ValueError("the original email couldn't be read")
        original = _parse_email_message(message)
        conn.close()
        conn.logout()

        # Now send the reply via SMTP
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart

        host = getattr(config, "email_smtp_host", "smtp.gmail.com")
        port = int(getattr(config, "email_smtp_port", 587))
        username = getattr(config, "email_username", "")
        password = getattr(config, "email_password", "")

        reply_to = original.get("from", "")
        subject = original.get("subject", "")
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"

        msg = MIMEMultipart()
        msg["From"] = username
        msg["To"] = reply_to
        msg["Subject"] = subject
        msg["In-Reply-To"] = message_id
        msg["References"] = message_id
        msg.attach(MIMEText(body, "plain"))

        with smtplib.SMTP(host, port, timeout=_EMAIL_TIMEOUT_S) as server:
            server.ehlo()
            if getattr(config, "email_use_tls", True):
                server.starttls()
            server.login(username, password)
            _smtp_send(server, msg)

        return f"Reply sent to {reply_to}: '{subject}'"
    except _EmailMayBeSent:
        raise
    except Exception as exc:
        return f"Email reply failed: {exc}"


class ProjectUpdateContextArgs(BaseModel):
    limit: int = Field(default=5, ge=1, le=10, description="How many recent commits to summarize")


@tool(args_schema=ProjectUpdateContextArgs, description="Read a grounded, public-safe summary of recent EchoSpeak project updates.")
def project_update_context(limit: int = 5) -> str:
    try:
        from agent.update_context import get_update_context_service

        block = get_update_context_service().build_context_block(
            limit=max(1, min(int(limit or 5), 10)),
            public=True,
            include_diff=False,
            heading="Grounded EchoSpeak project updates",
        )
        return block or "No recent grounded project updates were found."
    except Exception as exc:
        return f"Failed to read project updates: {exc}"


class TodoManageArgs(BaseModel):
    action: str = Field(..., description="Action: 'list', 'add', 'update', 'delete'")
    title: str = Field(default="", description="Title for add/update")
    description: str = Field(default="", description="Description for add/update")
    todo_id: str = Field(default="", description="ID of todo for update/delete")
    status: str = Field(default="pending", description="Status: 'pending', 'in_progress', 'done'")
    priority: str = Field(default="medium", description="Priority: 'low', 'medium', 'high'")


TOOL_METADATA: Dict[str, Dict[str, Any]] = {
    # Read-only / safe tools
    "web_search": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "safe_web_fetch": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "weather_live": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "sports_live": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "get_system_time": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "calculate": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "project_update_context": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "youtube_transcript": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "desktop_list_windows": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_DESKTOP_AUTOMATION"]},
    "desktop_find_control": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_DESKTOP_AUTOMATION"]},
    "file_list": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "file_read": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "system_info": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "project_status": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
    "analyze_screen": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": []},
     "discord_read_channel": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ALLOW_DISCORD_BOT"]},
     "discord_send_channel": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ALLOW_DISCORD_BOT"]},
     "discord_web_read_recent": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_PLAYWRIGHT"]},
     # Email tools (v5.4.0)
     "email_read_inbox": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ALLOW_EMAIL"]},
     "email_search": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ALLOW_EMAIL"]},
    "email_get_thread": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ALLOW_EMAIL"]},
    "email_send": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ALLOW_EMAIL"]},
    "email_reply": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ALLOW_EMAIL"]},
    # Moderate risk tools (write/create)
    "browse_task": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_PLAYWRIGHT"]},
    "file_write": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_FILE_WRITE"]},
    "file_move": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_FILE_WRITE"]},
    "file_copy": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_FILE_WRITE"]},
    "file_mkdir": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_FILE_WRITE"]},
    "artifact_write": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_FILE_WRITE"]},
    "notepad_write": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_OPEN_APPLICATION", "ALLOW_DESKTOP_AUTOMATION", "ALLOW_FILE_WRITE"]},
    "open_chrome": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_OPEN_CHROME"]},
    "open_application": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_OPEN_APPLICATION"]},
    "desktop_click": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_DESKTOP_AUTOMATION"]},
    "desktop_type_text": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_DESKTOP_AUTOMATION"]},
    "desktop_activate_window": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_DESKTOP_AUTOMATION"]},
    "desktop_send_hotkey": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_DESKTOP_AUTOMATION"]},
    "discord_web_send": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_PLAYWRIGHT"]},
    "discord_contacts_add": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_PLAYWRIGHT"]},
    "discord_contacts_discover": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_PLAYWRIGHT"]},
    # Destructive risk tools (delete/terminal)
    "file_delete": {"risk_level": "destructive", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_FILE_WRITE"]},
    "terminal_run": {"risk_level": "destructive", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_TERMINAL_COMMANDS"]},
    "code_preview_start": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_TERMINAL_COMMANDS"]},
    "code_preview_stop": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_TERMINAL_COMMANDS"]},
    "checkpoint_undo": {"risk_level": "destructive", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_FILE_WRITE"]},
    # Self-modification tools
    "self_edit": {"risk_level": "destructive", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_SELF_MODIFICATION"]},
    "self_rollback": {"risk_level": "moderate", "requires_confirmation": True, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_SELF_MODIFICATION"]},
    "self_git_status": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_SELF_MODIFICATION"]},
    "self_read": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_SELF_MODIFICATION"]},
    "self_grep": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_SELF_MODIFICATION"]},
    "self_list": {"risk_level": "safe", "requires_confirmation": False, "policy_flags": ["ENABLE_SYSTEM_ACTIONS", "ALLOW_SELF_MODIFICATION"]},
}


# ============================================================================
# SELF-MODIFICATION TOOLS
# ============================================================================

PROJECT_ROOT = Path(__file__).parent.parent.parent  # apps/backend -> apps -> project root


class SelfEditArgs(BaseModel):
    file_path: str = Field(..., description="Relative path from project root, e.g., 'apps/backend/agent/core.py'")
    old_content: str = Field(..., description="Exact content to replace (must match exactly)")
    new_content: str = Field(..., description="New content to write")
    commit_message: str = Field(default="self_edit: automated change", description="Git commit message for rollback")


class SelfRollbackArgs(BaseModel):
    steps: int = Field(default=1, ge=1, le=10, description="Number of commits to roll back")


# self_edit/self_rollback write (add, commit, reset) on the host in EchoSpeak's own source tree, in the
# Linux write sandbox (safe_git.write_argv), or behind the deny-list floor elsewhere. TODO(#455): the config can change between that check and the run.
def _git_repo_precondition(cwd: Path) -> Optional[dict]:
    """Return None when git identity is usable; else structured fail-closed payload.

    Self-edit/rollback must never invent commit history, restore claims, or
    mutate when HEAD/index/worktree identity cannot be established.
    """
    try:
        from agent.lean.safe_git import run_git
        top = run_git(cwd, ["rev-parse", "--show-toplevel"], timeout=15)
        if top is None or top.returncode != 0:
            return {
                "ok": False,
                "error_code": "missing_precondition",
                "error": "Not a git repository or git is unavailable.",
                "retryable": False,
            }
        head = run_git(cwd, ["rev-parse", "HEAD"], timeout=15)
        if head is None or head.returncode != 0 or not str(head.stdout or "").strip():
            return {
                "ok": False,
                "error_code": "missing_precondition",
                "error": "Git HEAD is unavailable; cannot bind self-edit/rollback identity.",
                "retryable": False,
            }
        status = run_git(cwd, ["status", "--porcelain=v1", "-b"], timeout=15)
        if status is None or status.returncode != 0:
            return {
                "ok": False,
                "error_code": "missing_precondition",
                "error": "Git status could not be read; refusing self-edit/rollback.",
                "retryable": False,
            }
        return None
    except FileNotFoundError:
        return {
            "ok": False,
            "error_code": "unavailable_adapter",
            "error": "git executable not found.",
            "retryable": False,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error_code": "missing_precondition",
            "error": f"Git precondition check failed: {exc}",
            "retryable": False,
        }


def _self_mod_json_err(code: str, message: str, **extra: Any) -> str:
    return json.dumps(
        {"ok": False, "error_code": code, "error": message, "applied": False, **extra},
        ensure_ascii=False,
        default=str,
    )


@tool(args_schema=SelfEditArgs, description="Edit EchoSpeak's own code with automatic git commit for rollback. USE WITH CAUTION.")
def self_edit(file_path: str, old_content: str, new_content: str, commit_message: str = "self_edit: automated change") -> str:
    """
    Edit a file in EchoSpeak's codebase with automatic git commit.
    This allows the agent to modify itself with rollback capability.
    
    Safety:
    - Creates a git commit before each change
    - Only works if ALLOW_SELF_MODIFICATION is enabled
    - File must be within project root
    - Requires resolvable git HEAD/index precondition (fail closed otherwise)
    """
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_self_modification", False):
        return _self_mod_json_err(
            "permission_denied",
            "Self-modification is disabled. To enable: set ENABLE_SYSTEM_ACTIONS=true and ALLOW_SELF_MODIFICATION=true",
        )

    pre = _git_repo_precondition(PROJECT_ROOT)
    if pre is not None:
        return json.dumps(pre, ensure_ascii=False)

    # Resolve and validate path
    target = (PROJECT_ROOT / file_path).resolve()
    try:
        target.relative_to(PROJECT_ROOT)
    except ValueError:
        return _self_mod_json_err("validation_failed", f"Path must be within project root. Got: {file_path}")
    
    if not target.exists():
        return _self_mod_json_err("validation_failed", f"File not found: {file_path}")
    
    # Read current content
    try:
        current = target.read_text(encoding="utf-8")
    except Exception as e:
        return _self_mod_json_err("tool_failed", f"Failed to read file: {str(e)}")
    
    # Verify old_content matches
    if old_content not in current:
        # Show a snippet to help debug
        snippet = current[:500] if len(current) > 500 else current
        from agent.lean.secret_files import mask_content, names_secrets
        if names_secrets({"path": file_path}, PROJECT_ROOT):
            snippet = mask_content(snippet)
        return _self_mod_json_err(
            "stale_source",
            f"old_content not found in file (source may have changed). File starts with:\n{snippet}",
        )
    
    # Create git commit for rollback
    try:
        # Check if file is tracked
        from agent.lean import safe_git
        result = safe_git.run_git(PROJECT_ROOT, ["ls-files", "--error-unmatch", str(target)], timeout=15)
        if result is None:
            return _self_mod_json_err("missing_precondition", "Git information is unavailable for this folder.")
        if result.returncode != 0:
            # File not tracked, add it
            subprocess.run(safe_git.write_argv(PROJECT_ROOT, ["add", str(target)]), cwd=PROJECT_ROOT,
                           check=True, env=safe_git.host_write_env())

        # Commit current state
        subprocess.run(
            safe_git.write_argv(PROJECT_ROOT, ["commit", "--allow-empty", "-m", f"[self_edit backup] {commit_message}"]),
            cwd=PROJECT_ROOT,
            capture_output=True,
            check=True,
            env=safe_git.host_write_env(),
        )
    except safe_git.Unavailable as exc:
        return _self_mod_json_err("missing_precondition", safe_git.describe(exc))
    except subprocess.CalledProcessError as e:
        return _self_mod_json_err(
            "missing_precondition",
            f"Failed to create backup commit: {e.stderr or str(e)}",
        )
    except Exception as e:
        return _self_mod_json_err("missing_precondition", f"Git error: {str(e)}")
    
    # Apply the edit
    try:
        new_text = current.replace(old_content, new_content, 1)
        target.write_text(new_text, encoding="utf-8")
    except Exception as e:
        return _self_mod_json_err("persistence_failed", f"Failed to write file: {str(e)}")
    
    return json.dumps(
        {
            "ok": True,
            "applied": True,
            "path": str(file_path),
            "message": "Edited with backup commit. Use self_rollback to undo if needed.",
        },
        ensure_ascii=False,
    )


@tool(args_schema=SelfRollbackArgs, description="Roll back recent self-modification commits. Restores previous code state.")
def self_rollback(steps: int = 1) -> str:
    """
    Roll back the last N commits made by self_edit.
    This restores the codebase to a previous state.
    
    Args:
        steps: Number of commits to roll back (1-10)
    """
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_self_modification", False):
        return _self_mod_json_err("permission_denied", "Self-modification is disabled.")

    pre = _git_repo_precondition(PROJECT_ROOT)
    if pre is not None:
        return json.dumps(pre, ensure_ascii=False)
    
    try:
        # Get list of recent commits
        from agent.lean import safe_git
        result = safe_git.run_git(PROJECT_ROOT, ["log", "--oneline", "-n", str(steps + 1)], timeout=15)
        if result is None or result.returncode:
            return _self_mod_json_err("missing_precondition", "Git information is unavailable for this folder.")
        commits = result.stdout.strip().split("\n")
        
        if len(commits) <= steps:
            return _self_mod_json_err(
                "missing_precondition",
                f"Not enough commits to roll back {steps} steps.",
            )

        # Only roll back commits that look like self_edit backups — never invent history.
        head_msg = safe_git.run_git(PROJECT_ROOT, ["log", "-1", "--pretty=%s"], timeout=15)
        if head_msg is None or head_msg.returncode:
            return _self_mod_json_err("missing_precondition", "Git information is unavailable for this folder.")
        subject = str(head_msg.stdout or "").strip()
        if "[self_edit backup]" not in subject and "self_edit" not in subject.casefold():
            return _self_mod_json_err(
                "validation_failed",
                f"HEAD is not a self_edit backup commit ({subject!r}); refusing hard reset.",
            )
        
        # Perform rollback
        result = subprocess.run(
            safe_git.write_argv(PROJECT_ROOT, ["reset", "--hard", f"HEAD~{steps}"]),
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
            env=safe_git.host_write_env(),
        )
        
        return json.dumps(
            {
                "ok": True,
                "applied": True,
                "steps": steps,
                "message": f"Rolled back {steps} commit(s). Restart server to apply runtime code.",
            },
            ensure_ascii=False,
        )
    except safe_git.Unavailable as exc:
        return _self_mod_json_err("missing_precondition", safe_git.describe(exc))
    except subprocess.CalledProcessError as e:
        return _self_mod_json_err("tool_failed", f"Git rollback failed: {e.stderr or str(e)}")
    except Exception as e:
        return _self_mod_json_err("tool_failed", f"Rollback error: {str(e)}")


@tool(description="Show git status and recent commits for self-modification tracking.")
def self_git_status() -> str:
    """
    Show git status and recent commits.
    Useful for seeing what changes have been made and can be rolled back.
    """
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_self_modification", False):
        return _self_mod_json_err("permission_denied", "Self-modification is disabled.")

    pre = _git_repo_precondition(PROJECT_ROOT)
    if pre is not None:
        return json.dumps(pre, ensure_ascii=False)
    
    try:
        # Get status
        from agent.lean.safe_git import run_git
        status_result = run_git(PROJECT_ROOT, ["status", "--short"], timeout=15)
        log_result = run_git(PROJECT_ROOT, ["log", "--oneline", "-n", "10"], timeout=15)
        if status_result is None or log_result is None or status_result.returncode or log_result.returncode:
            return json.dumps({"ok": False, "error_code": "missing_precondition",
                               "error": "Git information is unavailable for this folder.", "retryable": False})

        return json.dumps(
            {
                "ok": True,
                "status": status_result.stdout,
                "log": log_result.stdout,
            },
            ensure_ascii=False,
        )
    except subprocess.CalledProcessError as e:
        return _self_mod_json_err("tool_failed", f"Git error: {e.stderr or str(e)}")
    except Exception as e:
        return _self_mod_json_err("tool_failed", f"Error: {str(e)}")


class SelfReadArgs(BaseModel):
    file_path: str = Field(..., description="Relative path from project root, e.g., 'apps/backend/agent/core.py'")
    start_line: int = Field(default=1, ge=1, description="Start line number (1-indexed)")
    end_line: int = Field(default=100, ge=1, description="End line number (1-indexed)")


class SelfGrepArgs(BaseModel):
    pattern: str = Field(..., description="Search pattern (regex supported)")
    path: str = Field(default="", description="Relative path to search in (empty = whole project)")


class SelfListArgs(BaseModel):
    path: str = Field(default="", description="Relative path to list (empty = project root)")


@tool(args_schema=SelfReadArgs, description="Read a file from EchoSpeak's own codebase. Use this to understand code before editing.")
def self_read(file_path: str, start_line: int = 1, end_line: int = 100) -> str:
    """
    Read a file from EchoSpeak's codebase.
    Useful for understanding code before making edits.
    """
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_self_modification", False):
        return "Self-modification is disabled."
    
    target = (PROJECT_ROOT / file_path).resolve()
    try:
        target.relative_to(PROJECT_ROOT)
    except ValueError:
        return f"Path must be within project root. Got: {file_path}"
    
    if not target.exists():
        return f"File not found: {file_path}"
    
    if not target.is_file():
        return f"Not a file: {file_path}"
    
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
        total_lines = len(lines)
        
        # Clamp line numbers
        start = max(1, start_line)
        end = min(total_lines, end_line)
        
        if start > total_lines:
            return f"File has {total_lines} lines. Start line {start_line} is out of range."
        
        # Format with line numbers
        result_lines = []
        for i in range(start - 1, end):
            result_lines.append(f"{i+1:4d}: {lines[i]}")
        
        header = f"=== {file_path} (lines {start}-{end} of {total_lines}) ===\n"
        return header + "\n".join(result_lines)
    except Exception as e:
        return f"Failed to read file: {str(e)}"


@tool(args_schema=SelfGrepArgs, description="Search for patterns in EchoSpeak's codebase. Use this to find code before editing.")
def self_grep(pattern: str, path: str = "") -> str:
    """
    Search for a pattern in EchoSpeak's codebase.
    Useful for finding code locations before making edits.
    """
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_self_modification", False):
        return "Self-modification is disabled."
    
    search_path = (PROJECT_ROOT / path).resolve() if path else PROJECT_ROOT
    try:
        search_path.relative_to(PROJECT_ROOT)
    except ValueError:
        return f"Path must be within project root. Got: {path}"
    
    if not search_path.exists():
        return f"Path not found: {path or 'project root'}"
    
    try:
        # Use ripgrep if available, fallback to grep
        result = subprocess.run(
            ["rg", "-n", "--no-heading", "-C", "2", pattern, str(search_path)],
            capture_output=True,
            text=True,
            timeout=30
        )
        
        if result.returncode == 0 and result.stdout.strip():
            lines = result.stdout.strip().split("\n")
            # Limit output
            if len(lines) > 50:
                return f"Found {len(lines)} matches (showing first 50):\n" + "\n".join(lines[:50]) + f"\n... ({len(lines) - 50} more)"
            return f"Found {len(lines)} matches:\n" + result.stdout
        elif result.returncode == 1:
            return f"No matches found for pattern: {pattern}"
        else:
            # Fallback to Python grep
            import re as regex
            matches = []
            for py_file in search_path.rglob("*.py"):
                try:
                    for i, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                        if regex.search(pattern, line):
                            rel_path = py_file.relative_to(PROJECT_ROOT)
                            matches.append(f"{rel_path}:{i}: {line.strip()}")
                            if len(matches) >= 50:
                                break
                except:
                    continue
                if len(matches) >= 50:
                    break
            
            if matches:
                return f"Found {len(matches)} matches:\n" + "\n".join(matches)
            return f"No matches found for pattern: {pattern}"
    except subprocess.TimeoutExpired:
        return "Search timed out. Try a more specific path or pattern."
    except FileNotFoundError:
        # rg not found, use Python fallback
        import re as regex
        matches = []
        for py_file in search_path.rglob("*.py"):
            try:
                for i, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                    if regex.search(pattern, line):
                        rel_path = py_file.relative_to(PROJECT_ROOT)
                        matches.append(f"{rel_path}:{i}: {line.strip()}")
                        if len(matches) >= 50:
                            break
            except:
                continue
            if len(matches) >= 50:
                break
        
        if matches:
            return f"Found {len(matches)} matches:\n" + "\n".join(matches)
        return f"No matches found for pattern: {pattern}"
    except Exception as e:
        return f"Search error: {str(e)}"


@tool(args_schema=SelfListArgs, description="List files in EchoSpeak's codebase. Use this to explore the project structure.")
def self_list(path: str = "") -> str:
    """
    List files and directories in EchoSpeak's codebase.
    Useful for exploring project structure.
    """
    if not getattr(config, "enable_system_actions", False) or not getattr(config, "allow_self_modification", False):
        return "Self-modification is disabled."
    
    list_path = (PROJECT_ROOT / path).resolve() if path else PROJECT_ROOT
    try:
        list_path.relative_to(PROJECT_ROOT)
    except ValueError:
        return f"Path must be within project root. Got: {path}"
    
    if not list_path.exists():
        return f"Path not found: {path or 'project root'}"
    
    if not list_path.is_dir():
        return f"Not a directory: {path}"
    
    try:
        items = sorted(list_path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        lines = []
        for item in items:
            # Skip hidden and common ignore patterns
            if item.name.startswith(".") or item.name in ["__pycache__", "node_modules", ".git", ".venv", "venv", "*.pyc"]:
                continue
            if item.is_dir():
                lines.append(f"📁 {item.name}/")
            else:
                size = item.stat().st_size
                size_str = f"{size}B" if size < 1024 else f"{size//1024}KB"
                lines.append(f"📄 {item.name} ({size_str})")
        
        header = f"=== {path or 'project root'} ({len(lines)} items) ===\n"
        return header + "\n".join(lines) if lines else f"Empty directory: {path or 'project root'}"
    except Exception as e:
        return f"Failed to list directory: {str(e)}"


# ============================================================================
# PROJECT STATUS / SHOWCASE TOOL (v8.0.0)
# ============================================================================

@tool(description="Undo the latest checkpointed file change in the current thread and project. Requires exact approval.")
def checkpoint_undo() -> str:
    if denied := _tool_scope_denial("checkpoint_undo"):
        return denied
    context = get_tool_execution_context()
    if not context or not context.get("strict_scope"):
        return "Undo is blocked outside a bound thread execution context."
    if denial := _mutation_precondition_denial("checkpoint_undo"):
        return denial
    from agent.checkpoints import undo_last_change

    result = undo_last_change(
        thread_id=str(context.get("thread_id") or "default"),
        project_root=str(context.get("project_root") or ""),
    )
    return result if str(result).startswith("Successfully reverted") else f"Error: {result}"

class ProjectStatusArgs(BaseModel):
    workspace_path: str = Field(
        default="",
        description="Optional relative path inside the attached Project. Defaults to the attached Project root.",
    )


@tool(args_schema=ProjectStatusArgs, description="Inspect attached-Project metadata, git working-tree state, todos, and available build scripts without executing project code.")
def project_status(workspace_path: str = "") -> str:
    """Inspect Project metadata and status without executing Project code."""
    if denied := _tool_scope_denial("project_status"):
        return denied
    try:
        # Project/session scope is authority. FILE_TOOL_ROOT is not an implicit
        # attachment and arbitrary absolute paths are never accepted here.
        ws_root = _safe_file_path(workspace_path or ".")
        if ws_root is None:
            return "Path not allowed by the attached Project scope."

        if not ws_root.exists():
            return f"Workspace path not found: {ws_root}"

        kind = _folder_kind(ws_root)
        if kind == "install":
            return (f"`{ws_root}` is EchoSpeak's own install folder (programs and libraries), not a user project. "
                    "Nothing in it describes the user's work, and the app's version is in your identity, not here. "
                    "Ask the user which project they mean, or have them attach one.")
        labels = {
            "project": "Attached project",
            "workspace": "Your default workspace folder (no project is attached to this chat)",
            "folder": "A folder (not an attached project)",
        }
        sections = []
        sections.append(f"# Project Status Report\n**Folder:** `{ws_root}`\n**Kind:** {labels[kind]}\n"
                        f"**Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")

        # ── 1. Git Status ──
        try:
            from agent.lean.safe_git import run_git
            git_result = run_git(str(ws_root), ["status", "--porcelain", "-b"], timeout=10)
            if git_result is None:
                sections.append("## Git Status\nGit information is unavailable for this folder (its Git settings "
                                "were not trusted, or Git could not be run safely). That is not the same as "
                                "\"not a repository\".\n")
            elif git_result.returncode == 0:
                git_lines = git_result.stdout.strip().split("\n")
                branch_line = git_lines[0] if git_lines else "unknown"
                changes = [l for l in git_lines[1:] if l.strip()]
                modified = [l for l in changes if l.startswith(" M") or l.startswith("M ")]
                added = [l for l in changes if l.startswith("A ") or l.startswith("??")]
                deleted = [l for l in changes if l.startswith("D ") or l.startswith(" D")]

                git_section = f"## Git Status\n**Branch:** `{branch_line.replace('## ', '')}`\n"
                git_section += f"- Modified: {len(modified)} files\n"
                git_section += f"- New/Untracked: {len(added)} files\n"
                git_section += f"- Deleted: {len(deleted)} files\n"
                if changes:
                    git_section += f"\n**Changed files:**\n"
                    for c in changes[:20]:
                        git_section += f"  `{c.strip()}`\n"
                    if len(changes) > 20:
                        git_section += f"  ... and {len(changes) - 20} more\n"
                else:
                    git_section += "\nWorking tree clean.\n"
                sections.append(git_section)
            else:
                sections.append("## Git Status\nNot a git repository or git not available.\n")
        except FileNotFoundError:
            sections.append("## Git Status\nGit is not installed.\n")
        except Exception as e:
            sections.append(f"## Git Status\nError: {e}\n")

        # ── 2. Test Results ──
        # project_status is a safe read tool. Tests/builds execute Project code
        # and therefore belong exclusively to approval-gated terminal_run.
        sections.append(
            "## Tests\nNot executed. Use the approval-gated terminal tool when verification is authorized.\n"
        )

        # ── 3. Todo Status ──
        todo_paths = [ws_root / "data" / "todos.json", ws_root / "apps" / "backend" / "data" / "todos.json"]
        for tp in todo_paths:
            if tp.exists():
                try:
                    todos = json.loads(tp.read_text(encoding="utf-8"))
                    if isinstance(todos, list):
                        total = len(todos)
                        done = sum(1 for t in todos if t.get("done") or t.get("completed"))
                        pending = total - done
                        sections.append(f"## Todos\n- Total: {total}\n- Done: {done} ✅\n- Pending: {pending} 📋\n")
                        if pending > 0:
                            pending_items = [t for t in todos if not (t.get("done") or t.get("completed"))][:5]
                            sections.append("**Top pending:**\n" + "\n".join(f"  - {t.get('text', t.get('title', 'Untitled'))}" for t in pending_items) + "\n")
                except Exception:
                    pass
                break

        # ── 4. Build Health Check ──
        # Check for common build indicators
        pkg_json = ws_root / "package.json"
        if pkg_json.exists():
            try:
                pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
                scripts = pkg.get("scripts", {})
                sections.append(f"## Build System\n**package.json** found.\nAvailable scripts: {', '.join(f'`{s}`' for s in sorted(scripts.keys())[:10])}\n")
            except Exception:
                pass

        # Check for Python setup
        req_txt = ws_root / "requirements.txt"
        setup_py = ws_root / "setup.py"
        pyproject = ws_root / "pyproject.toml"
        if req_txt.exists() or setup_py.exists() or pyproject.exists():
            sections.append("## Python Project\nPython project files detected.\n")

        # ── 5. File Summary ──
        try:
            py_count = len(list(ws_root.rglob("*.py")))
            ts_count = len(list(ws_root.rglob("*.ts"))) + len(list(ws_root.rglob("*.tsx")))
            md_count = len(list(ws_root.rglob("*.md")))
            sections.append(f"## File Summary\n- Python files: {py_count}\n- TypeScript files: {ts_count}\n- Markdown docs: {md_count}\n")
        except Exception:
            pass

        return "\n---\n\n".join(sections)
    except Exception as exc:
        return f"Failed to generate project status: {exc}"


def get_available_tools() -> list:
    """
    Get list of available tools based on dependencies.

    Returns:
        List of tool functions.
    """
    tools = [
        web_search,
        safe_web_fetch,
        weather_live,
        sports_live,
        get_system_time,
        calculate,
        project_update_context,
        youtube_transcript,
        browse_task,
        discord_contacts_add,
        discord_contacts_discover,
        discord_read_channel,  # Bot-based channel reader (works from Web UI)
        discord_send_channel,  # Bot-based channel sender (works from Web UI)
        discord_web_read_recent,
        discord_web_send,
        desktop_list_windows,
        desktop_find_control,
        desktop_click,
        desktop_type_text,
        desktop_activate_window,
        desktop_send_hotkey,
        file_list,
        file_read,
        file_write,
        file_move,
        file_copy,
        file_delete,
        file_mkdir,
        artifact_write,
        notepad_write,
        terminal_run,
        code_preview_start,
        code_preview_stop,
        system_info,
        project_status,
        checkpoint_undo,
        # Self-modification tools
        self_edit,
        self_rollback,
        self_git_status,
        self_read,
        self_grep,
        self_list,
        # Email tools (v5.4.0)
        email_read_inbox,
        email_search,
        email_get_thread,
        email_send,
        email_reply,
    ]

    tools.append(open_chrome)

    tools.append(open_application)

    if VISION_AVAILABLE and CV2_AVAILABLE:
        tools.append(analyze_screen)  # OCR fallback; screenshots and vision are native lean tools

    return tools


def get_tool_descriptions() -> str:
    """
    Get descriptions of all available tools for the agent.

    Returns:
        Formatted tool descriptions.
    """
    tool_descriptions = []

    for tool_func in get_available_tools():
        description = f"- {tool_func.name}: {tool_func.description}"
        tool_descriptions.append(description)

    return "\n".join(tool_descriptions)
