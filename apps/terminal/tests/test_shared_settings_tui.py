"""The terminal and the app are two looks at one settings list (apps/backend/settings_schema.py).

These fail when the terminal words a shared setting differently, keeps a second copy of the list, or stops
following the app: effort, read aloud, wording, a change made elsewhere, and a model chosen in the app.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("prompt_toolkit")
pytest.importorskip("rich")

from echospeak_cli import control  # noqa: E402

from test_settings_tui import SettingsClient, session, settle  # noqa: E402

TERMINAL = Path(__file__).resolve().parents[1]
BACKEND_SCHEMA = TERMINAL.parent / "backend" / "settings_schema.py"


def _backend_schema() -> dict:
    spec = importlib.util.spec_from_file_location("backend_settings_schema", BACKEND_SCHEMA)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return json.loads(json.dumps(mod.schema_payload()))


def test_the_offline_copy_is_the_backends_list():
    copy = json.loads((TERMINAL / "echospeak_cli" / "settings_schema.json").read_text(encoding="utf-8"))
    assert copy == _backend_schema()


def test_every_table_the_terminal_shows_comes_from_the_list():
    schema = _backend_schema()
    rows = {r["key"]: r for r in schema["settings"]}
    assert [k for k, _l, _d in control.PERMISSIONS] == [r["key"] for r in schema["settings"] if r["group"] == "permissions"]
    for key, label, help_ in control.PERMISSIONS:
        assert label == rows[key]["label"] and help_ == rows[key].get("help", "")
    for value, text in control.APPROVAL_MODES.items():
        assert text == next(o for o in rows["lean_approval_mode"]["options"] if o["value"] == value)["description"]
    for value, text in control.PRIVACY_MODES.items():
        assert text == next(o for o in rows["privacy_mode"]["options"] if o["value"] == value)["description"]
    assert control.SEARCH_PROVIDERS == {o["value"]: o["label"] for o in rows["web_search_provider"]["options"]}
    assert set(control.ASSISTANT_MODES) == {o["value"] for o in rows["assistant_mode"]["options"]}


def test_no_label_of_a_shared_setting_is_written_a_second_time_in_the_terminal():
    sources = "\n".join((TERMINAL / "echospeak_cli" / name).read_text(encoding="utf-8")
                        for name in ("control.py", "tui/app.py", "repl.py", "main.py"))
    for row in _backend_schema()["settings"]:
        for text in [row["label"], *(o["label"] for o in row.get("options", []) if len(o["label"]) > 5)]:
            if text in control.TOOLSET_INFO.values():   # an agent's tool group is named the same by coincidence
                continue
            assert f'"{text}"' not in sources, f"{text!r} is typed in the terminal; read it from the list"


def test_offline_wording_is_not_the_old_false_claim():
    assert "Nothing leaves this computer" not in control.PRIVACY_MODES["offline"]
    assert "own network" in control.PRIVACY_MODES["offline"]


def test_permissions_include_email_and_use_the_apps_names():
    assert control.switch_key("email") == "allow_email"
    assert control.switch_label("allow_open_chrome") == "Open Chrome"
    assert len(control.PERMISSIONS) == 9


def test_every_setting_the_terminal_writes_is_in_the_list():
    source = (TERMINAL / "echospeak_cli" / "tui" / "app.py").read_text(encoding="utf-8")
    written = set(re.findall(r'put_setting, self\.client, "([a-z_.]+)"', source))
    written |= set(re.findall(r'"PUT", "/settings", \{"([a-z_.]+)"', source))
    keys = {r["key"] for r in _backend_schema()["settings"]}
    assert written and written <= keys, written - keys


def test_a_model_saved_in_settings_is_not_asked_about_again():
    s = {"use_local_models": True, "local": {"provider": "ollama", "model_name": "qwen3.5:9b"}}
    assert "chosen automatically" in control.model_setup_reason(s, ["qwen3.5:9b"], "")
    assert control.model_setup_reason(s, ["qwen3.5:9b"], "", saved=True) == ""
    assert "not installed" in control.model_setup_reason(s, ["other"], "", saved=True)


def test_model_saved_reads_the_override_and_the_saved_window():
    class C:
        def get(self, path, **k):
            return {"settings": {"local": {"context_length": 65536}}, "overrides": {"local": {"model_name": "m"}}}
    assert control.model_saved(C()) == (True, 65536)


class EffortClient(SettingsClient):
    def __init__(self):
        super().__init__()
        self.settings.update(chat_reasoning_effort="medium", chat_thinking_enabled=True, voice_read_aloud=False,
                             privacy_mode="offline")
        self.revision = 1

    def get(self, path, **params):
        if path == "/settings/revision":
            return {"revision": self.revision, "changed": []}
        return super().get(path, **params)


def test_effort_command_saves_the_shared_setting():
    async def go(tui):
        await tui.cmd_effort(["high"])
        assert ("PUT", "/settings", {"chat_reasoning_effort": "high"}) in tui.client.writes
        await tui.cmd_effort(["extra", "high"])
        assert ("PUT", "/settings", {"chat_reasoning_effort": "extra_high"}) in tui.client.writes
    session(go, EffortClient())


def test_effort_thinking_toggle_and_a_bad_word():
    async def go(tui):
        await tui.cmd_effort(["thinking", "off"])
        assert ("PUT", "/settings", {"chat_thinking_enabled": False}) in tui.client.writes
        with pytest.raises(LookupError):
            await tui.cmd_effort(["loud"])
    session(go, EffortClient())


def test_a_change_made_in_the_app_reaches_the_footer_and_read_aloud():
    async def go(tui):
        await tui._watch_settings()                      # first look: remembers the revision
        assert tui.approval_mode == "smart" and await tui._read_aloud_on() is False
        tui.client.settings.update(lean_approval_mode="never", voice_read_aloud=True)
        await tui._watch_settings()                      # same revision: nothing is re-read
        assert tui.approval_mode == "smart"
        tui.client.revision = 2                          # the app saved
        await tui._watch_settings()
        assert tui.approval_mode == "never" and await tui._read_aloud_on() is True
    session(go, EffortClient())


def test_read_aloud_uses_the_shared_key():
    async def go(tui):
        await tui.cmd_voice(["on"])
        assert ("PUT", "/settings", {"voice_read_aloud": True}) in tui.client.writes
    session(go, EffortClient())


def test_shift_tab_starts_from_what_is_saved_not_from_a_three_second_old_copy():
    async def go(tui):
        tui.client.settings["lean_approval_mode"] = "always"      # the app just changed it; the poll hasn't run
        assert tui.approval_mode == "smart"
        await tui._cycle_mode()
        puts = [w for w in tui.client.writes if w[1] == "/settings" and "lean_approval_mode" in w[2]]
        assert puts[-1][2] == {"lean_approval_mode": "smart"}     # next after always, not after smart
    session(go, EffortClient())


def test_bodies_do_not_end_in_two_full_stops():
    source = (TERMINAL / "echospeak_cli" / "tui" / "app.py").read_text(encoding="utf-8")
    assert 'control.APPROVAL_MODES["never"] + "."' not in source
    assert 'control.APPROVAL_MODES[mode] + "."' not in source
    assert 'f"{label}: {desc}."' not in source
