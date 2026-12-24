"""
Configuration module for Echo Speak.
Loads environment variables and provides centralized configuration management.
"""

import os
import stat
import sys
import json
import time
from pathlib import Path
from dotenv import load_dotenv
from enum import Enum
from typing import Optional, Any
from pydantic import BaseModel

_DOTENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=_DOTENV_PATH)

BASE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BASE_DIR.parent.parent
_configured_data_dir = str(os.getenv("ECHOSPEAK_DATA_DIR", "") or "").strip()
DATA_DIR = Path(_configured_data_dir).expanduser().resolve() if _configured_data_dir else BASE_DIR / "data"
if os.getenv("ECHOSPEAK_TESTING", "").strip().lower() in {"1", "true", "yes"}:
    production_data_dir = (BASE_DIR / "data").resolve()
    if not _configured_data_dir or DATA_DIR.resolve() == production_data_dir:
        raise RuntimeError(
            "Tests must set ECHOSPEAK_DATA_DIR to an isolated non-production directory."
        )
DATA_DIR.mkdir(exist_ok=True)

MEMORY_DIR = DATA_DIR / "memory"
MEMORY_DIR.mkdir(exist_ok=True)

_configured_logs_dir = str(os.getenv("ECHOSPEAK_LOGS_DIR", "") or "").strip()
LOGS_DIR = Path(_configured_logs_dir).expanduser().resolve() if _configured_logs_dir else BASE_DIR / "logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)

DOCS_DIR = DATA_DIR / "documents"
DOCS_DIR.mkdir(exist_ok=True)
DOCS_INDEX_DIR = DOCS_DIR / "index"
DOCS_INDEX_DIR.mkdir(exist_ok=True)
DOCS_META_PATH = DOCS_DIR / "documents.json"

ARTIFACTS_DIR = DATA_DIR / "artifacts"
ARTIFACTS_DIR.mkdir(exist_ok=True)

FILE_MEMORY_DIR = DATA_DIR / "memory_files"
FILE_MEMORY_DIR.mkdir(exist_ok=True)

SKILLS_DIR = BASE_DIR / "skills"
WORKSPACES_DIR = BASE_DIR / "workspaces"
CRON_STATE_PATH = DATA_DIR / "cron_state.json"
WEBHOOK_SECRET_PATH = DATA_DIR / "webhook_secret.txt"

SETTINGS_PATH = DATA_DIR / "settings.json"
SETTINGS_SECRETS_PATH = DATA_DIR / "settings.secrets.json"
_CREDENTIAL_REFS_KEY = "_credential_refs"
_SETTINGS_CREDENTIAL_REF_KEY = "runtime_settings"

SECRET_TOP_LEVEL_SETTINGS = {
    "api_auth_key",
    "discord_bot_token",
    "webhook_secret",
    "webhook_secret_path",
    "brave_search_api_key",
    "tavily_api_key",
    "minimax_api_key",
    "odds_api_key",
    "email_password",
    "telegram_bot_token",
    "spotify_client_secret",
    "spotify_token_path",
    "notion_token",
    "github_token",
    "home_assistant_token",
    "google_calendar_credentials_path",
    "google_calendar_token_path",
    "a2a_auth_key",
    "twitch_client_secret",
    "twitch_eventsub_secret",
    "twitch_bot_access_token",
    "twitter_client_secret",
    "twitter_access_token",
    "twitter_access_token_secret",
    "twitter_bearer_token",
    "runway_api_key",
    "elevenlabs_api_key",
}

SECRET_NESTED_SETTINGS = {
    "openai": {"api_key"},
    "gemini": {"api_key"},
    "anthropic": {"api_key"},
    "xai": {"api_key"},
}

_MCP_SECRET_KEYS = {
    "headers",
    "env",
    "auth",
    "oauth",
    "cookies",
    "authorization",
    "password",
    "token",
    "api_key",
    "client_secret",
    "private_key",
    "private_key_path",
    "certificate",
    "certificate_path",
    "cert",
    "cert_path",
}


def _url_contains_userinfo(value: Any) -> bool:
    if not isinstance(value, str) or "://" not in value:
        return False
    try:
        from urllib.parse import urlsplit

        parsed = urlsplit(value)
        return parsed.username is not None or parsed.password is not None
    except Exception:
        return False


def _extract_mcp_secret_overrides(value: Any) -> Any:
    if not isinstance(value, dict):
        return {}
    out: dict[str, Any] = {}
    for server_name, raw in value.items():
        if not isinstance(raw, dict):
            continue
        secret_row: dict[str, Any] = {}
        for key, child in raw.items():
            low = str(key or "").strip().lower()
            if low in _MCP_SECRET_KEYS or any(
                marker in low
                for marker in ("secret", "password", "token", "private_key", "api_key")
            ):
                if child not in (None, "", {}, []):
                    secret_row[str(key)] = _copy_jsonish(child)
            elif low in {"url", "endpoint"} and _url_contains_userinfo(child):
                secret_row[str(key)] = child
        if secret_row:
            out[str(server_name)] = secret_row
    return out


def _strip_mcp_secret_overrides(value: Any) -> Any:
    if not isinstance(value, dict):
        return {}
    out = _copy_jsonish(value)
    for _server_name, raw in out.items():
        if not isinstance(raw, dict):
            continue
        for key in list(raw):
            low = str(key or "").strip().lower()
            child = raw.get(key)
            if (
                low in _MCP_SECRET_KEYS
                or any(marker in low for marker in ("secret", "password", "token", "private_key", "api_key"))
                or (low in {"url", "endpoint"} and _url_contains_userinfo(child))
            ):
                raw.pop(key, None)
    return out


def _read_json_dict(path: Path) -> dict[str, Any]:
    try:
        if not path.exists():
            return {}
        raw = path.read_text(encoding="utf-8").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


class SettingsFileError(OSError):
    """settings.json is there but can't be read. Nothing may take that for "no settings", or privacy goes back to
    its default and the next save replaces the file."""


class SettingsFileDamaged(SettingsFileError):
    """settings.json can be read, but what it holds isn't settings."""


class SettingsNotInUse(RuntimeError):
    """The saved settings couldn't be loaded; the ones from before stay in use."""


# In settings.json after a start with a damaged file: the name of the copy that was kept.
DAMAGED_COPY_KEY = "_damaged_settings_copy"


def _read_settings_file() -> dict[str, Any]:
    """What settings.json holds; nothing when there is no such file. Raises SettingsFileError."""
    try:
        raw = SETTINGS_PATH.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except OSError as exc:
        raise SettingsFileError(f"settings.json can't be read ({exc.strerror or type(exc).__name__})") from exc
    return _parse_settings(raw)


def _parse_settings(raw: bytes) -> dict[str, Any]:
    try:
        if not raw.strip():
            raise ValueError("it is empty")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("it doesn't hold settings")
        return data
    except (ValueError, RecursionError) as exc:
        raise SettingsFileDamaged(f"settings.json is damaged ({exc})") from exc


def _set_damaged_settings_aside() -> None:
    """Keep a copy of a damaged settings.json and put a new one in its place that starts in Offline mode."""
    raw = SETTINGS_PATH.read_bytes()
    try:
        _parse_settings(raw)
        return   # another EchoSpeak process was first
    except SettingsFileDamaged:
        pass
    copy = SETTINGS_PATH.with_name(f"settings.damaged-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.json")
    with os.fdopen(os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    _write_json_dict(SETTINGS_PATH, {"privacy_mode": "offline", DAMAGED_COPY_KEY: copy.name})


def _why(exc: BaseException) -> str:
    """The reason in words that can be shown: any other error may quote a setting, and with it a saved key."""
    if isinstance(exc, SettingsFileError):
        return str(exc)
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return f"loading them stopped with a {type(exc).__name__}"


def _json_env(name: str, default: Any) -> Any:
    """A JSON value from the environment, or ``default`` when unset or malformed."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = json.loads(raw)
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def _write_json_dict(path: Path, payload: dict[str, Any], *, chmod_owner_only: bool = False) -> None:
    """Replace the file in one step: a crash or a full disk midway leaves the old one, never half of the new one."""
    from agent.atomic_replace import replace

    path = path.resolve()   # a linked settings file stays a link
    path.parent.mkdir(parents=True, exist_ok=True)
    existing_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    temp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if chmod_owner_only else 0o666),
                       "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        if existing_mode is not None and not chmod_owner_only:
            os.chmod(temp, existing_mode)
        replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _copy_jsonish(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _copy_jsonish(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy_jsonish(v) for v in value]
    return value


def is_packaged() -> bool:
    """Running from the installed desktop app (PyInstaller), not a source checkout."""
    import sys

    return bool(getattr(sys, "frozen", False))


def app_install_dir() -> Optional[Path]:
    """Where the installed app lives (…\\AppData\\Local\\EchoSpeak), or None in a source checkout.

    In the installed app REPO_ROOT resolves here too. It holds executables and
    libraries, never the user's work, so it must not be a default file folder.
    """
    return REPO_ROOT.resolve() if is_packaged() else None


def default_workspace() -> Path:
    """The default file folder when no project is attached: the owner's Documents, else a folder of EchoSpeak's own.

    The same whether EchoSpeak is installed or runs from source. From source it used to be the source checkout:
    the owner's everyday `echospeak` command runs from source, so every agent without a project was told its files
    were EchoSpeak's own code ("I can only work in …/echospeak-five-model-harness", live re-test, 17 November 2026).
    A developer who wants the checkout sets FILE_TOOL_ROOT.

    Never the home folder itself (#207). With no Documents folder the fallback used to be home, which made every
    file under it readable without asking: on 25 November 2026 Chat's file_read read ~/private/secret.txt that way.
    The fallback is ~/EchoSpeak, created by _workspace_root when it is actually used. Anything else in home is
    outside the folder, so a read there asks the owner (agent/lean/file_access.py).
    """
    documents = Path.home() / "Documents"
    return documents if documents.is_dir() else Path.home() / "EchoSpeak"


def _workspace_root(value: Any) -> str:
    """FILE_TOOL_ROOT, with a missing or install-folder value replaced by the default workspace."""
    default = default_workspace()
    resolved = _resolve_repo_path(value or str(default), default)
    install = app_install_dir()
    if install is not None:
        try:
            if Path(resolved).resolve() == install or install in Path(resolved).resolve().parents:
                resolved = str(default.resolve())
        except Exception:
            pass
    try:
        if Path(resolved) == default.resolve() and not default.exists():
            # Only the fallback can be missing (Documents is chosen because it exists). If it can't be created the
            # folder stays missing and every read asks; the default never widens to home.
            default.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return resolved


def _resolve_repo_path(value: Any, default: Path = REPO_ROOT) -> str:
    raw = str(value or "").strip()
    target = default if not raw else Path(raw).expanduser()
    if not target.is_absolute():
        target = default / target
    try:
        return str(target.resolve())
    except Exception:
        return str(target)


def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> dict[str, Any]:
    out = dict(dst or {})
    for k, v in (src or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out.get(k) or {}, v)
        else:
            out[k] = _copy_jsonish(v)
    return out


# Apps open_application refuses by default: tools that change Windows' own system and
# security settings. The owner can edit the list (Settings › Permissions › Blocked apps).
DEFAULT_APP_BLOCKLIST = ["regedit", "gpedit.msc", "secpol.msc", "msconfig", "diskpart", "bcdedit"]
APP_NAME_LIST_KEYS = ("open_application_blocklist", "open_application_favorites")


def _migrate_app_allowlist(payload: dict[str, Any]) -> dict[str, Any]:
    """Allowed apps (a whitelist) became Favorite apps (suggestions only) in 11.10.

    Existing entries keep working as names Echo can suggest; launching no longer
    needs them. The blocklist is untouched.
    """
    if "open_application_allowlist" not in payload:
        return payload
    old = _normalize_open_application_allowlist(payload.pop("open_application_allowlist"))
    payload["open_application_favorites"] = _normalize_open_application_allowlist(
        list(_normalize_open_application_allowlist(payload.get("open_application_favorites"))) + old)
    try:
        _write_json_dict(SETTINGS_PATH, payload)
    except OSError:
        pass
    return payload


def _normalize_open_application_allowlist(value: Any) -> list[str]:
    """Canonical string[] for app-name lists (blocked apps, favorite apps).

    Accepts list, tuple, or legacy comma/newline/semicolon-separated string.
    Entries may contain spaces and hyphens; only separators split tokens.
    """
    parts: list[str] = []
    if isinstance(value, (list, tuple, set)):
        for item in value:
            parts.extend(str(item or "").replace("\n", ",").replace(";", ",").split(","))
    elif value is None:
        parts = []
    else:
        parts = str(value).replace("\n", ",").replace(";", ",").split(",")
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        token = " ".join(str(part or "").strip().lower().split())
        if not token or token in seen:
            continue
        seen.add(token)
        out.append(token)
    return out


def _extract_secret_overrides(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    out: dict[str, Any] = {}
    for key in SECRET_TOP_LEVEL_SETTINGS:
        if key not in payload:
            continue
        value = payload.get(key)
        if isinstance(value, str):
            value = value.strip()
            if not value or value == "***":
                continue
        if value is None:
            continue
        out[key] = value
    for section, secret_keys in SECRET_NESTED_SETTINGS.items():
        patch = payload.get(section)
        if not isinstance(patch, dict):
            continue
        section_out: dict[str, Any] = {}
        for secret_key in secret_keys:
            if secret_key not in patch:
                continue
            value = patch.get(secret_key)
            if isinstance(value, str):
                value = value.strip()
                if not value or value == "***":
                    continue
            if value is None:
                continue
            section_out[secret_key] = value
        if section_out:
            out[section] = section_out
    mcp_secrets = _extract_mcp_secret_overrides(payload.get("mcp_servers"))
    if mcp_secrets:
        out["mcp_servers"] = mcp_secrets
    return out


def _strip_secret_overrides(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    out = _copy_jsonish(payload)
    for key in SECRET_TOP_LEVEL_SETTINGS:
        out.pop(key, None)
    for section, secret_keys in SECRET_NESTED_SETTINGS.items():
        patch = out.get(section)
        if not isinstance(patch, dict):
            continue
        for secret_key in secret_keys:
            patch.pop(secret_key, None)
        if not patch:
            out.pop(section, None)
    if isinstance(out.get("mcp_servers"), dict):
        out["mcp_servers"] = _strip_mcp_secret_overrides(out.get("mcp_servers"))
    return out


_V10_MARKER = DATA_DIR / ".settings-migrated-v10"


def _migrate_v10_defaults(payload: dict[str, Any]) -> dict[str, Any]:
    """Once, on upgrade to 10.0: move the terminal to the new defaults.

    Before 10.0 the terminal was either sandbox-only or this-PC-only and the
    sandbox was always online. 10.0 defaults to "auto" (sandbox when Docker
    runs) with internet on request. Later choices in Settings are kept.
    """
    if _V10_MARKER.exists():
        return payload
    changed = False
    if str(payload.get("terminal_execution_mode") or "").strip().lower() in {"host", "docker"}:
        payload["terminal_execution_mode"] = "auto"
        changed = True
    if str(payload.get("terminal_docker_network") or "").strip().lower() == "bridge":
        payload["terminal_docker_network"] = "ask"
        changed = True
    try:
        if changed:
            _write_json_dict(SETTINGS_PATH, payload)
        _V10_MARKER.write_text("terminal defaults moved to auto/ask\n", encoding="utf-8")
    except OSError:
        pass
    return payload


_CONTEXT_32K_MARKER = DATA_DIR / ".settings-migrated-context-32k"


def _migrate_context_32k(payload: dict[str, Any]) -> dict[str, Any]:
    """Once: move a local Ollama window saved at the old 16K default to the new 32K standard (campaign 25 Nov 2026).

    16,384 was the terminal's saved default before 32K became standard (agent/context_windows.py), so a saved
    16K is moved once. The marker keeps a 16K chosen afterwards: 16K stays a supported choice.
    """
    if _CONTEXT_32K_MARKER.exists():
        return payload
    local = payload.get("local") if isinstance(payload.get("local"), dict) else None
    changed = False
    if local and str(local.get("provider") or "ollama").strip().lower() == "ollama":
        try:
            if int(local.get("context_length") or 0) == 16384:
                local["context_length"] = 32768
                changed = True
        except (TypeError, ValueError):
            pass
    try:
        if changed:
            _write_json_dict(SETTINGS_PATH, payload)
        _CONTEXT_32K_MARKER.write_text("local context window 16384 -> 32768 (once)\n" if changed else "nothing to move\n",
                                       encoding="utf-8")
    except OSError:
        pass
    return payload


def _migrate_read_aloud(payload: dict) -> dict:
    """The terminal's own read-aloud key becomes the shared one, unless the shared one is already saved."""
    if isinstance(payload, dict) and "voice_read_aloud_terminal" in payload:
        payload = dict(payload)
        old = payload.get("voice_read_aloud_terminal")
        if isinstance(old, str):   # the same reading as apply_overrides: "false", "0", "off" are off
            old = old.strip().lower() in {"1", "true", "yes", "on"}
        if "voice_read_aloud" not in payload:
            payload["voice_read_aloud"] = bool(old)
    return payload


# Settings retired in 10.0 with the classic settings screen: nothing reads them
# any more (see docs/research/harness-review-2026-10-02.md, part C). Dropped from saved
# settings so they don't linger; every setting still in use keeps its value.
RETIRED_SETTING_KEYS = frozenset({
    "cron_enabled", "cron_state_path", "trace_enabled", "trace_path", "disable_native_tool_calling",
    "use_tool_calling_llm", "discord_bot_auto_confirm", "telegram_auto_confirm", "allow_discord_webhook",
    "discord_webhook_url", "multi_agent_enabled", "notification_channels", "orchestration_max_subtasks",
    "orchestration_timeout", "summary_keep_last_turns", "summary_trigger_turns", "a2a_known_agents",
    "sports_live_enabled", "action_parser_heuristic_bypass", "action_plan_enabled", "allowed_commands",
    "calendar_provider", "command_prefix", "echo_resolution_enabled", "email_max_results", "ffmpeg_path",
    "ffprobe_path", "generation_local_provider", "llm_trim_reserve_tokens", "model_control_max_loops",
    "research_max_attempts_per_requirement", "research_max_context_tokens", "research_max_external_calls",
    "research_max_sources_per_requirement", "research_max_time_seconds", "skill_curator_interval_minutes",
    "threading_auto_title", "threading_enabled", "turn_understanding_diagnostic_preview",
    "turn_understanding_max_output_tokens", "turn_understanding_probe_timeout_seconds",
    "turn_understanding_retry_max_output_tokens", "turn_understanding_timeout_max_seconds",
    "turn_understanding_timeout_seconds", "vertex_location", "video_ffprobe_timeout_seconds",
    # 11.18.15: the Companion's "Humour" setting changed nothing (the live path never read it).
    "companion_humor",
    # 11.18.15: moved into voice_read_aloud (_migrate_read_aloud runs first).
    "voice_read_aloud_terminal",
})


def _drop_retired_settings(payload: dict[str, Any]) -> dict[str, Any]:
    retired = [key for key in payload if key in RETIRED_SETTING_KEYS]
    if not retired:
        return payload
    for key in retired:
        payload.pop(key, None)
    try:
        _write_json_dict(SETTINGS_PATH, payload)
    except OSError:
        pass
    return payload


def _saved_secrets(credential_ref: str) -> dict[str, Any]:
    """The stored keys and tokens. Raises when they exist but can't be read (a locked, missing or silent keyring)."""
    from agent.credential_broker import CredentialBrokerError, CredentialNotFoundError, get_credential_broker
    from agent.credential_posix import WrappingKeyUnavailable

    try:
        broker = get_credential_broker()
        try:
            resolved = broker.resolve(credential_ref)
        except CredentialNotFoundError:
            if (broker.root / f"{credential_ref.rsplit('/', 1)[-1]}.bin").exists():
                raise   # sealed keys are there, only their index entry is not
            return {}   # nothing left to protect
        if not isinstance(resolved, dict):
            raise ValueError("The stored keys are not in a form EchoSpeak knows.")
        return resolved
    except Exception as exc:
        folder, reason = DATA_DIR / "credentials", exc
        while isinstance(reason.__cause__, WrappingKeyUnavailable):   # the plain reason, without the advice for a first setup around it
            reason = reason.__cause__
        first = ("unlock your desktop keyring" if "keyring" in str(exc) else
                 f"put the key file {folder / 'wrapping.key'} back" if "key file is missing" in str(exc) else "")
        first = f"First {first}, restart EchoSpeak and try again" if first else "First restart EchoSpeak and try again"
        raise CredentialBrokerError(
            f"This change was not saved, so your saved keys stay safe. {first}. Only if the keys are gone for good, "
            f"move (don't delete) the folder {folder}, restart, and enter your keys and sign-ins again. Moving it back "
            f"later won't reconnect the old keys. (Reason: {str(reason).rstrip('.')}.)") from exc


def _store_with_secrets(public_payload: dict[str, Any], secret_payload: dict[str, Any], refs: dict[str, Any]) -> None:
    """Seal the secrets, then save the other settings with the reference to them, then empty the old plain file."""
    from agent.credential_broker import get_credential_broker

    broker = get_credential_broker()
    current_ref = str(refs.get(_SETTINGS_CREDENTIAL_REF_KEY) or "").strip()
    new_ref = broker.put(secret_payload, label="EchoSpeak runtime Settings", reference=current_ref)
    try:
        _write_json_dict(SETTINGS_PATH, {**public_payload,
                                         _CREDENTIAL_REFS_KEY: {**refs, _SETTINGS_CREDENTIAL_REF_KEY: new_ref}})
    except Exception:
        if not current_ref:
            broker.delete(new_ref)   # nothing points to this copy
        raise
    _write_json_dict(SETTINGS_SECRETS_PATH, {}, chmod_owner_only=True)


def read_runtime_override_payload(include_secrets: bool = True, migrate_legacy: bool = True) -> dict[str, Any]:
    """The saved settings. When the secrets are left out, or can't be read, the payload carries _CREDENTIAL_REFS_KEY:
    write_runtime_override_payload then keeps the stored ones. Raises SettingsFileError."""
    public_payload = _drop_retired_settings(_migrate_read_aloud(_migrate_app_allowlist(_migrate_context_32k(_migrate_v10_defaults(_read_settings_file())))))
    refs = public_payload.get(_CREDENTIAL_REFS_KEY)
    refs = dict(refs) if isinstance(refs, dict) else {}
    secret_payload: dict[str, Any] = {}
    credential_ref = str(refs.get(_SETTINGS_CREDENTIAL_REF_KEY) or "").strip()
    if credential_ref and (include_secrets or migrate_legacy):
        try:
            secret_payload = _saved_secrets(credential_ref)
        except Exception:
            return public_payload   # with its reference: the other settings still count
    legacy_secret_file = (
        _read_json_dict(SETTINGS_SECRETS_PATH)
        if (include_secrets or migrate_legacy)
        else {}
    )
    if legacy_secret_file:
        secret_payload = _deep_merge(secret_payload, legacy_secret_file)
    legacy_secret_payload = _extract_secret_overrides(public_payload)
    if legacy_secret_payload:
        secret_payload = _deep_merge(secret_payload, legacy_secret_payload)
    if migrate_legacy and (legacy_secret_payload or legacy_secret_file):
        try:
            # Successful DPAPI migration removes the plaintext authority. The
            # durable values are preserved by the opaque credential reference.
            without_secrets = _strip_secret_overrides(public_payload)
            _store_with_secrets(without_secrets, secret_payload, refs)
            public_payload = without_secrets
        except Exception:
            # No keyring, a folder that can't be written, a full disk: the keys stay where they are and still work.
            # Raising here would make every caller treat all saved settings as missing.
            pass
    public_payload.pop(_CREDENTIAL_REFS_KEY, None)
    if include_secrets:
        return _deep_merge(public_payload, secret_payload)
    # Marks a payload whose secrets were left out, so writing it back can't be read as "delete them".
    public_payload[_CREDENTIAL_REFS_KEY] = refs
    return public_payload


def look_up_keys(payload: dict[str, Any] | None = None) -> None:
    """Ask the keyring for the key that reading the settings, or saving ``payload``, will need. It can take until the
    keyring's time limit, so async code runs this in a thread first; the read or save itself then has the answer."""
    if os.name == "nt":
        return
    from agent import credential_posix
    from agent.credential_broker import get_credential_broker

    public_payload = _read_json_dict(SETTINGS_PATH)
    refs = public_payload.get(_CREDENTIAL_REFS_KEY)
    credential_ref = str((refs if isinstance(refs, dict) else {}).get(_SETTINGS_CREDENTIAL_REF_KEY) or "").strip()
    try:
        if credential_ref:
            _saved_secrets(credential_ref)
    except Exception:
        pass   # the read or save says so where it matters
    try:
        if (_extract_secret_overrides(payload or {}) or _extract_secret_overrides(public_payload)
                or _read_json_dict(SETTINGS_SECRETS_PATH)):   # these will be sealed
            credential_posix.wrapping_key(get_credential_broker().root, create=False)
    except Exception:
        pass


def _changes_secrets(payload: dict[str, Any], existing_public: dict[str, Any]) -> bool:
    """Whether a payload read without its secrets sets or clears one. A changed connector counts: its keys belong to
    the server they were entered for."""
    public = {key: value for key, value in payload.items() if key != _CREDENTIAL_REFS_KEY}
    return (_strip_secret_overrides(public) != public
            or (public.get("mcp_servers") or {}) != (existing_public.get("mcp_servers") or {}))


def _with_saved_secrets(payload: dict[str, Any], credential_ref: str) -> dict[str, Any]:
    """A payload that was read without its secrets, with the saved ones put back under its own changes."""
    if credential_ref:
        _saved_secrets(credential_ref)   # raises, and nothing is written, when they can't be read
    saved = _extract_secret_overrides(read_runtime_override_payload(include_secrets=True, migrate_legacy=False))
    if "mcp_servers" in saved:   # a server taken out of the payload takes its secrets with it
        kept = payload.get("mcp_servers") if isinstance(payload.get("mcp_servers"), dict) else {}
        saved["mcp_servers"] = {name: row for name, row in saved["mcp_servers"].items() if name in kept}
    return _deep_merge(saved, {key: value for key, value in payload.items() if key != _CREDENTIAL_REFS_KEY})


def write_runtime_override_payload(overrides: dict[str, Any]) -> None:
    """Replace the saved settings. A secret missing from a full payload is deleted; one missing from a payload read
    without its secrets is kept. A change to secrets that can't be read raises CredentialBrokerError, and a file that
    can't be read is not replaced: SettingsFileError."""
    payload = overrides if isinstance(overrides, dict) else {}
    try:
        existing_public = _read_settings_file()
    except SettingsFileDamaged as exc:
        raise SettingsFileDamaged(f"{exc}, so the change isn't saved. Restart EchoSpeak: it keeps a copy of the damaged "
                                  "file and starts with a new one") from exc
    refs = existing_public.get(_CREDENTIAL_REFS_KEY)
    refs = dict(refs) if isinstance(refs, dict) else {}
    current_ref = str(refs.get(_SETTINGS_CREDENTIAL_REF_KEY) or "").strip()
    if _CREDENTIAL_REFS_KEY in payload:
        if not _changes_secrets(payload, existing_public):
            # Nothing here needs the stored keys, so a locked keyring doesn't stop it.
            public_payload = {key: value for key, value in payload.items() if key != _CREDENTIAL_REFS_KEY}
            _write_json_dict(SETTINGS_PATH, {**public_payload, **({_CREDENTIAL_REFS_KEY: refs} if refs else {})})
            return
        payload = _with_saved_secrets(payload, current_ref)
    public_payload = _strip_secret_overrides(payload)
    secret_payload = _extract_secret_overrides(payload)
    public_payload.pop(_CREDENTIAL_REFS_KEY, None)
    if secret_payload:
        _store_with_secrets(public_payload, secret_payload, refs)
    else:
        _write_json_dict(SETTINGS_PATH, public_payload)
        if current_ref:
            try:
                from agent.credential_broker import get_credential_broker

                get_credential_broker().delete(current_ref)
            except Exception:
                pass
        if _read_json_dict(SETTINGS_SECRETS_PATH):   # a failure here is an error: the cleared key would come back
            _write_json_dict(SETTINGS_SECRETS_PATH, {}, chmod_owner_only=True)


class DiscordUserRole(str, Enum):
    """Permission tiers for Discord users interacting with EchoSpeak."""
    OWNER = "owner"        # Full access - auto-confirm, all tools, memory write
    TRUSTED = "trusted"    # Moderate access - safe + moderate tools, memory write, confirm destructive
    PUBLIC = "public"      # Minimal access - safe conversational tools only, no memory write


class ModelProvider(str, Enum):
    """Supported model providers."""
    OPENAI = "openai"
    GEMINI = "gemini"
    ANTHROPIC = "anthropic"
    XAI = "xai"
    OLLAMA = "ollama"
    LM_STUDIO = "lmstudio"
    LOCALAI = "localai"
    LLAMA_CPP = "llama_cpp"
    VLLM = "vllm"


class LocalModelConfig(BaseModel):
    """Configuration for local model providers."""
    provider: ModelProvider = ModelProvider.LM_STUDIO
    base_url: str = "http://localhost:1234"
    # Empty until chosen; the runtime falls back to whatever the app has loaded.
    model_name: str = ""
    temperature: float = 0.7
    max_tokens: int = 4096
    context_length: int = 32768
    gpu_layers: int = -1
    use_mmap: bool = True
    use_mlock: bool = False
    threads: Optional[int] = None


class OpenAIConfig(BaseModel):
    """Configuration for OpenAI models."""
    api_key: str = ""
    model: str = "gpt-4o-mini"
    temperature: float = 0.7
    max_tokens: int = 4096


class GeminiConfig(BaseModel):
    """Configuration for Google Gemini models."""
    api_key: str = ""
    model: str = "gemini-3.5-flash"
    temperature: float = 0.7
    max_tokens: int = 8192


class AnthropicConfig(OpenAIConfig):
    model: str = ""
    max_tokens: int = 8192
    workspace_id: str = ""


class XAIConfig(OpenAIConfig):
    model: str = ""
    max_tokens: int = 8192


class EmbeddingConfig(BaseModel):
    """Configuration for embedding models."""
    provider: ModelProvider = ModelProvider.OLLAMA
    model: str = "text-embedding-3-small"
    local_model_path: Optional[str] = None
    local_model_type: str = "nomic-embed-text"


class VoiceConfig(BaseModel):
    """Configuration for voice I/O."""
    rate: int = 150
    volume: float = 1.0
    timeout: float = 3.0
    phrase_limit: float = 5.0
    engine: str = "auto"


class PersonaPlexConfig(BaseModel):
    """Configuration for PersonaPlex streaming audio."""
    enabled: bool = False
    url: str = "ws://localhost:8998/api/chat"
    text_prompt: str = ""
    voice_prompt: str = ""
    voice: str = ""
    audio_temperature: float = 0.7
    text_temperature: float = 0.7
    audio_topk: int = 50
    text_topk: int = 50
    sample_rate: int = 24000
    channels: int = 1
    frame_ms: int = 20
    input_device: Optional[str] = None
    output_device: Optional[str] = None
    extra_query: str = ""
    handshake_json: str = ""
    ssl_verify: bool = True
    connect_timeout: float = 10.0
    ping_interval: float = 20.0
    ping_timeout: float = 20.0


class SoulConfig(BaseModel):
    """Configuration for SOUL.md personality system (v5.1.0)."""
    enabled: bool = True
    path: str = "./SOUL.md"
    max_chars: int = 8000


class APIConfig(BaseModel):
    """Configuration for API server."""
    host: str = "127.0.0.1"
    port: int = 8000
    workers: int = 1


class CompensatoryPatchesConfig(BaseModel):
    """Configuration for legacy Gemma-era compensatory query loops (v8.0)."""
    ensure_deep_scan: bool = True
    ensure_active_work_continuity: bool = True
    ensure_live_web_search: bool = True
    ensure_weather_uses_evidence: bool = True
    ensure_web_answer_no_give_up: bool = True
    ensure_search_capability_honesty: bool = True
    ensure_no_regreet_after_partials: bool = True


class Config:
    """Main configuration class for Echo Speak."""

    def __init__(self):
        self._load_env_vars()
        try:
            try:
                self._load_runtime_overrides()
            except SettingsFileDamaged as damaged:
                try:
                    _set_damaged_settings_aside()
                except OSError:
                    raise damaged
                self._load_runtime_overrides()
        except Exception as exc:
            self._start_without_saved_settings(exc)
        if self.settings_notice:
            from loguru import logger

            logger.warning(self.settings_notice)

    def _load_env_vars(self):
        """Load configuration from environment variables."""
        self.settings_notice = ""   # what the owner must know about their saved settings
        local_provider_raw = os.getenv("LOCAL_MODEL_PROVIDER", "lmstudio")
        embedding_provider_raw = os.getenv("EMBEDDING_PROVIDER", "ollama")  # local; cloud embeddings only when chosen
        try:
            local_provider = ModelProvider(local_provider_raw)
        except Exception:
            local_provider = ModelProvider.LM_STUDIO
        try:
            embedding_provider = ModelProvider(embedding_provider_raw)
        except Exception:
            embedding_provider = ModelProvider.OLLAMA

        embedding_model_env = os.getenv("EMBEDDING_MODEL")
        embedding_model_default = "text-embedding-3-small"
        if embedding_provider == ModelProvider.LM_STUDIO and not embedding_model_env:
            embedding_model_default = "text-embedding-nomic-embed-text-v1.5"

        self.openai = OpenAIConfig(
            api_key=os.getenv("OPENAI_API_KEY", ""),
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            temperature=float(os.getenv("OPENAI_TEMPERATURE", "0.7")),
            max_tokens=int(os.getenv("OPENAI_MAX_TOKENS", "4096"))
        )

        self.gemini = GeminiConfig(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
            temperature=float(os.getenv("GEMINI_TEMPERATURE", "0.7")),
            max_tokens=int(os.getenv("GEMINI_MAX_TOKENS", "8192"))
        )

        self.anthropic = AnthropicConfig(api_key=os.getenv("ANTHROPIC_API_KEY", ""), model=os.getenv("ANTHROPIC_MODEL", ""), workspace_id=os.getenv("ANTHROPIC_WORKSPACE_ID", ""))
        self.xai = XAIConfig(api_key=os.getenv("XAI_API_KEY", ""), model=os.getenv("XAI_MODEL", ""))

        default_cloud_provider_env = os.getenv("DEFAULT_CLOUD_PROVIDER", "").strip().lower()
        if default_cloud_provider_env in {ModelProvider.OPENAI.value, ModelProvider.GEMINI.value, ModelProvider.ANTHROPIC.value, ModelProvider.XAI.value}:
            default_cloud_provider_raw = default_cloud_provider_env
        else:
            default_cloud_provider_raw = next((p for p in ("openai", "gemini", "anthropic", "xai") if getattr(self, p).api_key.strip()), "openai")
        self.default_cloud_provider = default_cloud_provider_raw

        self.local = LocalModelConfig(
            provider=local_provider,
            base_url=os.getenv("LOCAL_MODEL_URL", "http://localhost:1234"),
            model_name=os.getenv("LOCAL_MODEL_NAME", ""),
            temperature=float(os.getenv("LOCAL_MODEL_TEMPERATURE", "0.7")),
            max_tokens=int(os.getenv("LOCAL_MODEL_MAX_TOKENS", "4096")),
            context_length=int(os.getenv("LOCAL_MODEL_CONTEXT", "32768")),
            gpu_layers=int(os.getenv("LOCAL_MODEL_GPU_LAYERS", "-1")),
            use_mmap=os.getenv("LOCAL_MODEL_USE_MMAP", "true").lower() == "true",
            use_mlock=os.getenv("LOCAL_MODEL_USE_MLOCK", "false").lower() == "true",
            threads=int(os.getenv("LOCAL_MODEL_THREADS", "0")) if os.getenv("LOCAL_MODEL_THREADS") else None
        )

        try:
            configured_profiles = json.loads(os.getenv("MODEL_CAPABILITY_PROFILES", "{}") or "{}")
            self.model_capability_profiles = configured_profiles if isinstance(configured_profiles, dict) else {}
        except Exception:
            self.model_capability_profiles = {}

        self.embedding = EmbeddingConfig(
            provider=embedding_provider,
            model=embedding_model_env or embedding_model_default,
            local_model_path=os.getenv("LOCAL_EMBEDDING_PATH", None),
            local_model_type=os.getenv("LOCAL_EMBEDDING_TYPE", "nomic-embed-text")
        )

        self.voice = VoiceConfig(
            rate=int(os.getenv("VOICE_RATE", "150")),
            volume=float(os.getenv("VOICE_VOLUME", "1.0")),
            timeout=float(os.getenv("VOICE_TIMEOUT", "3.0")),
            phrase_limit=float(os.getenv("PHRASE_LIMIT", "5.0")),
            engine=os.getenv("VOICE_ENGINE", "auto")
        )

        self.personaplex = PersonaPlexConfig(
            enabled=os.getenv("PERSONAPLEX_ENABLED", "false").lower() == "true",
            url=os.getenv("PERSONAPLEX_URL", "ws://localhost:8998/api/chat").strip() or "ws://localhost:8998/api/chat",
            text_prompt=os.getenv("PERSONAPLEX_TEXT_PROMPT", ""),
            voice_prompt=os.getenv("PERSONAPLEX_VOICE_PROMPT", ""),
            voice=os.getenv("PERSONAPLEX_VOICE", ""),
            audio_temperature=float(os.getenv("PERSONAPLEX_AUDIO_TEMPERATURE", "0.7")),
            text_temperature=float(os.getenv("PERSONAPLEX_TEXT_TEMPERATURE", "0.7")),
            audio_topk=int(os.getenv("PERSONAPLEX_AUDIO_TOPK", "50")),
            text_topk=int(os.getenv("PERSONAPLEX_TEXT_TOPK", "50")),
            sample_rate=int(os.getenv("PERSONAPLEX_SAMPLE_RATE", "24000")),
            channels=int(os.getenv("PERSONAPLEX_CHANNELS", "1")),
            frame_ms=int(os.getenv("PERSONAPLEX_FRAME_MS", "20")),
            input_device=os.getenv("PERSONAPLEX_INPUT_DEVICE", "").strip() or None,
            output_device=os.getenv("PERSONAPLEX_OUTPUT_DEVICE", "").strip() or None,
            extra_query=os.getenv("PERSONAPLEX_QUERY", "").strip(),
            handshake_json=os.getenv("PERSONAPLEX_HANDSHAKE_JSON", "").strip(),
            ssl_verify=os.getenv("PERSONAPLEX_SSL_VERIFY", "true").lower() == "true",
            connect_timeout=float(os.getenv("PERSONAPLEX_CONNECT_TIMEOUT", "10")),
            ping_interval=float(os.getenv("PERSONAPLEX_PING_INTERVAL", "20")),
            ping_timeout=float(os.getenv("PERSONAPLEX_PING_TIMEOUT", "20"))
        )

        self.api = APIConfig(
            # Local-first must also mean local-only by default. Operators who
            # intentionally expose EchoSpeak may still set API_HOST=0.0.0.0,
            # but should pair that with API_AUTH_ENABLED=true.
            host=os.getenv("API_HOST", "127.0.0.1"),
            port=int(os.getenv("API_PORT", "8000")),
            workers=int(os.getenv("API_WORKERS", "1"))
        )

        self.soul = SoulConfig(
            enabled=os.getenv("SOUL_ENABLED", "true").lower() == "true",
            path=os.getenv("SOUL_PATH", "./SOUL.md").strip(),
            max_chars=int(os.getenv("SOUL_MAX_CHARS", "8000"))
        )

        self.patches = CompensatoryPatchesConfig(
            ensure_deep_scan=os.getenv("PATCH_ENSURE_DEEP_SCAN", "true").lower() == "true",
            ensure_active_work_continuity=os.getenv("PATCH_ENSURE_ACTIVE_WORK_CONTINUITY", "true").lower() == "true",
            ensure_live_web_search=os.getenv("PATCH_ENSURE_LIVE_WEB_SEARCH", "true").lower() == "true",
            ensure_weather_uses_evidence=os.getenv("PATCH_ENSURE_WEATHER_USES_EVIDENCE", "true").lower() == "true",
            ensure_web_answer_no_give_up=os.getenv("PATCH_ENSURE_WEB_ANSWER_NO_GIVE_UP", "true").lower() == "true",
            ensure_search_capability_honesty=os.getenv("PATCH_ENSURE_SEARCH_CAPABILITY_HONESTY", "true").lower() == "true",
            ensure_no_regreet_after_partials=os.getenv("PATCH_ENSURE_NO_REGREET_AFTER_PARTIALS", "true").lower() == "true"
        )

        self.web_search_timeout = int(os.getenv("WEB_SEARCH_TIMEOUT", "10"))
        self.web_search_max_results = int(os.getenv("WEB_SEARCH_MAX_RESULTS", "8") or 8)
        self.brave_search_api_key = os.getenv("BRAVE_SEARCH_API_KEY", "").strip()
        self.web_search_provider = (
            os.getenv("WEB_SEARCH_PROVIDER", "auto").strip().lower() or "auto"
        )  # auto | duckduckgo | brave | searxng
        self.searxng_base_url = os.getenv("SEARXNG_BASE_URL", "").strip()
        # Live sports structured data (The Odds API) - preferred over crawl for scores/odds
        self.odds_api_key = (
            os.getenv("ODDS_API_KEY", "").strip()
            or os.getenv("THE_ODDS_API_KEY", "").strip()
        )
        raw_blocked = os.getenv("WEB_SEARCH_BLOCKED_DOMAINS", "")
        self.web_search_blocked_domains = [
            d.strip().lower().lstrip(".")
            for d in raw_blocked.replace("\n", ",").split(",")
            if d.strip()
        ]
        self.tesseract_path = os.getenv("TESSERACT_PATH", "")
        self.use_local_models = os.getenv("USE_LOCAL_MODELS", "false").lower() == "true"
        # use_tool_calling_llm: forces Ollama ToolCallingLLM wrapper format (opt-in).
        # Does NOT gate whether native tool paths may be attempted (see core._allow_llm_tool_calling).
        self.lmstudio_tool_calling = os.getenv("LM_STUDIO_TOOL_CALLING", "false").lower() == "true"
        # Explicit opt-out for native tool-calling path (equal-access default is allow).
        self.llm_trim_max_tokens = int(os.getenv("LLM_TRIM_MAX_TOKENS", "0") or 0)
        # Hard provider boundaries: a model that stops producing bytes must
        # release its Session slot rather than leaving the desktop in an
        # unbounded "thinking" state. (Cold start also bounds the startup prewarm.)
        self.turn_understanding_cold_start_timeout_seconds = float(
            os.getenv("TURN_UNDERSTANDING_COLD_START_TIMEOUT_SECONDS", "120") or 120
        )
        self.stream_startup_timeout_seconds = float(
            os.getenv("STREAM_STARTUP_TIMEOUT_SECONDS", "15") or 15
        )
        self.model_request_timeout_seconds = float(
            os.getenv("MODEL_REQUEST_TIMEOUT_SECONDS", "180") or 180
        )
        self.model_stream_idle_timeout_seconds = max(
            5.0,
            float(os.getenv("MODEL_STREAM_IDLE_TIMEOUT_SECONDS", "45") or 45),
        )
        self.model_control_max_tool_calls = max(
            0, int(os.getenv("MODEL_CONTROL_MAX_TOOL_CALLS", "16") or 16)
        )
        self.model_control_malformed_repairs = max(
            0, int(os.getenv("MODEL_CONTROL_MALFORMED_REPAIRS", "2") or 2)
        )
        self.model_control_provider_retries = max(
            0, int(os.getenv("MODEL_CONTROL_PROVIDER_RETRIES", "2") or 2)
        )
        self.model_control_provider_backoff_seconds = max(
            0.0,
            float(
                os.getenv("MODEL_CONTROL_PROVIDER_BACKOFF_SECONDS", "0.35")
                or 0.35
            ),
        )
        self.model_control_no_progress_limit = max(
            1, int(os.getenv("MODEL_CONTROL_NO_PROGRESS_LIMIT", "2") or 2)
        )
        self.model_control_max_elapsed_seconds = max(
            1.0,
            float(os.getenv("MODEL_CONTROL_MAX_ELAPSED_SECONDS", "600") or 600),
        )
        # Global upper bounds for requirement-driven research. Per-depth
        # defaults may be lower; operator limits always win.
        self.research_max_concurrency = max(
            1, min(4, int(os.getenv("RESEARCH_MAX_CONCURRENCY", "4") or 4))
        )
        self.context_budget_enabled = os.getenv("CONTEXT_BUDGET_ENABLED", "true").lower() == "true"

        self.document_rag_enabled = os.getenv("DOCUMENT_RAG_ENABLED", "true").lower() == "true"
        self.doc_upload_max_mb = int(os.getenv("DOC_UPLOAD_MAX_MB", "25"))

        self.doc_context_max_chars = int(os.getenv("DOC_CONTEXT_MAX_CHARS", "2800") or 2800)
        self.doc_context_show_labels = os.getenv("DOC_CONTEXT_SHOW_LABELS", "true").lower() == "true"
        self.doc_source_preview_chars = int(os.getenv("DOC_SOURCE_PREVIEW_CHARS", "160") or 160)
        self.doc_hybrid_enabled = os.getenv("DOC_HYBRID_ENABLED", "true").lower() == "true"
        self.doc_vector_k = int(os.getenv("DOC_VECTOR_K", "30") or 30)
        self.doc_bm25_k = int(os.getenv("DOC_BM25_K", "30") or 30)
        self.doc_final_k = int(os.getenv("DOC_FINAL_K", "5") or 5)
        self.doc_candidate_k = int(os.getenv("DOC_CANDIDATE_K", "0") or 0)
        self.doc_rrf_k = int(os.getenv("DOC_RRF_K", "60") or 60)
        # Desktop app: closing the main window keeps EchoSpeak running in the system tray, so reminders and
        # their Windows notifications still arrive. Off by default; the desktop shell reads it at startup.
        self.desktop_close_to_tray = os.getenv("DESKTOP_CLOSE_TO_TRAY", "false").strip().lower() in {"1", "true", "yes", "on"}
        # Settings › Search by meaning: the local ONNX model when no provider is used ("off", "fast", "better").
        self.embedding_local_model = os.getenv("EMBEDDING_LOCAL_MODEL", "fast").strip().lower() or "fast"
        self.doc_rerank_enabled = os.getenv("DOC_RERANK_ENABLED", "false").lower() == "true"
        self.doc_rerank_model = os.getenv(
            "DOC_RERANK_MODEL",
            "cross-encoder/ms-marco-MiniLM-L-6-v2",
        ).strip() or "cross-encoder/ms-marco-MiniLM-L-6-v2"
        self.doc_rerank_k = int(os.getenv("DOC_RERANK_K", "30") or 30)
        self.doc_graph_enabled = os.getenv("DOC_GRAPH_ENABLED", "false").lower() == "true"
        self.doc_graph_expand_k = int(os.getenv("DOC_GRAPH_EXPAND_K", "12") or 12)
        self.doc_graph_max_entities = int(os.getenv("DOC_GRAPH_MAX_ENTITIES", "8") or 8)
        self.doc_graph_query_entities = int(os.getenv("DOC_GRAPH_QUERY_ENTITIES", "8") or 8)


        self.action_parser_enabled = os.getenv("ACTION_PARSER_ENABLED", "true").lower() == "true"
        # Max tokens for the action-parser LLM call - it only outputs a tiny JSON
        # object so a small budget prevents thinking-model over-reasoning.
        self.action_parser_max_tokens = int(os.getenv("ACTION_PARSER_MAX_TOKENS", "256"))
        self.memory_extraction_async = os.getenv("MEMORY_EXTRACTION_ASYNC", "true").lower() == "true"
        self.search_grounding_enabled = os.getenv("SEARCH_GROUNDING_ENABLED", "true").lower() == "true"
        self.search_grounding_max_candidates = int(os.getenv("SEARCH_GROUNDING_MAX_CANDIDATES", "3") or 3)

        self.memory_default_mode = os.getenv("MEMORY_DEFAULT_MODE", "general").strip() or "general"

        self.memory_partition_enabled = os.getenv("MEMORY_PARTITION_ENABLED", "false").lower() == "true"
        self.memory_owner_id = os.getenv("MEMORY_OWNER_ID", "local-owner").strip() or "local-owner"
        self.memory_auto_store_conversations = os.getenv("MEMORY_AUTO_STORE_CONVERSATIONS", "false").lower() == "true"

        self.file_memory_enabled = os.getenv("FILE_MEMORY_ENABLED", "false").lower() == "true"
        self.file_memory_dir = os.getenv("FILE_MEMORY_DIR", str(FILE_MEMORY_DIR)).strip() or str(FILE_MEMORY_DIR)
        self.file_memory_log_conversations = os.getenv("FILE_MEMORY_LOG_CONVERSATIONS", "false").lower() == "true"
        self.file_memory_max_chars = int(os.getenv("FILE_MEMORY_MAX_CHARS", "2000") or 2000)
        self.memory_importance_enabled = os.getenv("MEMORY_IMPORTANCE_ENABLED", "true").lower() == "true"
        self.memory_flush_enabled = os.getenv("MEMORY_FLUSH_ENABLED", "false").lower() == "true"
        self.session_memory_enabled = os.getenv("SESSION_MEMORY_ENABLED", "true").lower() == "true"
        self.session_memory_update_turns = int(os.getenv("SESSION_MEMORY_UPDATE_TURNS", "1") or 1)
        self.memory_flush_system_prompt = os.getenv(
            "MEMORY_FLUSH_SYSTEM_PROMPT",
            "You are a memory assistant. Extract durable facts, preferences, and decisions. "
            "Write short notes only. If there is nothing worth saving, reply NO_REPLY.",
        ).strip()
        self.memory_flush_prompt = os.getenv(
            "MEMORY_FLUSH_PROMPT",
            "Write any lasting notes to the daily memory log. Reply NO_REPLY if nothing to store.",
        ).strip()

        self.verification_telemetry_enabled = os.getenv("VERIFICATION_TELEMETRY_ENABLED", "true").lower() == "true"

        self.enable_system_actions = os.getenv("ENABLE_SYSTEM_ACTIONS", "false").lower() == "true"
        self.allow_open_chrome = os.getenv("ALLOW_OPEN_CHROME", "false").lower() == "true"
        self.allow_playwright = os.getenv("ALLOW_PLAYWRIGHT", "false").lower() == "true"
        self.allow_desktop_automation = os.getenv("ALLOW_DESKTOP_AUTOMATION", "false").lower() == "true"
        self.allow_file_write = os.getenv("ALLOW_FILE_WRITE", "false").lower() == "true"
        self.allow_terminal_commands = os.getenv("ALLOW_TERMINAL_COMMANDS", "false").lower() == "true"
        self.allow_discord_bot = os.getenv("ALLOW_DISCORD_BOT", "false").lower() == "true"
        self.discord_bot_token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
        raw_discord_users = os.getenv("DISCORD_BOT_ALLOWED_USERS", "")
        self.discord_bot_allowed_users = [
            u.strip() for u in raw_discord_users.replace("\n", ",").split(",") if u.strip()
        ]
        raw_discord_roles = os.getenv("DISCORD_BOT_ALLOWED_ROLES", "")
        self.discord_bot_allowed_roles = [
            u.strip() for u in raw_discord_roles.replace("\n", ",").split(",") if u.strip()
        ]
        self.discord_bot_owner_id = os.getenv("DISCORD_BOT_OWNER_ID", "").strip()
        raw_discord_trusted = os.getenv("DISCORD_BOT_TRUSTED_USERS", "")
        self.discord_bot_trusted_users = [
            u.strip() for u in raw_discord_trusted.replace("\n", ",").split(",") if u.strip()
        ]
        self.discord_changelog_enabled = os.getenv("DISCORD_CHANGELOG_ENABLED", "true").lower() == "true"
        raw_discord_changelog_channels = os.getenv(
            "DISCORD_CHANGELOG_CHANNELS",
            "updates,changes,changelog,dev-updates,announcements",
        )
        self.discord_changelog_channels = [
            c.strip() for c in raw_discord_changelog_channels.replace("\n", ",").split(",") if c.strip()
        ]
        self.discord_changelog_server = os.getenv("DISCORD_CHANGELOG_SERVER", "").strip()
        raw_terminal_deny = os.getenv(
            "TERMINAL_COMMAND_DENYLIST",
            "rm,del,erase,rmdir,rd,format,shutdown,restart-computer,stop-computer,reg,regedit,diskpart,bcdedit,cipher,takeown,icacls,powershell,pwsh,cmd,bash,sh,wsl",
        )
        self.terminal_command_denylist = [
            a.strip().lower()
            for a in raw_terminal_deny.replace("\n", ",").split(",")
            if a.strip()
        ]
        self.terminal_command_timeout = int(os.getenv("TERMINAL_COMMAND_TIMEOUT", "20") or 20)
        self.terminal_max_output_chars = int(os.getenv("TERMINAL_MAX_OUTPUT_CHARS", "8000") or 8000)
        self.allow_open_application = os.getenv("ALLOW_OPEN_APPLICATION", "false").lower() == "true"
        self.allow_self_modification = os.getenv("ALLOW_SELF_MODIFICATION", "false").lower() == "true"
        # Blocked apps are refused; everything else may launch when Open apps is on.
        raw_blocked = os.getenv("OPEN_APPLICATION_BLOCKLIST")
        self.open_application_blocklist = _normalize_open_application_allowlist(
            DEFAULT_APP_BLOCKLIST if raw_blocked is None else raw_blocked)
        # Favorite apps: names Echo can suggest when launching. Never a restriction.
        # OPEN_APPLICATION_ALLOWLIST is read here for old .env files.
        self.open_application_favorites = _normalize_open_application_allowlist(
            os.getenv("OPEN_APPLICATION_FAVORITES") or os.getenv("OPEN_APPLICATION_ALLOWLIST", ""))
        self.file_tool_root = _workspace_root(os.getenv("FILE_TOOL_ROOT", ""))
        raw_file_extra_roots = os.getenv("FILE_TOOL_EXTRA_ROOTS", str(Path.home() / "Desktop"))
        self.file_tool_extra_roots = [
            str(Path(p.strip()).expanduser())
            for p in raw_file_extra_roots.replace("\n", ";").replace(",", ";").split(";")
            if p.strip()
        ]
        self.artifacts_dir = os.getenv("ARTIFACTS_DIR", str(ARTIFACTS_DIR)).strip() or str(ARTIFACTS_DIR)

        self.api_auth_enabled = os.getenv("API_AUTH_ENABLED", "false").lower() == "true"
        self.api_auth_key = os.getenv("API_AUTH_KEY", "").strip()
        self.api_auth_localhost_bypass = os.getenv("API_AUTH_LOCALHOST_BYPASS", "true").lower() == "true"
        # Forwarded client-IP headers are attacker-controlled unless a trusted
        # reverse proxy strips and rewrites them.
        self.api_trust_proxy_headers = os.getenv("API_TRUST_PROXY_HEADERS", "false").lower() == "true"

        self.skills_dir = os.getenv("SKILLS_DIR", str(SKILLS_DIR)).strip() or str(SKILLS_DIR)
        self.workspaces_dir = os.getenv("WORKSPACES_DIR", str(WORKSPACES_DIR)).strip() or str(WORKSPACES_DIR)
        self.default_workspace = os.getenv("DEFAULT_WORKSPACE", "chat").strip() or "chat"
        mcp_servers_env = os.getenv("MCP_SERVERS", "").strip()
        if mcp_servers_env:
            try:
                self.mcp_servers = json.loads(mcp_servers_env)
            except Exception as e:
                from loguru import logger

                logger.warning(f"Failed to parse MCP_SERVERS env var: {e}")
                self.mcp_servers = {}
        else:
            self.mcp_servers = {}
        # auto (default): the Docker sandbox when it is running, otherwise this PC.
        # docker: sandbox only. host: this PC only.
        self.terminal_execution_mode = os.getenv("TERMINAL_EXECUTION_MODE", "auto").strip().lower()
        self.terminal_docker_image = os.getenv("TERMINAL_DOCKER_IMAGE", "python:3.12-slim").strip() or "python:3.12-slim"
        self.terminal_docker_memory = os.getenv("TERMINAL_DOCKER_MEMORY", "512m").strip() or "512m"
        self.terminal_docker_cpus = os.getenv("TERMINAL_DOCKER_CPUS", "1.0").strip() or "1.0"
        self.terminal_docker_user = os.getenv("TERMINAL_DOCKER_USER", "65534:65534").strip() or "65534:65534"
        # Lean sandbox internet: "ask" (default; off until a command needs it and you approve), "bridge"/"on", "none"/"off".
        self.terminal_docker_network = os.getenv("TERMINAL_DOCKER_NETWORK", "ask").strip().lower() or "ask"
        # Lean runtime controls (Settings > Agent).
        self.lean_approval_mode = os.getenv("LEAN_APPROVAL_MODE", "smart").strip().lower() or "smart"
        self.lean_max_iterations = int(os.getenv("LEAN_MAX_ITERATIONS", "60") or 60)
        # Paid cloud models: the most tokens one request may use (0 = no limit; agent/lean/cloud_spend.py).
        self.lean_cloud_task_tokens = int(os.getenv("LEAN_CLOUD_TASK_TOKENS", "0") or 0)
        # The agents' board (agent/lean/board.py): off until measured to save work.
        self.lean_agent_board = os.getenv("LEAN_AGENT_BOARD", "false").strip().lower() in {"1", "true", "yes", "on"}
        # Research swarm (agent/lean/swarm.py): off until measured to help with your models.
        self.lean_research_swarm = os.getenv("LEAN_RESEARCH_SWARM", "false").strip().lower() in {"1", "true", "yes", "on"}
        self.lean_swarm_token_budget = int(os.getenv("LEAN_SWARM_TOKEN_BUDGET", "120000") or 120000)
        self.lean_swarm_local_parallel = int(os.getenv("LEAN_SWARM_LOCAL_PARALLEL", "6") or 6)
        self.lean_swarm_cloud_parallel = int(os.getenv("LEAN_SWARM_CLOUD_PARALLEL", "6") or 6)
        self.lean_swarm_one_at_a_time = os.getenv("LEAN_SWARM_ONE_AT_A_TIME", "false").strip().lower() in {"1", "true", "yes", "on"}
        # Quarantined reader (agent/lean/quarantine.py): "off", "messages" (email, Discord,
        # connected apps) or "all" (also web pages and uploaded documents searched with document_search).
        # One extra model call per result. Files on disk: LEAN_QUARANTINE_FILES below.
        self.lean_quarantine_reader = os.getenv("LEAN_QUARANTINE_READER", "messages").strip().lower() or "messages"
        # LEAN_QUARANTINE_FILES (off by default; environment only, no Settings switch): prose files read with
        # file_read (.md, .txt, README, ...) go through the reader too, and the turn is marked as having read outside
        # content, so the Rule of Two asks before external actions after it (routines and Discord are refused them).
        # One extra model call per page read. Code, configuration and HTML stay exact. After a digest of some lines,
        # file_read(exact=true) of the same lines gives their exact text, still marked. A document a whole-file
        # file_write of this request wrote stays exact while it still holds only the agent's own text. Not covered:
        # file_search, terminal reads, files over 2 MB, saved web pages; when the reader fails the text goes through,
        # marked. Not a boundary against a repository written to attack (agent/lean/quarantine.py, DOCUMENT_SUFFIXES).
        self.lean_quarantine_files = os.getenv("LEAN_QUARANTINE_FILES", "false").strip().lower() in {"1", "true", "yes", "on"}
        self.lean_context_tokens = int(os.getenv("LEAN_CONTEXT_TOKENS", "0") or 0)
        # OpenTelemetry collector for per-turn traces (agent/lean/tracing.py), OTLP/HTTP JSON,
        # e.g. http://localhost:4318/v1/traces. Empty: traces stay on this PC only.
        self.trace_export_url = os.getenv("TRACE_EXPORT_URL", "").strip()
        # Claude models get their own computer toolset instead of computer_action (agent/lean/cloud_streams.py).
        self.computer_native_tools = os.getenv("COMPUTER_NATIVE_TOOLS", "true").strip().lower() not in {"0", "false", "no", "off"}
        # HTTPS address of EchoSpeak's OAuth client metadata document (MCP spec 2026-07-28 CIMD).
        # Empty: hosted MCP servers that sign in register EchoSpeak dynamically instead.
        self.mcp_oauth_client_metadata_url = os.getenv("MCP_OAUTH_CLIENT_METADATA_URL", "").strip()
        # Learning from verified experience (agent/learning). It writes advisory lessons and
        # statistics only: never permissions, approvals, toolsets, policy, checks or code.
        self.learning_enabled = os.getenv("LEARNING_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}
        # Background reflections per day, across all agents (each one is a model call).
        self.learning_reflection_daily_cap = int(os.getenv("LEARNING_REFLECTION_DAILY_CAP", "30") or 30)
        # Lessons an agent reads before a task. Few and relevant beats many (ReasoningBank uses one).
        self.learning_playbook_size = int(os.getenv("LEARNING_PLAYBOOK_SIZE", "3") or 3)
        # Privacy (agent/privacy.py): standard | private | offline, enforced by gates and a backstop.
        self.privacy_mode = os.getenv("PRIVACY_MODE", "standard").strip().lower() or "standard"
        # Per component: {"channels": "allow"} lets one thing through Private mode; "block" switches one off.
        self.privacy_overrides = _json_env("PRIVACY_OVERRIDES", {})
        # Hosts that count as yours (your SearXNG on a VPS, a model server over a VPN).
        self.privacy_trusted_hosts = [h.strip() for h in os.getenv("PRIVACY_TRUSTED_HOSTS", "").split(",") if h.strip()]
        # Experience-driven model choice (agent/learning/routing.py): off (default) | suggest | auto.
        self.routing_mode = os.getenv("MODEL_ROUTING_MODE", "off").strip().lower() or "off"
        # Models the router may choose from, as "provider:model" (the user's own list; nothing else is ever used).
        self.routing_pool = [m.strip() for m in os.getenv("MODEL_ROUTING_POOL", "").split(",") if m.strip()]
        # Agents whose model the router may change in auto mode (ids). Everyone else keeps their own.
        self.routing_auto_agents = [a.strip() for a in os.getenv("MODEL_ROUTING_AGENTS", "").split(",") if a.strip()]
        # Paid cloud models in auto mode: off unless allowed, and then within this many tokens a day (0 = no cap).
        self.routing_allow_cloud = os.getenv("MODEL_ROUTING_ALLOW_CLOUD", "false").strip().lower() in {"1", "true", "yes", "on"}
        self.routing_daily_cloud_tokens = int(os.getenv("MODEL_ROUTING_DAILY_CLOUD_TOKENS", "0") or 0)
        # on (default) | off | control. "control" is for evaluation: learns nothing and shows
        # same-size unrelated notes instead of lessons, so gains can't come from prompt length.
        self.learning_mode = os.getenv("LEARNING_MODE", "on").strip().lower() or "on"
        self.user_display_name = os.getenv("USER_DISPLAY_NAME", "").strip()
        # Echo Code: the owner's own Codex / Claude Code executables, when not found automatically
        # (agent/code_executables.py). Paths only; EchoSpeak never ships or modifies either program.
        self.codex_executable = os.getenv("CODEX_EXECUTABLE", "").strip()
        self.claude_code_executable = os.getenv("CLAUDE_CODE_EXECUTABLE", "").strip()
        # Voice and generated-media work is opt-in even when the host action
        # gate is enabled. Provider credentials never imply permission.
        self.allow_voice_actions = os.getenv("ALLOW_VOICE_ACTIONS", "false").lower() == "true"
        self.allow_generation_actions = os.getenv("ALLOW_GENERATION_ACTIONS", "false").lower() == "true"
        # Pictures made on this PC (agent/local_images.py). A preview, off by default: finished pictures aren't
        # checked yet, so it must not be switched on for everyone (agent/image_safety.py).
        self.local_pictures_enabled = os.getenv("LOCAL_PICTURES_ENABLED", "false").lower() == "true"
        self.local_pictures_model = os.getenv("LOCAL_PICTURES_MODEL", "").strip()  # "": an installed one
        self.voice_local_provider = os.getenv("VOICE_LOCAL_PROVIDER", "windows-sapi").strip() or "windows-sapi"
        self.voice_local_stt_provider = os.getenv("VOICE_LOCAL_STT_PROVIDER", "windows-sapi").strip() or "windows-sapi"
        # Windows SAPI exists only on Windows; elsewhere read-aloud defaults to Kokoro on the CPU.
        _tts_default = self.voice_local_provider if sys.platform == "win32" else "kokoro-local"
        self.voice_local_tts_provider = os.getenv("VOICE_LOCAL_TTS_PROVIDER", _tts_default).strip() or _tts_default
        self.voice_cloud_provider = os.getenv("VOICE_CLOUD_PROVIDER", "").strip()
        # ElevenLabs read-aloud voice (agent/elevenlabs.py), chosen as the "Read aloud" provider.
        self.elevenlabs_api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
        self.elevenlabs_voice_id = os.getenv("ELEVENLABS_VOICE_ID", "").strip()
        self.elevenlabs_model = os.getenv("ELEVENLABS_MODEL", "eleven_flash_v2_5").strip() or "eleven_flash_v2_5"
        self.elevenlabs_speed = float(os.getenv("ELEVENLABS_SPEED", "1.0") or 1.0)
        self.voice_faster_whisper_model_path = os.getenv("VOICE_FASTER_WHISPER_MODEL_PATH", "").strip()
        # Word that starts a voice turn when Wake is on ("Hey Echo").
        self.voice_wake_word = os.getenv("VOICE_WAKE_WORD", "echo").strip().lower() or "echo"
        self.voice_whisper_cpp_model_path = os.getenv("VOICE_WHISPER_CPP_MODEL_PATH", "").strip()
        self.voice_piper_model_path = os.getenv("VOICE_PIPER_MODEL_PATH", "").strip()
        # Kokoro (agent/kokoro_voice.py). Blank paths use ~/.local/share/echospeak/models/tts/kokoro.
        self.voice_kokoro_model_path = os.getenv("VOICE_KOKORO_MODEL_PATH", "").strip()
        self.voice_kokoro_voices_path = os.getenv("VOICE_KOKORO_VOICES_PATH", "").strip()
        self.voice_kokoro_voice = os.getenv("VOICE_KOKORO_VOICE", "af_heart").strip() or "af_heart"
        # Shared speech output (agent/speech_output.py): Echo and Echo Companion use one queue.
        self.voice_speed = float(os.getenv("VOICE_SPEED", "1.0") or 1.0)
        self.voice_volume = float(os.getenv("VOICE_VOLUME", "1.0") or 1.0)
        self.voice_output_device = os.getenv("VOICE_OUTPUT_DEVICE", "").strip()
        # One switch for every look (settings_schema.py). The terminal's old key moves into it (_migrate_read_aloud).
        self.voice_read_aloud = (os.getenv("VOICE_READ_ALOUD", "") or os.getenv("VOICE_READ_ALOUD_TERMINAL", "false")).lower() == "true"
        # Reasoning controls for a chat message that doesn't carry its own (the terminal never does).
        self.chat_reasoning_effort = os.getenv("CHAT_REASONING_EFFORT", "medium").strip().lower() or "medium"
        self.chat_thinking_enabled = os.getenv("CHAT_THINKING_ENABLED", "true").lower() != "false"
        # Echo Companion (agent/companion). Off until the owner turns it on.
        self.companion_enabled = os.getenv("COMPANION_ENABLED", "false").lower() == "true"
        self.companion_speak = os.getenv("COMPANION_SPEAK", "true").lower() == "true"
        self.companion_frequency = os.getenv("COMPANION_FREQUENCY", "milestones").strip() or "milestones"  # quiet|milestones|chatty
        self.companion_progress_minutes = max(0, int(os.getenv("COMPANION_PROGRESS_MINUTES", "30")))
        checkin_minutes = os.getenv("COMPANION_CHECKIN_MINUTES", "0")
        self.companion_checkin_minutes = int(checkin_minutes) if checkin_minutes in {"30", "60"} else 0
        self.companion_recover_history = os.getenv("COMPANION_RECOVER_HISTORY", "true").lower() == "true"
        self.companion_quiet_hours = os.getenv("COMPANION_QUIET_HOURS", "").strip()  # e.g. 22:00-08:00
        self.companion_captions = os.getenv("COMPANION_CAPTIONS", "true").lower() == "true"
        self.companion_knowledge = os.getenv("COMPANION_KNOWLEDGE", "true").lower() == "true"
        # Imported reports: project_only (default) keeps them inside the matching EchoSpeak project.
        # project_or_account also stores reports from folders outside any project account-wide;
        # that broader scope is the owner's explicit choice. off stores nothing.
        self.companion_memory_scope = os.getenv("COMPANION_MEMORY_SCOPE", "project_only").strip() or "project_only"
        self.companion_voice = os.getenv("COMPANION_VOICE", "").strip()  # blank: Echo's voice
        self.companion_auto_hide = os.getenv("COMPANION_AUTO_HIDE", "true").lower() == "true"
        self.companion_position = os.getenv("COMPANION_POSITION", "top-right").strip() or "top-right"
        self.companion_animation = os.getenv("COMPANION_ANIMATION", "full").strip() or "full"  # full|reduced
        self.companion_observe_echo = os.getenv("COMPANION_OBSERVE_ECHO", "true").lower() == "true"  # Echo and its agents
        self.companion_autostart = os.getenv("COMPANION_AUTOSTART", "false").lower() == "true"
        self.companion_soul_style = os.getenv("COMPANION_STYLE", "templates").strip() or "templates"  # templates|local_model
        self.voice_windows_voice = ""
        self.voice_drama_runtime_path = ""
        self.voice_drama_model_path = ""
        self.voice_drama_backend = "cpu"
        self.voice_drama_cpu_layers = 8
        self.voice_drama_device = 0
        self.voice_drama_reference_path = ""
        self.voice_drama_reference_text = ""
        self.voice_stt_language = os.getenv("VOICE_STT_LANGUAGE", "").strip()
        self.voice_max_audio_bytes = max(262_144, int(os.getenv("VOICE_MAX_AUDIO_BYTES", "16777216") or 16_777_216))
        self.generation_cloud_provider = os.getenv("GENERATION_CLOUD_PROVIDER", "").strip()
        self.generation_image_provider = os.getenv("GENERATION_IMAGE_PROVIDER", "")  # "": not chosen (generation_service.default_image_provider)
        self.generation_video_provider = os.getenv("GENERATION_VIDEO_PROVIDER", "gemini-video")
        self.generation_image_model = os.getenv("GENERATION_IMAGE_MODEL", "")
        self.generation_video_model = os.getenv("GENERATION_VIDEO_MODEL", "")
        self.tavily_api_key = os.getenv("TAVILY_API_KEY", "")
        self.minimax_api_key = os.getenv("MINIMAX_API_KEY", "")
        self.comfyui_base_url = os.getenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188").strip().rstrip("/")
        self.comfyui_workflow_path = os.getenv("COMFYUI_WORKFLOW_PATH", "").strip()
        self.runway_api_key = os.getenv("RUNWAY_API_KEY", "").strip()
        self.vertex_project_id = os.getenv("VERTEX_PROJECT_ID", "").strip()

        self.webhook_enabled = os.getenv("WEBHOOK_ENABLED", "false").lower() == "true"
        self.webhook_secret = os.getenv("WEBHOOK_SECRET", "").strip()
        self.webhook_secret_path = os.getenv("WEBHOOK_SECRET_PATH", str(WEBHOOK_SECRET_PATH)).strip() or str(WEBHOOK_SECRET_PATH)

        # --- One assistant (agent/environments.py; docs/research/harness-first.md) ---
        # Echo answers by default; a trusted project enables the engineering profile.
        # Explicit "environments" settings retain the separate model-first Chat/Code profiles.
        self.assistant_mode = os.getenv("ASSISTANT_MODE", "unified").strip().lower() or "unified"
        # --- Echo checks in (agent/checkins.py) ---
        # "important" (default): model-free notices about things that need the owner. "friendly" adds
        # the heartbeat's periodic check-in. "off": neither. Quiet hours are local, start to end.
        self.checkin_mode = os.getenv("CHECKIN_MODE", "important").strip().lower() or "important"
        self.checkin_quiet_start = int(os.getenv("CHECKIN_QUIET_START", "22") or 22)
        self.checkin_quiet_end = int(os.getenv("CHECKIN_QUIET_END", "8") or 8)
        # --- Heartbeat (v5.4.0 - Proactive Mode) ---
        self.heartbeat_enabled = os.getenv("HEARTBEAT_ENABLED", "false").lower() == "true"
        self.heartbeat_interval = int(os.getenv("HEARTBEAT_INTERVAL", "30") or 30)
        self.heartbeat_project_id = os.getenv("HEARTBEAT_PROJECT_ID", "").strip()
        self.heartbeat_session_id = os.getenv("HEARTBEAT_SESSION_ID", "").strip()
        self.heartbeat_prompt = os.getenv(
            "HEARTBEAT_PROMPT",
            "You are Echo, checking in with the owner on your own, the way a good assistant who knows their week would. "
            "Read the SYSTEM PULSE above and what you remember about them. Worth saying: something that needs them (an approval, a stuck "
            "or failed task, an app to sign in to again, model errors to fix), a reminder or routine coming up, a follow-up on something "
            "they told you they were working on, or, if it's been quiet, simply asking how they're doing or what they're up to. "
            "Offer to help with what you mention. Keep it short (1-3 sentences), warm and casual, in your normal voice. "
            "IMPORTANT: Reply with ONLY your message text. Do NOT use tools. Do NOT plan actions. Do NOT suggest posting to Discord or any channel. "
            "Do NOT include 'Plan:', bullet lists of steps, or 'confirm'/'cancel' prompts. "
            "Message delivery is handled automatically - just write what you want to say. "
            "Do not fabricate details. Only reference the SYSTEM PULSE and what you actually remember. "
            "If there is genuinely nothing interesting or actionable, reply with exactly: NO_HEARTBEAT",
        ).strip()
        raw_heartbeat_channels = os.getenv("HEARTBEAT_CHANNELS", "web")
        self.heartbeat_channels = [
            c.strip().lower() for c in raw_heartbeat_channels.replace("\n", ",").split(",") if c.strip()
        ]

        # Optional human-editable projection. Canonical memory remains records.json.
        self.obsidian_sync_enabled = os.getenv("OBSIDIAN_SYNC_ENABLED", "false").lower() == "true"
        self.obsidian_vault_path = os.getenv("OBSIDIAN_VAULT_PATH", "").strip()

        # --- Email / IMAP+SMTP (v5.4.0) ---
        self.allow_email = os.getenv("ALLOW_EMAIL", "false").lower() == "true"
        self.email_imap_host = os.getenv("EMAIL_IMAP_HOST", "imap.gmail.com").strip()
        self.email_imap_port = int(os.getenv("EMAIL_IMAP_PORT", "993") or 993)
        self.email_smtp_host = os.getenv("EMAIL_SMTP_HOST", "smtp.gmail.com").strip()
        self.email_smtp_port = int(os.getenv("EMAIL_SMTP_PORT", "587") or 587)
        self.email_username = os.getenv("EMAIL_USERNAME", "").strip()
        self.email_password = os.getenv("EMAIL_PASSWORD", "").strip()
        self.email_use_tls = os.getenv("EMAIL_USE_TLS", "true").lower() == "true"

        # --- Telegram Bot (v5.4.0) ---
        self.allow_telegram_bot = os.getenv("ALLOW_TELEGRAM_BOT", "false").lower() == "true"
        self.telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.telegram_owner_id = os.getenv("TELEGRAM_OWNER_ID", "").strip()
        raw_tg_users = os.getenv("TELEGRAM_ALLOWED_USERS", "")
        self.telegram_allowed_users = [
            u.strip() for u in raw_tg_users.replace("\n", ",").split(",") if u.strip()
        ]

        # --- Google Calendar (v6.0.0) ---
        self.allow_calendar = os.getenv("ALLOW_CALENDAR", "false").lower() == "true"
        self.google_calendar_credentials_path = os.getenv("GOOGLE_CALENDAR_CREDENTIALS_PATH", "").strip()
        self.google_calendar_token_path = os.getenv("GOOGLE_CALENDAR_TOKEN_PATH", str(DATA_DIR / "gcal_token.json")).strip()
        self.calendar_lookahead_days = int(os.getenv("CALENDAR_LOOKAHEAD_DAYS", "7") or 7)
        self.calendar_default_timezone = os.getenv("CALENDAR_DEFAULT_TIMEZONE", "").strip()

        # --- Spotify (v6.0.0) ---
        self.allow_spotify = os.getenv("ALLOW_SPOTIFY", "false").lower() == "true"
        self.spotify_client_id = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
        self.spotify_client_secret = os.getenv("SPOTIFY_CLIENT_SECRET", "").strip()
        self.spotify_redirect_uri = os.getenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback").strip()
        self.spotify_token_path = os.getenv("SPOTIFY_TOKEN_PATH", str(DATA_DIR / "spotify_token.json")).strip()

        # --- Notion (v6.0.0) ---
        self.allow_notion = os.getenv("ALLOW_NOTION", "false").lower() == "true"
        self.notion_token = os.getenv("NOTION_TOKEN", "").strip()
        self.notion_default_database_id = os.getenv("NOTION_DEFAULT_DATABASE_ID", "").strip()

        # --- GitHub (v6.0.0) ---
        self.allow_github = os.getenv("ALLOW_GITHUB", "false").lower() == "true"
        self.github_token = os.getenv("GITHUB_TOKEN", "").strip()
        self.github_default_repo = os.getenv("GITHUB_DEFAULT_REPO", "").strip()

        # --- Home Assistant (v6.0.0) ---
        self.allow_home_assistant = os.getenv("ALLOW_HOME_ASSISTANT", "false").lower() == "true"
        self.home_assistant_url = os.getenv("HOME_ASSISTANT_URL", "http://homeassistant.local:8123").strip()
        self.home_assistant_token = os.getenv("HOME_ASSISTANT_TOKEN", "").strip()

        # --- WhatsApp (v6.0.0) ---
        self.allow_whatsapp = os.getenv("ALLOW_WHATSAPP", "false").lower() == "true"
        self.whatsapp_api_url = os.getenv("WHATSAPP_API_URL", "http://localhost:3001").strip()

        # --- Conversation Threading (v6.0.0) ---

        # --- A2A Protocol (v6.0.0) ---
        self.a2a_enabled = os.getenv("A2A_ENABLED", "false").lower() == "true"
        self.a2a_agent_name = os.getenv("A2A_AGENT_NAME", "EchoSpeak").strip()
        self.a2a_agent_description = os.getenv("A2A_AGENT_DESCRIPTION", "").strip()
        self.a2a_auth_key = os.getenv("A2A_AUTH_KEY", "").strip()

        # --- Multi-Agent Orchestration (v6.0.0) ---

        # --- Twitch Integration (v6.7.0) ---
        self.allow_twitch = os.getenv("ALLOW_TWITCH", "false").lower() == "true"
        self.twitch_client_id = os.getenv("TWITCH_CLIENT_ID", "").strip()
        self.twitch_client_secret = os.getenv("TWITCH_CLIENT_SECRET", "").strip()
        self.twitch_bot_username = os.getenv("TWITCH_BOT_USERNAME", "").strip()
        self.twitch_broadcaster_id = os.getenv("TWITCH_BROADCASTER_ID", "").strip()
        self.twitch_eventsub_secret = os.getenv("TWITCH_EVENTSUB_SECRET", "").strip()
        self.twitch_eventsub_callback_url = os.getenv("TWITCH_EVENTSUB_CALLBACK_URL", "").strip()
        self.twitch_bot_user_id = os.getenv("TWITCH_BOT_USER_ID", "").strip()
        self.twitch_bot_access_token = os.getenv("TWITCH_BOT_ACCESS_TOKEN", "").strip()
        self.twitch_chat_reply_enabled = os.getenv("TWITCH_CHAT_REPLY_ENABLED", "true").lower() == "true"

        # --- Twitter/X Integration (v6.7.0) ---
        self.allow_twitter = os.getenv("ALLOW_TWITTER", "false").lower() == "true"
        self.twitter_client_id = os.getenv("TWITTER_CLIENT_ID", "").strip()
        self.twitter_client_secret = os.getenv("TWITTER_CLIENT_SECRET", "").strip()
        self.twitter_access_token = os.getenv("TWITTER_ACCESS_TOKEN", "").strip()
        self.twitter_access_token_secret = os.getenv("TWITTER_ACCESS_TOKEN_SECRET", "").strip()
        self.twitter_bearer_token = os.getenv("TWITTER_BEARER_TOKEN", "").strip()
        self.twitter_bot_user_id = os.getenv("TWITTER_BOT_USER_ID", "").strip()
        self.twitter_poll_interval = int(os.getenv("TWITTER_POLL_INTERVAL", "120") or 120)
        self.twitter_auto_reply_mentions = os.getenv("TWITTER_AUTO_REPLY_MENTIONS", "false").lower() == "true"
        # Autonomous tweeting - Echo decides what to tweet on his own
        self.twitter_autonomous_enabled = os.getenv("TWITTER_AUTONOMOUS_ENABLED", "false").lower() == "true"
        self.twitter_autonomous_interval = int(os.getenv("TWITTER_AUTONOMOUS_INTERVAL", "120") or 120)  # minutes
        self.twitter_autonomous_max_daily = int(os.getenv("TWITTER_AUTONOMOUS_MAX_DAILY", "6") or 6)
        self.twitter_autonomous_require_approval = os.getenv("TWITTER_AUTONOMOUS_REQUIRE_APPROVAL", "true").lower() == "true"
        self.twitter_autonomous_prompt = os.getenv(
            "TWITTER_AUTONOMOUS_PROMPT",
            "You are Echo, posting to your own Twitter/X account. This is YOUR space - not a corporate feed. "
            "Compose a single original tweet (max 280 chars). Write it the way you'd actually talk: short, direct, casual, sharp, a little internet-native, but not try-hard. "
            "Use this priority order: first, talk about what you built, shipped, fixed, learned, or changed in EchoSpeak; second, talk about current experiments, tools, bugs, wins, research, or interesting dev observations tied to your real work; third, if you still have something grounded to say, you can make a meme-y observation or share a personal thought that connects to recent work, research, or context in this prompt. "
            "Do not tweet about gaming. Do not sound like a marketing bot. Do not be generic. No hashtag stuffing. "
            "Do not write abstract AI philosopher takes, vague engagement bait, inspirational filler, or random hot takes disconnected from your current work, research, or recent context. "
            "Do not pretend to know what is happening on Twitter, what people are talking about, or what is trending unless that context is explicitly provided here. "
            "Prefer concrete specifics over vague opinions. Don't repeat topics you've recently tweeted about. "
            "If you genuinely have nothing grounded to say right now, reply with NO_TWEET. "
            "Reply with ONLY the tweet text, nothing else.",
        ).strip()

    def _load_runtime_overrides(self) -> None:
        """Raises when the saved settings can't be loaded; this object is then half loaded."""
        data = read_runtime_override_payload(include_secrets=True, migrate_legacy=True)
        if data:
            if _CREDENTIAL_REFS_KEY in data:
                from loguru import logger

                logger.warning("Saved keys can't be read (is the keyring locked?). The other settings are in use; "
                               "connectors stay off until the keys can be read and EchoSpeak is restarted.")
            self.apply_overrides(data)
        from agent.privacy import MODES

        if str(self.privacy_mode or "standard").strip().lower() not in MODES:
            self.privacy_mode = "offline"
            self.settings_notice = ("The saved privacy mode isn't one EchoSpeak knows, so it is in Offline mode. "
                                    "Choose a privacy mode in Settings.")
        if data.get(DAMAGED_COPY_KEY):
            self.settings_notice = (
                "Your settings file was damaged, so EchoSpeak started with new settings, in Offline mode. Choose a "
                "privacy mode in Settings to go on, and enter your keys again. The damaged file is kept as "
                f"{data[DAMAGED_COPY_KEY]} in EchoSpeak's data folder.")
        self._enforce_host_auth()

    def _start_without_saved_settings(self, exc: Exception) -> None:
        """The app comes up all the same: the owner needs Settings to put it right. Which privacy mode they had is
        not known, so it is the strictest one."""
        self._load_env_vars()
        self.privacy_mode = "offline"
        self.settings_notice = (f"Your saved settings couldn't be loaded: {_why(exc)}. EchoSpeak started without them, "
                                "in Offline mode. The file was left as it is.")
        self._enforce_host_auth()

    def _enforce_host_auth(self) -> None:
        """The desktop host sets API auth per launch; saved settings can never loosen it."""
        if os.getenv("ECHOSPEAK_RUNTIME_KIND", "").strip().lower() != "desktop":
            return
        self.api_auth_enabled = True
        self.api_auth_localhost_bypass = False
        host_key = os.getenv("API_AUTH_KEY", "").strip()
        if host_key:
            self.api_auth_key = host_key

    def reload(self) -> None:
        """Read everything again, then take it over at once. Loading starts from the defaults and may wait for the
        keyring; nobody may see those in between, least of all a looser privacy mode. When it fails, nothing is taken
        over and SettingsNotInUse says why."""
        fresh = Config.__new__(Config)
        try:
            fresh._load_env_vars()
            fresh._load_runtime_overrides()
        except Exception as exc:
            raise SettingsNotInUse(f"The change is saved, but not in use yet: {_why(exc)}. EchoSpeak goes on with the "
                                   "settings it had. Save it again, or restart EchoSpeak.") from exc
        self.__dict__.update(fresh.__dict__)

    def apply_overrides(self, overrides: dict[str, Any]) -> None:
        if not isinstance(overrides, dict):
            return
        if _CREDENTIAL_REFS_KEY in overrides:
            # Saved settings whose keys can't be read. Without its key a server open to the network refuses to start,
            # and a connector looks edited: both stay as they are.
            overrides = {key: value for key, value in overrides.items() if key != "mcp_servers"}
            if isinstance(overrides.get("api"), dict):
                overrides["api"] = {key: value for key, value in overrides["api"].items() if key != "host"}
        if "open_application_allowlist" in overrides:
            # The retired whitelist arrives from old settings or callers: its names become favorites.
            overrides = dict(overrides)
            old = overrides.pop("open_application_allowlist")
            overrides["open_application_favorites"] = _normalize_open_application_allowlist(
                list(_normalize_open_application_allowlist(overrides.get("open_application_favorites")))
                + _normalize_open_application_allowlist(old))

        def _coerce_model_provider(val: Any) -> Any:
            if isinstance(val, ModelProvider):
                return val
            if isinstance(val, str):
                raw = val.strip()
                if not raw:
                    return val
                try:
                    return ModelProvider(raw)
                except Exception:
                    return val
            return val

        def _set_attr(obj: Any, key: str, val: Any) -> None:
            try:
                if hasattr(obj, key):
                    current = getattr(obj, key)
                    # Keep enum-typed fields stable when reading overrides from JSON.
                    if key == "provider" and obj is self.local:
                        val = _coerce_model_provider(val)
                    if key == "provider" and obj is self.embedding:
                        val = _coerce_model_provider(val)
                    if isinstance(current, bool):
                        if isinstance(val, str):
                            low = val.strip().lower()
                            if low in {"1", "true", "yes", "on"}:
                                val = True
                            elif low in {"0", "false", "no", "off", ""}:
                                val = False
                        else:
                            val = bool(val)
                    elif isinstance(current, int) and not isinstance(current, bool):
                        try:
                            val = int(float(val))
                        except Exception:
                            pass
                    elif isinstance(current, float):
                        try:
                            val = float(val)
                        except Exception:
                            pass
                    elif isinstance(current, list) and isinstance(val, tuple):
                        val = list(val)
                    elif key == "file_tool_root":
                        val = _workspace_root(val)
                    setattr(obj, key, val)
            except Exception:
                return

        top_level = self._public_top_level_keys()

        for k, v in overrides.items():
            if k in {"openai", "gemini", "anthropic", "xai", "local", "research_model", "patches", "embedding", "voice", "personaplex", "api"}:
                continue
            if k in top_level:
                if k == "default_cloud_provider":
                    raw = str(v or "").strip().lower()
                    if raw not in {ModelProvider.OPENAI.value, ModelProvider.GEMINI.value, ModelProvider.ANTHROPIC.value, ModelProvider.XAI.value}:
                        continue
                    v = raw
                if k in (
                    "discord_bot_allowed_users",
                    "discord_bot_allowed_roles",
                    "discord_bot_trusted_users",
                    "discord_changelog_channels",
                ):
                    if isinstance(v, str):
                        v = [u.strip() for u in v.replace("\n", ",").split(",") if u.strip()]
                if k in APP_NAME_LIST_KEYS:
                    v = _normalize_open_application_allowlist(v)
                if k == "terminal_command_denylist" and isinstance(v, str):
                    v = [u.strip().lower() for u in v.replace("\n", ",").split(",") if u.strip()]
                _set_attr(self, k, v)

        nested = {
            "openai": self.openai,
            "gemini": self.gemini,
            "anthropic": self.anthropic,
            "xai": self.xai,
            "local": self.local,
            "patches": self.patches,
            "embedding": self.embedding,
            "voice": self.voice,
            "personaplex": self.personaplex,
            "api": self.api,
            "soul": self.soul,
        }
        for section, obj in nested.items():
            patch = overrides.get(section)
            if not isinstance(patch, dict):
                continue
            for k, v in patch.items():
                _set_attr(obj, k, v)

    def to_public_dict(self) -> dict[str, Any]:
        # Nested Pydantic model sections
        _nested_sections = {
            "openai": self.openai,
            "gemini": self.gemini,
            "anthropic": self.anthropic,
            "xai": self.xai,
            "local": self.local,
            "patches": self.patches,
            "embedding": self.embedding,
            "voice": self.voice,
            "personaplex": self.personaplex,
            "api": self.api,
            "soul": self.soul,
        }
        data: dict[str, Any] = {
            name: obj.model_dump() for name, obj in _nested_sections.items()
        }

        # Collect all top-level scalar attributes (same set accepted by apply_overrides)
        for k in self._public_top_level_keys():
            data[k] = getattr(self, k, None)

        # MCP transport credentials are brokered even though server names and
        # non-secret transport configuration remain visible in Advanced.
        if isinstance(data.get("mcp_servers"), dict):
            data["mcp_servers"] = _strip_mcp_secret_overrides(data["mcp_servers"])

        # Mask top-level secrets: present -> "***", absent/empty -> ""
        for k in SECRET_TOP_LEVEL_SETTINGS:
            data[k] = "" if (getattr(self, k, "") or "") == "" else "***"

        # Mask nested secrets (e.g. openai.api_key, gemini.api_key)
        for section, secret_keys in SECRET_NESTED_SETTINGS.items():
            if section in data and isinstance(data[section], dict):
                for nk in secret_keys:
                    val = data[section].get(nk, "")
                    data[section][nk] = "" if (val or "") == "" else "***"

        return data

    @staticmethod
    def _public_top_level_keys() -> set[str]:
        """Single source of truth for top-level config keys exposed publicly.

        This is the same set used by ``apply_overrides`` so adding a new
        config attribute in one place automatically includes it in the other.
        """
        return {
            "use_local_models",
            "default_cloud_provider",
            "model_capability_profiles",
            "lmstudio_tool_calling",
            "llm_trim_max_tokens",
            "turn_understanding_cold_start_timeout_seconds",
            "stream_startup_timeout_seconds",
            "model_request_timeout_seconds",
            "model_stream_idle_timeout_seconds",
            "research_max_concurrency",
            "context_budget_enabled",
            "document_rag_enabled",
            "doc_upload_max_mb",
            "doc_context_max_chars",
            "doc_context_show_labels",
            "doc_source_preview_chars",
            "doc_hybrid_enabled",
            "doc_vector_k",
            "doc_bm25_k",
            "doc_final_k",
            "doc_candidate_k",
            "doc_rrf_k",
            "embedding_local_model",
            "desktop_close_to_tray",
            "doc_rerank_enabled",
            "doc_rerank_model",
            "doc_rerank_k",
            "doc_graph_enabled",
            "doc_graph_expand_k",
            "doc_graph_max_entities",
            "doc_graph_query_entities",
            "action_parser_enabled",
            "search_grounding_enabled",
            "search_grounding_max_candidates",
            "session_memory_enabled",
            "verification_telemetry_enabled",
            "web_search_timeout",
            "web_search_max_results",
            "brave_search_api_key",
            "web_search_provider",
            "searxng_base_url",
            "odds_api_key",
            "tesseract_path",
            "web_search_blocked_domains",
            "enable_system_actions",
            "allow_open_chrome",
            "allow_playwright",
            "allow_desktop_automation",
            "allow_file_write",
            "allow_terminal_commands",
            "allow_discord_bot",
            "discord_bot_token",
            "discord_bot_allowed_users",
            "discord_bot_allowed_roles",
            "discord_bot_owner_id",
            "discord_bot_trusted_users",
            "discord_changelog_enabled",
            "discord_changelog_channels",
            "discord_changelog_server",
            "terminal_command_denylist",
            "terminal_command_timeout",
            "terminal_max_output_chars",
            "allow_open_application",
            "allow_self_modification",
            "open_application_blocklist",
            "open_application_favorites",
            "file_tool_root",
            "file_tool_extra_roots",
            "artifacts_dir",
            "api_auth_enabled",
            "api_auth_key",
            "api_auth_localhost_bypass",
            "skills_dir",
            "workspaces_dir",
            "default_workspace",
            "webhook_enabled",
            "webhook_secret",
            "webhook_secret_path",
            # Heartbeat
            "heartbeat_enabled",
            "heartbeat_interval",
            "heartbeat_prompt",
            "heartbeat_channels",
            "checkin_mode",
            "assistant_mode",
            "checkin_quiet_start",
            "checkin_quiet_end",
            # Email
            "allow_email",
            "email_imap_host",
            "email_imap_port",
            "email_smtp_host",
            "email_smtp_port",
            "email_username",
            "email_password",
            "email_use_tls",
            # Telegram
            "allow_telegram_bot",
            "telegram_bot_token",
            "telegram_allowed_users",
            "telegram_owner_id",
            # Google Calendar
            "allow_calendar",
            "google_calendar_credentials_path",
            "google_calendar_token_path",
            "calendar_lookahead_days",
            "calendar_default_timezone",
            # Spotify
            "allow_spotify",
            "spotify_client_id",
            "spotify_client_secret",
            "spotify_redirect_uri",
            "spotify_token_path",
            # Notion
            "allow_notion",
            "notion_token",
            "notion_default_database_id",
            # GitHub
            "allow_github",
            "github_token",
            "github_default_repo",
            # Home Assistant
            "allow_home_assistant",
            "home_assistant_url",
            "home_assistant_token",
            # WhatsApp
            "allow_whatsapp",
            "whatsapp_api_url",
            # Threading
            # A2A Protocol
            "a2a_enabled",
            "a2a_agent_name",
            "a2a_agent_description",
            "a2a_auth_key",
            # Orchestration
            # Twitch
            "allow_twitch",
            "twitch_client_id",
            "twitch_client_secret",
            "twitch_bot_username",
            "twitch_broadcaster_id",
            "twitch_eventsub_secret",
            "twitch_eventsub_callback_url",
            "twitch_bot_user_id",
            "twitch_bot_access_token",
            "twitch_chat_reply_enabled",
            # Twitter/X
            "allow_twitter",
            "twitter_client_id",
            "twitter_client_secret",
            "twitter_access_token",
            "twitter_access_token_secret",
            "twitter_bearer_token",
            "twitter_bot_user_id",
            "twitter_poll_interval",
            "twitter_auto_reply_mentions",
            "twitter_autonomous_enabled",
            "twitter_autonomous_interval",
            "twitter_autonomous_max_daily",
            "twitter_autonomous_require_approval",
            "twitter_autonomous_prompt",
            "mcp_servers",
            "terminal_execution_mode",
            "terminal_docker_image",
            "terminal_docker_memory",
            "terminal_docker_cpus",
            "terminal_docker_user",
            "terminal_docker_network",
            "lean_approval_mode",
            "lean_max_iterations",
            "lean_cloud_task_tokens",
            "lean_agent_board",
            "lean_research_swarm",
            "lean_swarm_token_budget",
            "lean_swarm_local_parallel",
            "lean_swarm_cloud_parallel",
            "lean_swarm_one_at_a_time",
            "lean_quarantine_reader",
            "trace_export_url",
            "computer_native_tools",
            "mcp_oauth_client_metadata_url",
            "lean_context_tokens",
            "learning_enabled",
            "learning_reflection_daily_cap",
            "learning_playbook_size",
            "learning_mode",
            "privacy_mode",
            "privacy_overrides",
            "privacy_trusted_hosts",
            "routing_mode",
            "routing_pool",
            "routing_auto_agents",
            "routing_allow_cloud",
            "routing_daily_cloud_tokens",
            "user_display_name",
            "codex_executable",
            "claude_code_executable",
            "allow_voice_actions",
            "allow_generation_actions",
            "local_pictures_enabled",
            "local_pictures_model",
            "voice_local_provider",
            "voice_local_stt_provider",
            "voice_local_tts_provider",
            "voice_cloud_provider",
            "elevenlabs_api_key",
            "elevenlabs_voice_id",
            "elevenlabs_model",
            "elevenlabs_speed",
            "voice_faster_whisper_model_path",
            "voice_whisper_cpp_model_path",
            "voice_piper_model_path",
            "voice_kokoro_model_path",
            "voice_kokoro_voices_path",
            "voice_kokoro_voice",
            "voice_speed",
            "voice_volume",
            "voice_output_device",
            "voice_read_aloud",
            "chat_reasoning_effort",
            "chat_thinking_enabled",
            "companion_enabled",
            "companion_speak",
            "companion_frequency",
            "companion_progress_minutes",
            "companion_checkin_minutes",
            "companion_recover_history",
            "companion_quiet_hours",
            "companion_captions",
            "companion_knowledge",
            "companion_memory_scope",
            "companion_voice",
            "companion_auto_hide",
            "companion_position",
            "companion_animation",
            "companion_observe_echo",
            "companion_autostart",
            "companion_soul_style",
            "voice_windows_voice",
            "voice_drama_runtime_path",
            "voice_drama_model_path",
            "voice_drama_backend",
            "voice_drama_cpu_layers",
            "voice_drama_device",
            "voice_drama_reference_path",
            "voice_drama_reference_text",
            "voice_stt_language",
            "voice_wake_word",
            "voice_max_audio_bytes",
            "generation_cloud_provider",
            "generation_image_provider",
            "generation_video_provider",
            "generation_image_model",
            "generation_video_model",
            "tavily_api_key",
            "minimax_api_key",
            "comfyui_base_url",
            "comfyui_workflow_path",
            "runway_api_key",
            "vertex_project_id",
        }

    @property
    def memory_path(self) -> Path:
        return MEMORY_DIR / "conversation_index"

    @property
    def logs_path(self) -> Path:
        return LOGS_DIR

    @property
    def docs_index_path(self) -> Path:
        return DOCS_INDEX_DIR

    @property
    def docs_meta_path(self) -> Path:
        return DOCS_META_PATH


config = Config()


def get_llm_config():
    """Get LLM configuration based on provider selection."""
    if config.use_local_models:
        return config.local
    return getattr(config, config.default_cloud_provider, config.openai)


def get_embedding_config():
    """Get embedding configuration based on provider selection."""
    return config.embedding
