"""The shared settings list (settings_schema.py): served to both looks, checked against the backend itself."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException

import api.routes.settings as settings_routes
import config as config_module
import settings_schema
from config import config


class _Req:
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}

    async def json(self):
        return self._body


@pytest.fixture
def temp_settings(tmp_path, monkeypatch):
    """settings.json in a temporary folder; the live one is never read or written."""
    path = tmp_path / "settings.json"
    monkeypatch.setattr(config_module, "SETTINGS_PATH", path)
    config.reload()
    yield path
    monkeypatch.undo()
    config.reload()


def _put(body):
    return asyncio.run(settings_routes.put_settings(_Req(body)))


def _dotted(public: dict, key: str):
    cur = public
    for part in key.split("."):
        cur = cur[part]
    return cur


def test_every_schema_key_is_a_real_setting_with_the_same_default(temp_settings):
    public = config.to_public_dict()
    for row in settings_schema.SETTINGS:
        assert _dotted(public, row["key"]) == row["default"], row["key"]
        assert row["group"] in {g["id"] for g in settings_schema.GROUPS}
        assert row["label"].strip()
        if row["type"] == "select":
            assert row["options"] and row["default"] in [o["value"] for o in row["options"]], row["key"]


def test_schema_route_serves_the_list_with_an_etag():
    resp = asyncio.run(settings_routes.settings_schema_route(_Req({})))
    body = json.loads(resp.body)
    assert body["settings"] == settings_schema.SETTINGS
    assert resp.headers["etag"] == settings_schema.schema_etag()
    again = asyncio.run(settings_routes.settings_schema_route(_Req({}, {"if-none-match": resp.headers["etag"]})))
    assert again.status_code == 304


def test_permission_labels_are_the_apps_and_include_email():
    labels = {r["key"]: r["label"] for r in settings_schema.SETTINGS if r["group"] == "permissions"}
    assert labels["allow_file_write"] == "Create and edit files"
    assert labels["allow_email"] == "Email"
    assert len(labels) == 9  # the master switch and eight more


def test_offline_wording_says_your_own_network_is_allowed():
    offline = next(o for o in settings_schema.BY_KEY["privacy_mode"]["options"] if o["value"] == "offline")
    assert "own network" in offline["description"]
    assert "Nothing leaves this computer" not in offline["description"]


def test_put_settings_rejects_unknown_keys_and_names_them(temp_settings):
    with pytest.raises(HTTPException) as err:
        _put({"privacy_mode": "private", "privcy_mode": "offline", "local": {"nope": 1}})
    assert err.value.status_code == 422
    assert "privcy_mode" in str(err.value.detail) and "local.nope" in str(err.value.detail)
    assert not temp_settings.exists() or "privacy_mode" not in json.loads(temp_settings.read_text())


def test_put_settings_rejects_a_value_that_is_not_an_option(temp_settings):
    with pytest.raises(HTTPException) as err:
        _put({"privacy_mode": "paranoid"})
    assert err.value.status_code == 422 and "privacy_mode" in str(err.value.detail)


def test_put_settings_still_takes_retired_keys_quietly(temp_settings):
    assert _put({"cron_enabled": True, "web_search_timeout": 9}).settings["web_search_timeout"] == 9


def test_companion_humor_is_retired_not_dead():
    assert "companion_humor" in config_module.RETIRED_SETTING_KEYS
    assert "companion_humor" not in config.to_public_dict()


def test_chat_effort_and_thinking_are_settings_that_chats_use_when_a_request_omits_them(temp_settings):
    from api.routes.chat import QueryRequest, chat_controls

    _put({"chat_reasoning_effort": "high", "chat_thinking_enabled": False})
    assert chat_controls(QueryRequest(message="hi")) == (False, "high")
    assert chat_controls(QueryRequest(message="hi", reasoning_effort="low", thinking_enabled=True)) == (True, "low")


def test_read_aloud_is_one_setting_and_the_old_terminal_key_moves_into_it(temp_settings):
    temp_settings.write_text(json.dumps({"voice_read_aloud_terminal": True}), encoding="utf-8")
    config.reload()
    assert config.voice_read_aloud is True
    _put({"voice_read_aloud": False})
    config.reload()
    assert config.voice_read_aloud is False   # the old key no longer overrides the new one
    assert "voice_read_aloud_terminal" not in config.to_public_dict()


def test_a_change_bumps_the_revision_and_says_which_keys(temp_settings):
    from settings_events import current

    before = current()["revision"]
    resp = _put({"lean_approval_mode": "never"})
    now = current()
    assert resp.revision == now["revision"] and now["revision"] > before
    assert now["changed"] == ["lean_approval_mode"]
    assert settings_routes._settings_response().revision == now["revision"]


def test_events_stream_sends_the_change(temp_settings):
    from settings_events import current, events_after

    start = current()["revision"]
    _put({"privacy_mode": "private"})
    items = events_after(start)
    assert items and items[-1]["changed"] == ["privacy_mode"] and items[-1]["revision"] > start


def test_the_offline_copies_in_the_terminal_and_the_app_match_the_backend_list():
    """A change to settings_schema.py needs ``python scripts/sync_settings_schema.py``; without it both looks keep
    the old words offline."""
    from pathlib import Path

    apps = Path(__file__).resolve().parents[2]
    for copy in (apps / "terminal" / "echospeak_cli" / "settings_schema.json",
                 apps / "web" / "src" / "settings" / "settingsSchema.json"):
        assert json.loads(copy.read_text(encoding="utf-8")) == json.loads(json.dumps(settings_schema.schema_payload())), copy


def test_revision_route_is_cheap_and_matches():
    from settings_events import current

    assert asyncio.run(settings_routes.settings_revision_route()) == current()


@pytest.mark.parametrize("old,expected", [("false", False), ("0", False), ("off", False), ("no", False), ("", False),
                                          (False, False), (None, False), ("true", True), ("on", True), (True, True), (1, True)])
def test_read_aloud_migration_reads_the_old_value_like_the_settings_reader_does(old, expected):
    assert config_module._migrate_read_aloud({"voice_read_aloud_terminal": old})["voice_read_aloud"] is expected
