"""Setting up voice saves one or two public settings. It must never touch the saved API keys and tokens."""

import pytest

import config as config_module
from agent import drama_voice, voice_setup
from config import config, read_runtime_override_payload, write_runtime_override_payload

SAVED = {
    "github_token": "ghp_fake",
    "openai": {"api_key": "sk-fake", "model": "gpt-test"},
    "mcp_servers": {"notes": {"command": "notes", "enabled": False, "env": {"NOTES_TOKEN": "fake"}},
                    "other": {"command": "other", "enabled": False, "env": {"OTHER_TOKEN": "fake"}}},
    "user_display_name": "A",
}


@pytest.fixture(autouse=True)
def saved_settings():
    before = read_runtime_override_payload()
    write_runtime_override_payload(SAVED)
    config.reload()
    yield
    write_runtime_override_payload(before)
    config.reload()


def _assert_keys_are_saved():
    config.reload()
    assert (config.github_token, config.openai.api_key) == ("ghp_fake", "sk-fake")
    assert config.mcp_servers["notes"]["env"] == {"NOTES_TOKEN": "fake"}
    assert config.user_display_name == "A"


def test_turning_on_local_speech_input_keeps_every_saved_key():
    voice_setup._activate("base")
    _assert_keys_are_saved()
    assert config.voice_local_stt_provider == "faster-whisper-local"
    assert config.voice_faster_whisper_model_path == str(voice_setup.model_dir("base"))


def test_drama_voice_setup_keeps_every_saved_key():
    drama_voice._save({"voice_drama_cpu_layers": 4})
    _assert_keys_are_saved()
    assert config.voice_drama_cpu_layers == 4


@pytest.mark.parametrize("migrate", [False, True])
def test_settings_read_without_secrets_can_be_written_back(migrate):
    payload = read_runtime_override_payload(include_secrets=False, migrate_legacy=migrate)
    assert "github_token" not in payload and "api_key" not in payload["openai"]
    payload["user_display_name"] = "B"
    write_runtime_override_payload(payload)
    assert read_runtime_override_payload() == {**SAVED, "user_display_name": "B"}


def test_a_key_added_to_settings_read_without_secrets_joins_the_saved_ones():
    payload = read_runtime_override_payload(include_secrets=False)
    payload["notion_token"] = "fake-notion"
    write_runtime_override_payload(payload)
    assert read_runtime_override_payload() == {**SAVED, "notion_token": "fake-notion"}


def test_keys_can_still_be_removed():
    # One key blanked in settings read without secrets, and a connector taken out: only those go.
    payload = read_runtime_override_payload(include_secrets=False)
    payload["github_token"] = ""
    del payload["mcp_servers"]["other"]
    write_runtime_override_payload(payload)
    saved = read_runtime_override_payload()
    assert "github_token" not in saved and saved["openai"]["api_key"] == "sk-fake"
    assert saved["mcp_servers"] == {"notes": SAVED["mcp_servers"]["notes"]}

    # A full payload with no key left in it still deletes the stored credential.
    write_runtime_override_payload({"user_display_name": "A"})
    assert read_runtime_override_payload() == {"user_display_name": "A"}
    assert "_credential_refs" not in config_module._read_json_dict(config_module.SETTINGS_PATH)


def test_keys_in_the_old_plain_secrets_file_survive_too():
    write_runtime_override_payload({"user_display_name": "A"})
    config_module._write_json_dict(config_module.SETTINGS_SECRETS_PATH, {"github_token": "ghp_old"})
    payload = read_runtime_override_payload(include_secrets=False, migrate_legacy=False)
    payload["user_display_name"] = "B"
    write_runtime_override_payload(payload)
    assert read_runtime_override_payload() == {"user_display_name": "B", "github_token": "ghp_old"}
