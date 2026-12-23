"""Controlling EchoSpeak from the terminal: models, permissions, modes. Standard library only.

Each function wraps an existing backend route; nothing here changes a setting on its own. Callers
(the TUI and the plain REPL) ask the owner first.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

from .client import ApiError, Client
from .render import one_line

DEFAULT_CONTEXT = 32768   # the standard window (backend agent/context_windows.py); 16K stays a choice
CLOUD_PROVIDERS = {"openai", "gemini", "anthropic", "xai", "cloud"}
NO_MODELS = "No model is running on this computer. Start your model server, then use /model."

# ── the shared settings list ─────────────────────────────────────────
# Words for settings both looks show (permissions, approval mode, privacy, search, assistant mode, effort, read aloud)
# come from the backend's list (GET /settings/schema), never from tables written here. ``settings_schema.json``
# is the offline copy, kept equal to the backend's by tests/test_shared_settings_tui.py and the backend's test.
_SCHEMA_FILE = Path(__file__).with_name("settings_schema.json")
SCHEMA: dict = {}
SCHEMA_ETAG = ""


def _row(key: str) -> dict:
    return next((r for r in SCHEMA.get("settings") or [] if r.get("key") == key), {})


def schema_options(key: str) -> list[dict]:
    """A select setting's options: [{value, label, description?, hint?}], in the list's order."""
    return list(_row(key).get("options") or [])


def option_label(key: str, value: str) -> str:
    return next((o["label"] for o in schema_options(key) if o["value"] == value), str(value))


def setting_label(key: str) -> str:
    return str(_row(key).get("label") or key)


def _described(key: str) -> dict:
    return {o["value"]: o.get("description") or o["label"] for o in schema_options(key)}


# Filled in place by apply_schema, so ``control.APPROVAL_MODES`` and the others stay the same objects.
APPROVAL_MODES: dict = {}     # value -> "Ask first: every action waits for your OK."
PERMISSIONS: list = []        # (key, label, help)
PRIVACY_MODES: dict = {}      # value -> the privacy mode's description
SEARCH_PROVIDERS: dict = {}   # value -> label
ASSISTANT_MODES: dict = {}    # value -> label
MASTER = "enable_system_actions"
APPROVAL_MODE_ORDER = ("smart", "autonomous", "always", "never")


def apply_schema(payload: dict, etag: str = "") -> None:
    """Take the shared settings list (the backend's, or the offline copy) as the words every table below shows."""
    global SCHEMA_ETAG
    if not isinstance(payload, dict) or not payload.get("settings"):
        return
    SCHEMA.clear()
    SCHEMA.update(payload)
    SCHEMA_ETAG = etag
    APPROVAL_MODES.clear()
    APPROVAL_MODES.update(_described("lean_approval_mode"))
    PERMISSIONS[:] = [(r["key"], r["label"], r.get("help", "")) for r in payload["settings"] if r.get("group") == "permissions"]
    PRIVACY_MODES.clear()
    PRIVACY_MODES.update(_described("privacy_mode"))
    SEARCH_PROVIDERS.clear()
    SEARCH_PROVIDERS.update({o["value"]: o["label"] for o in schema_options("web_search_provider")})
    ASSISTANT_MODES.clear()
    ASSISTANT_MODES.update({o["value"]: o["label"] + (f" · {o['hint'].lower()}" if o.get("hint") else "")
                            for o in schema_options("assistant_mode")})


def load_offline_schema() -> None:
    try:
        apply_schema(json.loads(_SCHEMA_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass


def refresh_schema(client: Client) -> bool:
    """Fetch the backend's list; keep the offline copy when it can't be reached. True when the list changed."""
    try:
        payload = client.get("/settings/schema")
    except (ApiError, OSError, ValueError):
        return False
    before = json.dumps(SCHEMA, sort_keys=True)
    apply_schema(payload if isinstance(payload, dict) else {})
    return json.dumps(SCHEMA, sort_keys=True) != before


load_offline_schema()

# Approval modes (agent/lean/settings.py approval_mode). Shift+Tab cycles the first three; `never`
# is never in the cycle and needs a typed confirmation.
APPROVAL_CYCLE = ("smart", "autonomous", "always")

# What no approval mode changes (owner decision, #187): said wherever the modes are offered.
APPROVAL_LIMITS = ("Approval modes only decide what waits for you. They never override privacy settings, folder access, "
                   "the sandbox, or capabilities switched off in Permissions.")


def mode_name(mode: str) -> str:
    """The approval mode's name as the owner sees it (for example for "always")."""
    return option_label("lean_approval_mode", mode)


# How people name a switch: "/permissions files on".
SWITCH_NAMES = {
    "actions": MASTER, "system": MASTER, "master": MASTER, "computer": MASTER,
    "files": "allow_file_write", "file": "allow_file_write", "write": "allow_file_write",
    "terminal": "allow_terminal_commands", "commands": "allow_terminal_commands", "shell": "allow_terminal_commands",
    "apps": "allow_open_application", "applications": "allow_open_application",
    "browser": "allow_open_chrome", "chrome": "allow_open_chrome",
    "playwright": "allow_playwright", "automation": "allow_playwright",
    "desktop": "allow_desktop_automation",
    "email": "allow_email", "mail": "allow_email",
    "self": "allow_self_modification", "self-modification": "allow_self_modification",
}

# The app's names for an agent's tool groups (apps/web/src/lean/Dialogs.tsx TOOLSET_INFO).
TOOLSET_INFO = {
    "core": "Files and basics",
    "web": "Web search and reading pages",
    "live": "Weather, sports, stocks, shopping, video and image cards",
    "terminal": "Run commands",
    "vision": "Read screenshots and images",
    "desktop": "Mouse, keyboard and app control",
    "comms": "Email and Discord",
    "memory": "Remember things",
    "skills": "Installed skills and MCP",
    "self": "Edit EchoSpeak itself",
}
TOOLSET_ORDER = ("core", "web", "live", "terminal", "vision", "desktop", "comms", "memory", "skills", "self")
# Groups that can act on this computer or reach people: turning them on asks first.
TOOLSET_POWERFUL = {"terminal", "desktop", "comms", "self"}
# The global switches a group still needs, whatever the agent may use (agent/lean/toolbox.py NATIVE_POLICY_FLAGS).
TOOLSET_NEEDS = {
    "core": ("allow_file_write",),
    "terminal": ("allow_terminal_commands",),
    "desktop": ("allow_desktop_automation", "allow_open_application"),
    "self": ("allow_self_modification",),
}


def where_commands_run(terminal: Mapping[str, Any]) -> str:
    """The /status row for where commands run: the backend's own wording, the same as the app's Settings."""
    label = str(terminal.get("label") or "").strip()
    if label:
        return label
    return {"bwrap": "Sandbox (bubblewrap)", "docker": "Sandbox (Docker)", "host": "This PC"}.get(str(terminal.get("resolved")), "")


def switch_label(key: str) -> str:
    return next((label for k, label, _d in PERMISSIONS if k == key), key)


def switch_key(name: str) -> Optional[str]:
    """A switch from what someone typed: "files", "terminal", "Write files", or the setting's own key."""
    raw = " ".join(str(name or "").lower().split())
    if raw in {k for k, _l, _d in PERMISSIONS}:
        return raw
    if raw in SWITCH_NAMES:
        return SWITCH_NAMES[raw]
    return next((k for k, label, _d in PERMISSIONS if label.lower() == raw), None)


def switch_state(settings: dict, key: str) -> str:
    """on, off, or blocked: on, but "Actions on this computer" (the master switch) is off, so it does nothing."""
    if not settings.get(key):
        return "off"
    if key != MASTER and not settings.get(MASTER):
        return "blocked"
    return "on"


def enable_plan(settings: dict, key: str) -> list[str]:
    """The switches to turn on so ``key`` takes effect: the master switch first when it is off."""
    plan = [] if key == MASTER or settings.get(MASTER) else [MASTER]
    return plan + ([key] if not settings.get(key) or key == MASTER or plan else [])


_BLOCKED_WORDS = re.compile(r"\b(permission|permissions|turned off|switched off|is off|are off|disabled|not allowed|"
                            r"not enabled|settings ?[›>] ?permissions)\b", re.I)
# ...and it is about the agent being stopped (or EchoSpeak's settings), not, say, an explanation of chmod.
_ABOUT_ITSELF = re.compile(r"(\bI can'?t\b|\bI cannot\b|\bI'?m not able\b|\bI am not able\b|\bunable to\b|\bmy \w+(?: \w+)? "
                           r"permissions?\b|\b(?:EchoSpeak|in) settings\b|Settings ?[›>]|^Error:|\bFailed:)", re.I | re.M)
_TOPICS = (
    ("allow_file_write", re.compile(r"\b(file|files|write|writing|create|creation|edit|editing|save|saving)\b", re.I)),
    ("allow_terminal_commands", re.compile(r"\b(terminal|command|commands|shell|run|running)\b", re.I)),
    ("allow_open_application", re.compile(r"\b(open apps?|application|applications|launch)\b", re.I)),
    ("allow_open_chrome", re.compile(r"\b(browser|chrome)\b", re.I)),
    ("allow_desktop_automation", re.compile(r"\b(desktop|click|mouse|keyboard)\b", re.I)),
    ("allow_self_modification", re.compile(r"\bself[- ]modification\b", re.I)),
)


def blocked_hint(texts: list[str], settings: dict) -> Optional[str]:
    """One line when an answer or a step says a permission blocked it and that switch really is off now.

    Names only switches that are off in ``settings`` (read fresh by the caller), so the hint is never a guess
    about the state, only about which switch the words were about.
    """
    said = " ".join(str(t or "") for t in texts)
    if not _BLOCKED_WORDS.search(said) or not _ABOUT_ITSELF.search(said):
        return None
    wanted = [key for key, pattern in _TOPICS if pattern.search(said)]
    off = [k for k in wanted if switch_state(settings, k) != "on"]
    if not off:
        return None
    names = [switch_label(k) for k in off]
    if not settings.get(MASTER):
        names.append(switch_label(MASTER))
    what = " and ".join(dict.fromkeys(names))
    verb = "is" if len(dict.fromkeys(names)) == 1 else "are"
    return f"{what} {verb} off · /permissions to turn {'it' if verb == 'is' else 'them'} on"


def toolset_rows(agent_toolsets: list[str], available: list[str], settings: dict) -> list[dict]:
    """An agent's tool groups for the terminal: id, the app's label, on/off, and the global switches still off."""
    ids = [t for t in TOOLSET_ORDER if t in available] + [t for t in available if t not in TOOLSET_ORDER]
    rows = []
    for tid in ids:
        needs = [switch_label(k) for k in TOOLSET_NEEDS.get(tid, ()) if switch_state(settings, k) != "on"]
        if needs and not settings.get(MASTER):
            needs.append(switch_label(MASTER))
        rows.append({"id": tid, "label": TOOLSET_INFO.get(tid, tid), "on": tid in agent_toolsets,
                     "needs": ", ".join(dict.fromkeys(needs))})
    return rows


def next_approval_mode(mode: str) -> str:
    if mode not in APPROVAL_CYCLE:
        return "smart"
    return APPROVAL_CYCLE[(APPROVAL_CYCLE.index(mode) + 1) % len(APPROVAL_CYCLE)]


# ── state outside the backend (per user) ────────────────────────────
def state_dir(env: Mapping[str, str] = os.environ) -> Path:
    if env.get("ECHOSPEAK_STATE_DIR", "").strip():
        return Path(env["ECHOSPEAK_STATE_DIR"]).expanduser()
    base = env.get("XDG_STATE_HOME", "").strip() or str(Path(env.get("HOME") or Path.home()) / ".local" / "state")
    return Path(base) / "echospeak"


def _prefs_path(env: Mapping[str, str]) -> Path:
    return state_dir(env) / "terminal.json"


def read_prefs(env: Mapping[str, str] = os.environ) -> dict:
    try:
        data = json.loads(_prefs_path(env).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_prefs(prefs: dict, env: Mapping[str, str] = os.environ) -> None:
    path = _prefs_path(env)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def folder_offer(cwd: str, env: Mapping[str, str] = os.environ) -> bool:
    """Whether to offer "work in this folder?" at start: a real folder, not / or the home folder itself,
    and not one the owner already said no to."""
    try:
        path = Path(cwd).resolve()
    except OSError:
        return False
    home = Path(env.get("HOME") or Path.home()).resolve()
    if not path.is_dir() or path == Path(path.anchor) or path == home:
        return False
    return str(path) not in (read_prefs(env).get("declined_folders") or [])


def decline_folder(cwd: str, env: Mapping[str, str] = os.environ) -> None:
    prefs = read_prefs(env)
    declined = [p for p in (prefs.get("declined_folders") or []) if isinstance(p, str)]
    path = str(Path(cwd).resolve())
    if path not in declined:
        prefs["declined_folders"] = (declined + [path])[-200:]
        write_prefs(prefs, env)


def forget_folder_decline(cwd: str, env: Mapping[str, str] = os.environ) -> None:
    prefs = read_prefs(env)
    path = str(Path(cwd).resolve())
    if path in (prefs.get("declined_folders") or []):
        prefs["declined_folders"] = [p for p in prefs["declined_folders"] if p != path]
        write_prefs(prefs, env)


# ── models ───────────────────────────────────────────────────────────
@dataclass
class ModelInfo:
    """One model that can be used now. Which program serves it is a detail: ``server`` is shown only to tell two
    models with the same name apart."""
    name: str
    provider: str
    local: bool = True
    size: int = 0              # bytes on disk, when the server says
    loaded: bool = False
    server: str = ""
    hint: str = ""


def gpu_vram_mib(timeout: float = 2.0) -> int:
    """Total VRAM of the largest NVIDIA GPU, or 0 when unknown."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return 0
    try:
        out = subprocess.run([exe, "--query-gpu=memory.total", "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=timeout, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    best = 0
    for line in out.splitlines():
        try:
            best = max(best, int(float(line.strip())))
        except ValueError:
            continue
    return best


def fit_hint(size_bytes: int, vram_mib: int) -> tuple[Optional[bool], str]:
    """Whether the weights plus ~1 GiB of KV cache/overhead fit in VRAM."""
    if not size_bytes:
        return None, ""
    gib = size_bytes / 1024 ** 3
    size = f"{gib:.1f} GB"
    if not vram_mib:
        return None, size
    need_mib = size_bytes / 1024 ** 2 + 1024
    if need_mib <= vram_mib:
        return True, f"{size} · fits your GPU"
    return False, f"{size} · slow: spills to RAM"


def connected_models(client: Client) -> tuple[list[ModelInfo], dict]:
    """(every model that can be used now, the saved default) from GET /provider/connected."""
    data = client.get("/provider/connected") or {}
    rows = [ModelInfo(one_line(m["model"], 200), str(m.get("provider") or ""), bool(m.get("local")),
                      int(m.get("size") or 0), bool(m.get("loaded")), one_line(m.get("provider_name"), 40))
            for m in data.get("models") or [] if isinstance(m, dict) and m.get("model")]
    return rows, data.get("default") if isinstance(data.get("default"), dict) else {}


def with_hints(models: list[ModelInfo], vram_mib: int = 0, current: tuple[str, str] = ("", "")) -> list[ModelInfo]:
    """The dim text beside each model: current, ready, where it runs, and its size when known."""
    names = [m.name for m in models]
    for m in models:
        parts = ["current"] if (m.provider, m.name) == current else []
        if m.loaded:
            parts.append("ready")
        parts.append("on this computer" if m.local else f"cloud · billed by {m.server}")
        if m.local and names.count(m.name) > 1:
            parts.append(m.server)
        size = fit_hint(m.size, vram_mib)[1]
        if size:
            parts.append(size)
        m.hint = " · ".join(parts)
    return models


def settings_answer(client: Client) -> dict:
    return client.get("/settings") or {}


def find_model(models: list[ModelInfo], name: str, provider: str = "", prefer: str = "") -> Optional[ModelInfo]:
    """The connected model with this name (any case); the ``prefer`` provider's one when two servers have it."""
    hits = [m for m in models if m.name.casefold() == name.casefold() and (not provider or m.provider == provider)]
    return next((m for m in hits if m.provider == prefer), hits[0] if hits else None)


def settings_of(client: Client) -> dict:
    return settings_answer(client).get("settings") or {}


def settings_notice(data: dict) -> str:
    """What the owner must know about their settings file itself (damaged, or not loaded), or ''."""
    return next((str(row.get("message") or "") for row in data.get("issues") or [] if row.get("key") == "settings_file"), "")


def model_saved(client: Client) -> tuple[bool, int]:
    """(whether settings.json holds the default model, its saved context window) from GET /settings."""
    data = client.get("/settings") or {}
    local = (data.get("overrides") or {}).get("local") or {}
    return bool(local.get("model_name")), int(((data.get("settings") or {}).get("local") or {}).get("context_length") or 0)


def revision_of(client: Client) -> int:
    """The settings revision (GET /settings/revision): changes whenever any look saves a setting."""
    return int((client.get("/settings/revision") or {}).get("revision") or 0)


def current_model(settings: dict) -> tuple[str, str]:
    """(provider, model) the global default uses."""
    if settings.get("use_local_models"):
        local = settings.get("local") if isinstance(settings.get("local"), dict) else {}
        return str(local.get("provider") or ""), str(local.get("model_name") or "")
    return "cloud", ""


def model_setup_reason(default: dict, models: list[ModelInfo]) -> str:
    """Why a model must be picked now, or '' when the saved one is connected (then nothing is asked)."""
    name = str(default.get("model") or "")
    if not name or name in {"auto", "default"}:
        return "No model is chosen yet."
    if not any(m.provider == default.get("provider") and m.name == name for m in models):
        return f"{name} isn't connected right now. These are:"
    return ""


def save_default_model(client: Client, model: ModelInfo, context_length: int = 0) -> dict:
    """Make this the model for new chats. The window is written only when the caller has one to set."""
    local: dict[str, Any] = {"provider": model.provider, "model_name": model.name}
    if context_length:
        local["context_length"] = int(context_length)
    return client.request("PUT", "/settings", body={"use_local_models": True, "local": local})


def context_windows(client: Client) -> dict:
    """GET /settings/context-windows: the choices for the current model, the configured and the served window."""
    return client.get("/settings/context-windows") or {}


def save_context_length(client: Client, tokens: int) -> dict:
    return client.request("PUT", "/settings", body={"local": {"context_length": int(tokens)}})


def set_preset_window(client: Client, tokens: int) -> dict:
    """POST /settings/context-window/preset: rewrite a preset-served model's window and restart its service."""
    return client.post("/settings/context-window/preset", {"tokens": int(tokens)})


def switch_session_model(client: Client, session_id: str, provider: str, model: str, base_url: str = "") -> dict:
    """POST /provider/switch with the session's current binding revision (CAS)."""
    info = client.get("/provider", session_id=session_id) or {}
    revision = int(info.get("binding_revision") or 1)
    if str(info.get("provider")) == provider and str(info.get("model")) == model:
        return {"success": True, "message": "Session already uses that model", "model": model}
    body: dict[str, Any] = {"provider": provider, "session_id": session_id, "expected_revision": revision, "model": model}
    if base_url:
        body["base_url"] = base_url
    return client.post("/provider/switch", body)


def unsettled(client: Client, session_id: str) -> list[dict]:
    """Work whose last action has an unknown outcome, so later changes wait: this chat's, else any other chat's."""
    for sid in dict.fromkeys((session_id, "")):
        works = (client.get("/lean/work", session_id=sid) or {}).get("works") or []
        if waiting := [w for w in works if w.get("status") == "unknown"]:
            return waiting
    return []


def settle(client: Client, work: dict, worked: bool) -> None:
    """Record what the owner found. It only ends the wait: nothing runs again."""
    client.post(f"/lean/work/{work['id']}", {
        "action": "ready", "revision": int(work.get("revision") or 0), "session_id": str(work.get("session_id") or ""),
        "reconciliation": "The owner checked: it worked." if worked else "The owner checked: it didn't work."})


def chat_effort(settings: dict) -> str:
    return str(settings.get("chat_reasoning_effort") or "medium")


def put_setting(client: Client, key: str, value: Any) -> dict:
    return client.request("PUT", "/settings", body={key: value})


def put_setting_many(client: Client, values: dict) -> dict:
    """Several settings in one write, so a switch and the master switch it needs change together."""
    return client.request("PUT", "/settings", body=dict(values))


def available(client: Client, path: str, **params: Any) -> bool:
    try:
        client.get(path, **params)
        return True
    except ApiError:
        return False
