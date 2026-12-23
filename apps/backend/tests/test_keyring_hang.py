"""A desktop keyring that never answers holds up neither the server nor a save more than once."""

import asyncio
import errno
import subprocess
import time

import httpx
import pytest

import config as config_module
from agent import credential_posix, model_runtime
from api.routes import settings as settings_routes
from api.server import app
from config import SETTINGS_PATH, config, read_runtime_override_payload, write_runtime_override_payload

SAVED = {"github_token": "ghp_fake", "privacy_mode": "offline", "heartbeat_enabled": False, "heartbeat_interval": 30}


@pytest.fixture
def saved():
    before = read_runtime_override_payload()
    write_runtime_override_payload(SAVED)
    config.reload()
    yield
    write_runtime_override_payload(before)
    config.reload()


@pytest.fixture
def hanging(saved, monkeypatch):
    """Keys sealed under the keyring, and a keyring that answers nothing until the (shortened) time limit."""
    asked = []

    def hang(command, *, timeout, **_kwargs):
        asked.append(command[1])
        time.sleep(timeout)
        raise subprocess.TimeoutExpired(command, timeout)

    with monkeypatch.context() as patch:
        patch.setenv("ECHOSPEAK_CREDENTIAL_KEYFILE", "0")
        patch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent")
        patch.setattr(credential_posix, "KEYFILE_BACKEND", "another backend")
        patch.setattr(credential_posix, "_TIMEOUT", 1)
        patch.setattr(credential_posix.shutil, "which", lambda _name: "secret-tool")
        patch.setattr(credential_posix.subprocess, "run", hang)
        patch.setattr(model_runtime, "detect_local_providers", lambda *a, **k: [])
        credential_posix.forget_cached_keys()
        yield asked
    credential_posix.forget_cached_keys()


async def _request(method, path, **kwargs):
    """The response, and the longest time the server's event loop stood still for it."""
    longest, last = 0.0, time.monotonic()

    async def watch():
        nonlocal longest, last
        while True:
            await asyncio.sleep(0.02)
            now = time.monotonic()
            longest, last = max(longest, now - last), now

    watcher = asyncio.create_task(watch())
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000", timeout=60) as client:
        response = await client.request(method, path, **kwargs)
    await asyncio.sleep(0.05)
    watcher.cancel()
    return response, longest


@pytest.mark.parametrize("method, path, body, status", [
    ("PUT", "/settings", {"voice_read_aloud": True}, 200),
    ("PUT", "/settings", {"notion_token": "fake"}, 503),
    ("GET", "/settings", None, 200),
    ("GET", "/provider", None, 200),
    ("GET", "/provider/models?provider=openai", None, 200),
    ("POST", "/heartbeat", {"heartbeat_interval": 45}, 200),
    ("POST", "/workspace", {"root": "/tmp"}, 200),
    ("POST", "/companion/presentation/off", None, 200),
])
def test_the_server_goes_on_while_the_keyring_hangs_and_asks_it_once(hanging, monkeypatch, method, path, body, status):
    monkeypatch.setattr(settings_routes, "list_cloud_models", lambda *a, **k: {"models": []})
    response, stood_still = asyncio.run(_request(method, path, json=body))
    assert response.status_code == status, response.text
    assert hanging in (["lookup"], []) and stood_still < 0.5
    assert read_runtime_override_payload()["privacy_mode"] == "offline"


def test_the_first_key_saved_does_not_stop_the_server_either(hanging):
    SETTINGS_PATH.write_text("{}")
    response, stood_still = asyncio.run(_request("PUT", "/settings", json={"notion_token": "fake"}))
    assert response.status_code == 503 and "did not answer" in response.json()["detail"]
    assert hanging == ["lookup"] and stood_still < 0.5


def test_a_keyring_that_worked_at_the_start_and_then_hangs_does_not_matter_for_a_switch(hanging, monkeypatch):
    key = (config_module.DATA_DIR / "credentials" / "wrapping.key").read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(credential_posix.subprocess, "run",
                      lambda command, **_kwargs: subprocess.CompletedProcess(command, 0, key, b""))
        config.reload()
        assert config.github_token == "ghp_fake"
    response, stood_still = asyncio.run(_request("PUT", "/settings", json={"voice_read_aloud": True}))
    assert response.status_code == 200, response.text
    assert hanging == [] and stood_still < 0.5
    assert read_runtime_override_payload() == {**SAVED, "voice_read_aloud": True}


def test_the_privacy_mode_never_loosens_while_the_settings_reload(saved, monkeypatch):
    seen = []
    read, apply = config_module.read_runtime_override_payload, config_module.Config.apply_overrides

    def reading(*args, **kwargs):
        seen.append(config.privacy_mode)   # what another thread sees, for as long as the keyring takes
        return read(*args, **kwargs)

    def applying(self, overrides):
        seen.append(config.privacy_mode)
        apply(self, overrides)
        seen.append(config.privacy_mode)

    monkeypatch.setattr(config_module, "read_runtime_override_payload", reading)
    monkeypatch.setattr(config_module.Config, "apply_overrides", applying)
    config.reload()
    assert seen == ["offline"] * 3 and config.privacy_mode == "offline"


def test_a_reload_takes_over_every_setting_at_once(saved):
    write_runtime_override_payload({**SAVED, "privacy_mode": "standard", "local": {"model_name": "other"}})
    assert (config.privacy_mode, config.local.model_name) != ("standard", "other")
    config.reload()
    assert (config.privacy_mode, config.local.model_name, config.github_token) == ("standard", "other", "ghp_fake")


def test_the_keyring_is_asked_again_after_the_pause(hanging, monkeypatch):
    read_runtime_override_payload()
    read_runtime_override_payload()
    assert hanging == ["lookup"]
    monkeypatch.setattr(credential_posix, "PAUSE_SECONDS", 0)
    credential_posix.forget_cached_keys()
    read_runtime_override_payload()
    read_runtime_override_payload()
    assert hanging == ["lookup"] * 3


def _full_disk(*_args, **_kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_a_folder_change_that_was_not_saved_is_an_error_and_not_in_use(saved, monkeypatch, tmp_path):
    before = config.file_tool_root
    with monkeypatch.context() as patch:
        patch.setattr(config_module, "_write_json_dict", _full_disk)
        response, _ = asyncio.run(_request("POST", "/workspace", json={"root": str(tmp_path)}))
    assert response.status_code == 500 and "No space left" in response.json()["detail"]
    assert config.file_tool_root == before
    # Old plain keys and no keyring: refused with the keyring's reason, like every other save.
    config_module._write_json_dict(config_module.SETTINGS_SECRETS_PATH, {"notion_token": "fake"}, chmod_owner_only=True)
    with monkeypatch.context() as patch:
        def locked(*_args, **_kwargs):
            raise credential_posix.WrappingKeyUnavailable("the keyring is locked")
        patch.setattr(credential_posix, "wrapping_key", locked)
        patch.setattr(config_module, "_saved_secrets", lambda _ref: {"github_token": "ghp_fake"})
        response, _ = asyncio.run(_request("POST", "/workspace", json={"root": str(tmp_path)}))
    assert response.status_code == 503 and "the keyring is locked" in response.json()["detail"]
    assert config.file_tool_root == before


def test_a_cleared_key_that_could_not_be_removed_is_an_error(saved, monkeypatch):
    write_runtime_override_payload({"privacy_mode": "offline"})
    secrets_path, real = config_module.SETTINGS_SECRETS_PATH, config_module._write_json_dict
    real(secrets_path, {"notion_token": "fake"}, chmod_owner_only=True)

    def cannot_write_the_plain_file(path, *args, **kwargs):
        return _full_disk() if path == secrets_path else real(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(config_module, "_write_json_dict", cannot_write_the_plain_file)
        response, _ = asyncio.run(_request("PUT", "/settings", json={"notion_token": ""}))
    assert response.status_code == 500 and "No space left" in response.json()["detail"]


def test_a_heartbeat_change_that_was_not_saved_is_an_error_and_not_in_use(saved, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(config_module, "_write_json_dict", _full_disk)
        response, _ = asyncio.run(_request("POST", "/heartbeat", json={"heartbeat_interval": 45}))
    assert response.status_code == 500 and "No space left" in response.json()["detail"]
    assert config.heartbeat_interval == 30
    response, _ = asyncio.run(_request("POST", "/heartbeat", json={"heartbeat_interval": 45}))
    assert response.json() == {"ok": True}
    assert (config.heartbeat_interval, read_runtime_override_payload()["heartbeat_interval"]) == (45, 45)
