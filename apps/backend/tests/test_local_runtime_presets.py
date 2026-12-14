"""The model-server presets in scripts/local_runtimes/ are what a re-render writes to ~/.config/echospeak/.

On 13 December 2026 the owner set two values in his installed Qwen4 preset (session 1b receipt): unload after 600 s
idle instead of 120 (each wake re-read a 7,400-token conversation for 52-56 s), and cap the host-memory prompt cache at
2 GB (the 8 GB default filled swap on a 16 GB machine). The template still had the old values, so re-rendering it as
its own header says (`envsubst < qwen4-preset.ini.in > ~/.config/echospeak/qwen4-preset.ini`) would have undone his
decision. These tests render each template the same way and read the values a server would get.
"""
from __future__ import annotations

import configparser
import os
import shutil
import subprocess
import string
from pathlib import Path

import pytest

RUNTIMES = Path(__file__).resolve().parents[1] / "scripts" / "local_runtimes"


def render(name: str, home: str = "/home/someone") -> configparser.ConfigParser:
    """What `envsubst` writes, parsed as llama-server reads a preset (INI, one section per model)."""
    text = string.Template((RUNTIMES / name).read_text(encoding="utf-8")).substitute({**os.environ, "HOME": home})
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(text)
    return parser


def test_qwen4_preset_sleeps_after_ten_idle_minutes():
    assert render("qwen4-preset.ini.in")["Qwen4-35B-A3B"]["sleep-idle-seconds"] == "600"


def test_qwen4_preset_caps_the_prompt_cache_at_two_gigabytes():
    assert render("qwen4-preset.ini.in")["Qwen4-35B-A3B"]["cache-ram"] == "2048"


def test_qwen4_preset_keeps_its_measured_placement_and_window():
    model = render("qwen4-preset.ini.in")["Qwen4-35B-A3B"]
    assert model["model"] == "/home/someone/models/unsloth/Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf"
    assert (model["ctx-size"], model["n-cpu-moe"], model["parallel"]) == ("32768", "30", "1")


@pytest.mark.parametrize("name", ["qwen4-preset.ini.in", "bonsai-preset.ini.in"])
def test_each_template_renders_without_leftover_variables(name):
    rendered = string.Template((RUNTIMES / name).read_text(encoding="utf-8")).substitute(HOME="/home/someone")
    assert "${" not in rendered
    assert render(name).sections(), f"{name} has no model section"


@pytest.mark.skipif(shutil.which("envsubst") is None, reason="envsubst (gettext) is not installed")
@pytest.mark.parametrize("name", ["qwen4-preset.ini.in", "bonsai-preset.ini.in"])
def test_the_real_envsubst_renders_what_these_tests_read(name):
    """The header's own command, not a stand-in (review note on the first version of these tests)."""
    real = subprocess.run(["envsubst"], input=(RUNTIMES / name).read_text(encoding="utf-8"), capture_output=True,
                          text=True, env={**os.environ, "HOME": "/home/someone"}, check=True).stdout
    assert real == string.Template((RUNTIMES / name).read_text(encoding="utf-8")).substitute(HOME="/home/someone")


@pytest.mark.parametrize("name, model", [("qwen4-preset.ini.in", "qwen4"), ("bonsai-preset.ini.in", "bonsai")])
def test_each_preset_gives_its_model_a_slot_folder_the_service_creates(name, model):
    """Session s12: saved conversation state survives the idle sleep only with a slot folder (agent/lean/slot_state.py)."""
    section = render(name)[render(name).sections()[-1]]
    assert section["slot-save-path"] == f"/home/someone/.cache/echospeak/slots/{model}"
    service = (RUNTIMES / f"echospeak-{model}.service").read_text(encoding="utf-8")
    assert f"ExecStartPre=/usr/bin/mkdir -p %h/.cache/echospeak/slots/{model}" in service
