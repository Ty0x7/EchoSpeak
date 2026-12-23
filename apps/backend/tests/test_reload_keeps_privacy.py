"""Settings that can't be loaded never loosen privacy: a reload keeps what is in use, a start goes to Offline mode."""

import json
import os
import stat

import pytest
from fastapi.testclient import TestClient

from agent import attention
from api import deps
from api.server import app
from config import SETTINGS_PATH, Config, config, read_runtime_override_payload, write_runtime_override_payload

SAVED = {"github_token": "ghp_fake", "privacy_mode": "offline", "user_display_name": "A", "heartbeat_enabled": False}
DAMAGED = {"half written": b'{"privacy_mode": "offline", "user_disp', "empty": b"", "zeros": b"\0" * 40,
           "not settings": b"[1, 2]", "not text": b'{"user_display_name": "\xff"}'}
unprivileged = pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs file permissions that count")


def copies():
    return sorted(SETTINGS_PATH.parent.glob("settings.damaged-*.json"))


@pytest.fixture(autouse=True)
def saved():
    before = read_runtime_override_payload()
    write_runtime_override_payload(SAVED)
    config.reload()
    yield
    SETTINGS_PATH.unlink(missing_ok=True)
    for copy in copies():
        copy.unlink()
    write_runtime_override_payload(before)
    config.reload()


@pytest.fixture
def client():
    return TestClient(app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8000", raise_server_exceptions=False)


def in_use(settings=config):
    return settings.privacy_mode, settings.user_display_name, settings.github_token


def _fail(*_args, **_kwargs):
    raise ValueError("ghp_fake is not a number")


@pytest.mark.parametrize("step", ["_load_env_vars", "_load_runtime_overrides", "apply_overrides"])
def test_a_save_whose_reload_fails_keeps_the_settings_in_use_and_says_so(client, monkeypatch, step):
    with monkeypatch.context() as patch:
        patch.setattr(Config, step, _fail)
        answer = client.put("/settings", json={"user_display_name": "B"})
    assert in_use() == ("offline", "A", "ghp_fake")
    assert read_runtime_override_payload()["user_display_name"] == "B"
    detail = answer.json()["detail"]
    assert answer.status_code == 503 and answer.json()["saved"] is True
    assert "saved, but not in use yet" in detail and "ValueError" in detail
    assert "ghp_fake" not in detail   # an error may quote a saved key
    # The next save that loads brings both in use.
    assert client.put("/settings", json={"voice_read_aloud": True}).status_code == 200
    assert in_use() == ("offline", "B", "ghp_fake") and config.voice_read_aloud is True


@pytest.mark.parametrize("content", DAMAGED.values(), ids=DAMAGED)
def test_a_damaged_file_leaves_a_running_app_as_it_is(client, content):
    SETTINGS_PATH.write_bytes(content)
    with pytest.raises(Exception, match="settings.json is damaged"):
        config.reload()
    assert in_use() == ("offline", "A", "ghp_fake")
    # A save would replace the file by this one switch, and privacy by its default.
    answer = client.put("/settings", json={"voice_read_aloud": True})
    assert answer.status_code == 500 and "settings.json is damaged" in answer.json()["detail"]
    assert "saved" not in answer.json()
    assert SETTINGS_PATH.read_bytes() == content and in_use() == ("offline", "A", "ghp_fake")


@pytest.mark.parametrize("content", DAMAGED.values(), ids=DAMAGED)
def test_a_start_with_a_damaged_file_is_offline_and_keeps_a_copy(content):
    SETTINGS_PATH.write_bytes(content)
    started = Config()
    assert started.privacy_mode == "offline"
    (copy,) = copies()
    assert copy.read_bytes() == content
    if os.name != "nt":
        assert stat.S_IMODE(copy.stat().st_mode) == 0o600   # an old file can hold keys
    assert "damaged" in started.settings_notice and "Offline" in started.settings_notice
    assert copy.name in started.settings_notice
    # The next start is no looser, still says why, and makes no second copy.
    again = Config()
    assert (again.privacy_mode, again.settings_notice) == (started.privacy_mode, started.settings_notice)
    assert copies() == [copy]


def test_after_a_damaged_start_the_owner_is_told_until_they_choose_a_mode(client):
    SETTINGS_PATH.write_bytes(DAMAGED["half written"])
    config.__dict__.update(Config().__dict__)

    def told():
        shown = [row for row in client.get("/settings").json()["issues"] if row["key"] == "settings_file"]
        assert [row["message"] for row in shown] == [item.detail for item in attention.collect()
                                                     if item.kind == "settings"]
        return bool(shown)

    assert told()
    assert client.put("/settings", json={"voice_read_aloud": True}).status_code == 200
    assert config.privacy_mode == "offline" and told()
    assert client.put("/settings", json={"privacy_mode": "standard"}).status_code == 200
    assert config.privacy_mode == "standard" and not told()
    assert len(copies()) == 1 and list(json.loads(SETTINGS_PATH.read_text())) == ["privacy_mode", "voice_read_aloud"]


@unprivileged
def test_a_file_that_may_not_be_read_is_left_alone(client):
    before = SETTINGS_PATH.read_bytes()
    SETTINGS_PATH.chmod(0)
    try:
        started = Config()
        answer = client.put("/settings", json={"voice_read_aloud": True})
    finally:
        SETTINGS_PATH.chmod(0o644)
    assert started.privacy_mode == "offline" and "can't be read" in started.settings_notice
    assert answer.status_code == 500 and "can't be read" in answer.json()["detail"]
    assert SETTINGS_PATH.read_bytes() == before and not copies()
    assert in_use(Config()) == in_use() == ("offline", "A", "ghp_fake")


@unprivileged
def test_a_damaged_file_in_a_folder_that_cannot_be_written_still_starts_offline():
    SETTINGS_PATH.write_bytes(DAMAGED["half written"])
    folder = SETTINGS_PATH.parent
    mode = stat.S_IMODE(folder.stat().st_mode)
    folder.chmod(0o500)
    try:
        started = Config()
    finally:
        folder.chmod(mode)
    assert started.privacy_mode == "offline" and "damaged" in started.settings_notice
    assert SETTINGS_PATH.read_bytes() == DAMAGED["half written"] and not copies()


def test_the_app_starts_offline_when_good_settings_cannot_be_loaded(monkeypatch):
    write_runtime_override_payload({**SAVED, "privacy_mode": "private"})
    before = SETTINGS_PATH.read_bytes()
    monkeypatch.setattr(Config, "apply_overrides", _fail)
    started = Config()
    assert started.privacy_mode == "offline" and "ValueError" in started.settings_notice
    assert "ghp_fake" not in started.settings_notice
    assert SETTINGS_PATH.read_bytes() == before and not copies()


def test_the_desktop_app_keeps_its_launch_key_after_a_damaged_start(monkeypatch):
    monkeypatch.setenv("ECHOSPEAK_RUNTIME_KIND", "desktop")
    monkeypatch.setenv("API_AUTH_KEY", "fake-launch-key")
    monkeypatch.setattr(Config, "apply_overrides", _fail)
    started = Config()
    assert (started.api_auth_enabled, started.api_auth_localhost_bypass, started.api_auth_key) == (
        True, False, "fake-launch-key")


def test_a_saved_privacy_mode_nobody_knows_is_not_standard():
    SETTINGS_PATH.write_text('{"privacy_mode": "ofline"}')
    started = Config()
    assert started.privacy_mode == "offline" and "privacy mode" in started.settings_notice


def test_a_missing_file_is_a_first_start():
    SETTINGS_PATH.unlink()
    started = Config()
    assert (started.privacy_mode, started.settings_notice) == ("standard", "") and not copies()


def test_lm_studio_only_stays_on_while_the_file_is_damaged():
    write_runtime_override_payload({**SAVED, "lm_studio_only": True})
    assert deps._is_lmstudio_only_enabled() is True
    SETTINGS_PATH.write_bytes(DAMAGED["half written"])
    assert deps._is_lmstudio_only_enabled() is True
