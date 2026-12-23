"""The desktop keyring can be locked, missing or slow. The saved settings must still load, and nothing that is saved
while the keys can't be read may erase them."""

import errno
import json
import os
import shutil
import stat
import subprocess

import pytest
from fastapi.testclient import TestClient

import config as config_module
from agent import credential_broker, credential_posix, model_runtime, voice_setup
from api.routes import settings as settings_routes
from api.server import app
from config import SETTINGS_PATH, SETTINGS_SECRETS_PATH, Config, config, read_runtime_override_payload, write_runtime_override_payload

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the desktop keyring is the non-Windows store")

SAVED = {
    "github_token": "ghp_fake",
    "openai": {"api_key": "sk-fake", "model": "gpt-test"},
    "privacy_mode": "offline",
    "user_display_name": "A",
    "api": {"host": "0.0.0.0", "port": 8123},
    "mcp_servers": {"notes": {"command": "notes", "enabled": False, "env": {"NOTES_TOKEN": "fake"}}},
}


class Keyring:
    def __init__(self, monkeypatch):
        self.monkeypatch, self.real = monkeypatch, credential_posix.wrapping_key

    def lock(self):
        def locked(*_args, **_kwargs):
            raise credential_posix.WrappingKeyUnavailable("the keyring is locked")
        self.monkeypatch.setattr(credential_posix, "wrapping_key", locked)
        config.reload()

    def unlock(self):
        self.monkeypatch.setattr(credential_posix, "wrapping_key", self.real)


@pytest.fixture
def keyring(monkeypatch):
    before = read_runtime_override_payload()
    ring = Keyring(monkeypatch)
    yield ring
    ring.unlock()
    write_runtime_override_payload(before)
    config.reload()


@pytest.fixture
def locked(keyring):
    write_runtime_override_payload(SAVED)
    keyring.lock()
    return keyring


client = TestClient(app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8000")


def _saved_after_unlock(ring):
    ring.unlock()
    return read_runtime_override_payload()


def test_the_other_settings_still_load(locked):
    started = Config()
    assert started.privacy_mode == "offline"
    assert (started.user_display_name, started.openai.model, started.api.port) == ("A", "gpt-test", 8123)
    assert started.github_token == "" and started.openai.api_key == ""


def test_what_needs_a_key_to_be_safe_stays_off(locked):
    # A server open to the network without its key refuses to start, and a connector without its key looks edited.
    started = Config()
    assert started.api.host in {"127.0.0.1", "localhost"}
    assert not started.mcp_servers


def test_a_switch_is_saved_and_the_keys_survive(locked):
    response = client.put("/settings", json={"voice_read_aloud": True})
    assert response.status_code == 200, response.text
    assert "_credential_refs" not in response.text
    assert config.privacy_mode == "offline" and config.voice_read_aloud is True
    assert _saved_after_unlock(locked) == {**SAVED, "voice_read_aloud": True}


def test_the_heartbeat_and_workspace_saves_keep_the_keys(locked, tmp_path):
    assert client.post("/heartbeat", json={"heartbeat_interval": 45}).status_code == 200
    assert client.post("/workspace", json={"root": str(tmp_path)}).status_code == 200
    assert config.heartbeat_interval == 45 and not config.mcp_servers
    assert _saved_after_unlock(locked) == {**SAVED, "heartbeat_interval": 45, "file_tool_root": str(tmp_path)}


@pytest.mark.parametrize("patch", [
    {"notion_token": "fake"}, {"github_token": ""}, {"openai": {"api_key": "sk-other"}},
    {"mcp_servers": {"notes": {"command": "something-else"}}},
])
def test_changing_a_key_or_a_connector_is_refused_with_the_reason(locked, patch):
    before = SETTINGS_PATH.read_bytes()
    response = client.put("/settings", json=patch)
    assert response.status_code == 503
    assert "not saved" in response.json()["detail"] and "the keyring is locked" in response.json()["detail"]
    assert SETTINGS_PATH.read_bytes() == before
    assert _saved_after_unlock(locked) == SAVED


def test_the_first_start_setup_does_not_replace_saved_settings(locked, monkeypatch):
    # Only a cloud key is saved, so nothing in the readable settings says a model was chosen.
    locked.unlock()
    write_runtime_override_payload({"openai": {"api_key": "sk-fake"}})
    locked.lock()
    monkeypatch.delenv("USE_LOCAL_MODELS", raising=False)
    monkeypatch.delenv("LOCAL_MODEL_NAME", raising=False)
    monkeypatch.setattr(settings_routes, "_AUTOCONFIG_LAST", 0.0)
    monkeypatch.setattr(model_runtime, "detect_local_providers", lambda *a, **k: [
        {"provider": "ollama", "base_url": "http://localhost:11434", "models": ["other"], "running": True}])
    assert settings_routes._autoconfigure_local_provider() is None
    assert _saved_after_unlock(locked) == {"openai": {"api_key": "sk-fake"}}


def test_a_keyring_that_unlocks_between_reading_and_saving_loses_nothing(locked):
    payload = read_runtime_override_payload()
    locked.unlock()
    write_runtime_override_payload({**payload, "user_display_name": "B"})
    assert read_runtime_override_payload() == {**SAVED, "user_display_name": "B"}


def test_no_keyring_and_no_saved_key_works_as_usual(keyring):
    write_runtime_override_payload({"user_display_name": "A"})
    keyring.lock()
    assert Config().user_display_name == "A"
    assert client.put("/settings", json={"voice_read_aloud": True}).status_code == 200
    assert read_runtime_override_payload() == {"user_display_name": "A", "voice_read_aloud": True}
    refused = client.put("/settings", json={"github_token": "ghp_new"})
    assert refused.status_code == 503 and "the keyring is locked" in refused.json()["detail"]
    assert read_runtime_override_payload() == {"user_display_name": "A", "voice_read_aloud": True}


def test_keys_in_the_old_plain_file_load_without_a_keyring_and_are_not_erased(keyring):
    write_runtime_override_payload({"user_display_name": "A", "privacy_mode": "offline"})
    config_module._write_json_dict(SETTINGS_SECRETS_PATH, {"github_token": "ghp_old"}, chmod_owner_only=True)
    keyring.lock()
    started = Config()
    assert (started.privacy_mode, started.github_token) == ("offline", "ghp_old")
    assert client.put("/settings", json={"voice_read_aloud": True}).status_code == 503
    assert json.loads(SETTINGS_SECRETS_PATH.read_text()) == {"github_token": "ghp_old"}


def _full_disk(*_args, **_kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


@pytest.fixture(params=["folder not writable", "credentials is not a folder", "disk full", "settings cannot be written"])
def cannot_move_plain_keys(request, keyring, monkeypatch):
    """Old plain keys, and a disk that doesn't let them move into the credential store."""
    write_runtime_override_payload({"user_display_name": "A", "privacy_mode": "offline"})
    config_module._write_json_dict(SETTINGS_SECRETS_PATH, {"github_token": "ghp_old"}, chmod_owner_only=True)
    folder, aside = config_module.DATA_DIR / "credentials", config_module.DATA_DIR / "credentials-aside"
    if folder.exists():
        folder.rename(aside)
    monkeypatch.setattr(credential_broker, "_BROKER", None)
    credential_posix.forget_cached_keys()
    if request.param == "folder not writable":
        folder.mkdir()
        folder.chmod(0o500)
        if os.access(folder, os.W_OK):
            folder.rmdir()
            if aside.exists():
                aside.rename(folder)
            pytest.skip("this user may write anywhere")
    elif request.param == "credentials is not a folder":
        folder.write_text("")
    elif request.param == "disk full":
        monkeypatch.setattr(credential_broker.os, "fsync", _full_disk)
    else:
        real = config_module._write_json_dict
        monkeypatch.setattr(config_module, "_write_json_dict", lambda path, *args, **kwargs: _full_disk()
                            if path == SETTINGS_PATH else real(path, *args, **kwargs))
    yield request.param
    monkeypatch.undo()
    if folder.is_dir():
        folder.chmod(0o700)
        shutil.rmtree(folder)
    else:
        folder.unlink(missing_ok=True)
    if aside.exists():
        aside.rename(folder)
    credential_broker._BROKER = None
    credential_posix.forget_cached_keys()


def test_old_plain_keys_that_cannot_be_moved_still_work_and_nothing_is_reset(cannot_move_plain_keys, monkeypatch):
    settings_before = SETTINGS_PATH.read_bytes()
    config.reload()
    assert (config.privacy_mode, config.user_display_name, config.github_token) == ("offline", "A", "ghp_old")
    refused = client.put("/settings", json={"voice_read_aloud": True})
    assert refused.status_code in {500, 503}
    # Nor does the start-up model setup, which asks nobody.
    monkeypatch.delenv("USE_LOCAL_MODELS", raising=False)
    monkeypatch.delenv("LOCAL_MODEL_NAME", raising=False)
    monkeypatch.setattr(settings_routes, "_AUTOCONFIG_LAST", 0.0)
    monkeypatch.setattr(model_runtime, "detect_local_providers", lambda *a, **k: [
        {"provider": "ollama", "base_url": "http://localhost:11434", "models": ["other"], "running": True}])
    assert settings_routes._autoconfigure_local_provider() is None
    assert SETTINGS_PATH.read_bytes() == settings_before
    assert json.loads(SETTINGS_SECRETS_PATH.read_text()) == {"github_token": "ghp_old"}
    if cannot_move_plain_keys == "settings cannot be written":
        # The copy that could not be linked from settings.json is not left behind, once per read.
        assert not list((config_module.DATA_DIR / "credentials").glob("*.bin"))


def test_the_provider_page_works_without_a_keyring_and_with_old_plain_keys(keyring, monkeypatch):
    write_runtime_override_payload({"privacy_mode": "offline"})
    config_module._write_json_dict(SETTINGS_SECRETS_PATH, {"github_token": "ghp_old"}, chmod_owner_only=True)
    keyring.lock()
    monkeypatch.delenv("USE_LOCAL_MODELS", raising=False)
    monkeypatch.delenv("LOCAL_MODEL_NAME", raising=False)
    monkeypatch.setattr(settings_routes, "_AUTOCONFIG_LAST", 0.0)
    monkeypatch.setattr(model_runtime, "detect_local_providers", lambda *a, **k: [
        {"provider": "ollama", "base_url": "http://localhost:11434", "models": ["other"], "running": True}])
    assert client.get("/provider").status_code == 200
    # Asked for by hand, it says why it could not.
    asked = client.post("/provider/detect")
    assert asked.status_code == 503 and "the keyring is locked" in asked.json()["detail"]


def test_voice_setup_with_a_locked_keyring_keeps_everything(locked):
    voice_setup._activate("base")
    saved = _saved_after_unlock(locked)
    assert saved.pop("voice_local_stt_provider") == "faster-whisper-local" and saved.pop("voice_faster_whisper_model_path")
    assert saved == SAVED


def test_old_plain_keys_that_were_moved_are_left_out_when_secrets_are(keyring):
    config_module._write_json_dict(SETTINGS_PATH, {"user_display_name": "A", "github_token": "ghp_old"})
    payload = read_runtime_override_payload(include_secrets=False)
    assert "ghp_old" not in json.dumps(payload) and "ghp_old" not in SETTINGS_PATH.read_text()
    assert read_runtime_override_payload() == {"user_display_name": "A", "github_token": "ghp_old"}


def _refused_key_change():
    response = client.put("/settings", json={"github_token": "ghp_new"})
    assert response.status_code == 503
    return response.json()["detail"]


def test_the_refusal_says_unlock_first_and_never_that_a_locked_key_is_missing(keyring, monkeypatch):
    write_runtime_override_payload(SAVED)
    credential_posix.forget_cached_keys()
    with monkeypatch.context() as patch:
        patch.setenv("ECHOSPEAK_CREDENTIAL_KEYFILE", "0")
        patch.setattr(credential_posix, "KEYFILE_BACKEND", "another backend")   # so these keys count as the keyring's
        # What secret-tool answers both for a locked keyring and for a key that isn't there.
        patch.setattr(credential_posix, "_secret_tool", lambda args, **_: subprocess.CompletedProcess(args, 1, b"", b""))
        detail = _refused_key_change()
    folder = str(config_module.DATA_DIR / "credentials")
    assert detail.index("not saved, so your saved keys stay safe") < detail.index("First unlock your desktop keyring") \
        < detail.index("Only if the keys are gone for good, move (don't delete)") < detail.index(folder) \
        < detail.index("Moving it back later won't reconnect the old keys")
    assert "locked, or it no longer has" in detail and "is missing" not in detail


def test_the_refusal_names_a_missing_key_file_and_no_keyring(keyring):
    write_runtime_override_payload(SAVED)
    credential_posix.forget_cached_keys()
    key_file = config_module.DATA_DIR / "credentials" / "wrapping.key"
    aside = key_file.rename(key_file.with_name("aside.key"))
    try:
        detail = _refused_key_change()
    finally:
        aside.rename(key_file)
    assert f"First put the key file {key_file} back" in detail and "keyring" not in detail


def test_old_plain_keys_never_replace_stored_ones_that_cannot_be_read(locked):
    config_module._write_json_dict(SETTINGS_SECRETS_PATH, {"notion_token": "fake-old"}, chmod_owner_only=True)
    Config()
    assert _saved_after_unlock(locked) == {**SAVED, "notion_token": "fake-old"}


def test_keys_that_are_gone_for_good_can_be_entered_again(locked):
    for path in (config_module.DATA_DIR / "credentials").glob("*.bin"):
        path.unlink()
    locked.unlock()
    assert client.put("/settings", json={"github_token": "ghp_new"}).status_code == 200
    assert read_runtime_override_payload()["github_token"] == "ghp_new"
    assert config.privacy_mode == "offline"


def test_a_save_that_fails_midway_leaves_the_old_settings(keyring, monkeypatch):
    write_runtime_override_payload({"user_display_name": "A"})
    SETTINGS_PATH.chmod(0o640)

    def full_disk(*_args, **_kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(config_module.os, "fsync", full_disk)
    with pytest.raises(OSError):
        write_runtime_override_payload({"user_display_name": "B"})
    monkeypatch.undo()
    assert read_runtime_override_payload() == {"user_display_name": "A"}
    write_runtime_override_payload({"user_display_name": "B"})
    assert read_runtime_override_payload() == {"user_display_name": "B"}
    assert stat.S_IMODE(SETTINGS_PATH.stat().st_mode) == 0o640
    assert not [p.name for p in SETTINGS_PATH.parent.iterdir() if p.name.endswith(".tmp")]
