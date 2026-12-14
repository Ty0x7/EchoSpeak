"""/context for models served from an EchoSpeak preset (campaign c1, A2.0b): Qwen4 and Bonsai.

Before, GET /settings/context-windows answered "This provider sets its own window" for them and offered nothing,
so the owner's saved 16K capped every turn while both servers served 32K. Every test here uses a preset under
tmp_path and a fake systemctl: nothing touches the owner's presets or services."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from config import config
from agent import preset_windows

QWEN4 = "Qwen4-35B-A3B"
PRESET = """# Qwen4 preset (test copy)
[Qwen4-35B-A3B]
model = /models/qwen4.gguf
ctx-size = 32768
n-cpu-moe = 30
fit-ctx = 32768

[Other-Model]
ctx-size = 8192
"""


@pytest.fixture
def preset(tmp_path, monkeypatch):
    path = tmp_path / "qwen4-preset.ini"
    path.write_text(PRESET, encoding="utf-8")
    monkeypatch.setitem(preset_windows.PRESETS, QWEN4, {"file": str(path), "unit": "echospeak-qwen4.service"})
    return path


def _runner(codes):
    calls = []

    def run(argv, **_):
        calls.append(argv)
        return SimpleNamespace(returncode=codes.pop(0) if codes else 0, stderr="unit failed")
    return run, calls


def test_render_changes_only_the_models_window():
    out = preset_windows.render(PRESET, QWEN4, 16384)
    assert preset_windows.window(out, QWEN4) == 16384 and "fit-ctx = 16384" in out
    assert "n-cpu-moe = 30" in out and preset_windows.window(out, "Other-Model") == 8192
    assert out.replace("16384", "32768") == PRESET


def test_only_sizes_measured_to_fit_are_offered():
    tokens = [c["tokens"] for c in preset_windows.choices(QWEN4)]
    assert tokens == [16384, 32768]
    assert preset_windows.choices("qwen3.5:9b") == []


def test_choosing_a_size_rewrites_the_preset_keeps_a_backup_and_restarts(preset):
    run, calls = _runner([0])
    result = preset_windows.apply(QWEN4, 16384, run=run)
    assert result["changed"] and result["previous"] == 32768 and result["window"] == 16384
    assert preset_windows.window(preset.read_text(), QWEN4) == 16384
    assert open(result["backup"]).read() == PRESET
    assert calls == [["systemctl", "--user", "restart", "echospeak-qwen4.service"]]


def test_the_same_size_changes_nothing(preset):
    run, calls = _runner([])
    assert preset_windows.apply(QWEN4, 32768, run=run)["changed"] is False and calls == []
    assert preset.read_text() == PRESET


def test_a_failed_restart_puts_the_previous_preset_back(preset):
    run, calls = _runner([1, 0])
    with pytest.raises(RuntimeError, match="previous preset is back"):
        preset_windows.apply(QWEN4, 16384, run=run)
    assert preset.read_text() == PRESET and len(calls) == 2


def test_sizes_that_do_not_fit_and_missing_presets_are_refused(preset, tmp_path, monkeypatch):
    run, calls = _runner([])
    with pytest.raises(ValueError, match="not offered"):
        preset_windows.apply(QWEN4, 65536, run=run)
    monkeypatch.setitem(preset_windows.PRESETS, QWEN4, {"file": str(tmp_path / "missing.ini"), "unit": "x"})
    with pytest.raises(LookupError):
        preset_windows.apply(QWEN4, 16384, run=run)
    assert calls == [] and preset.read_text() == PRESET


def test_context_report_offers_choices_for_a_preset_model(preset, monkeypatch):
    from api.routes.settings import context_windows_info
    from agent.lean import window
    from config import ModelProvider

    monkeypatch.setattr(config.local, "provider", ModelProvider.LOCALAI)
    monkeypatch.setattr(config.local, "model_name", QWEN4)
    monkeypatch.setattr(config.local, "context_length", 16384)
    monkeypatch.setattr(window, "served", lambda endpoint: 32768)
    info = asyncio.run(context_windows_info())
    assert [c["tokens"] for c in info["choices"]] == [16384, 32768]
    assert info["configured"] == 32768 and info["saved"] == 16384 and info["state"] == "served"
    assert info["preset"] == str(preset)


def test_setting_a_preset_window_saves_the_same_size(preset, monkeypatch):
    from api.routes import settings as route

    monkeypatch.setattr(config.local, "model_name", QWEN4)
    saved = []
    monkeypatch.setattr(route, "_apply_settings_patch", lambda patch: saved.append(patch))
    monkeypatch.setattr(preset_windows, "apply", lambda model, tokens: {"changed": True, "window": tokens})

    class Req:
        async def json(self):
            return {"tokens": 16384}
    out = asyncio.run(route.set_preset_context_window(Req()))
    assert out["success"] and saved == [{"local": {"context_length": 16384}}]
