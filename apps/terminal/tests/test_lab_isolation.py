"""The screenshot labs never let the TUI under test reach the owner's real folders (s12 Phase 8 incident).

XDG_DATA_HOME outranks HOME when the TUI picks its data folder, so a caller's XDG_DATA_HOME once made the TUI in
uilab reject the lab backend and start a backend of its own on the owner's real data folder.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import sizelab as lab


def lab_env(tmp: Path) -> dict:
    return {"ECHOSPEAK_RUNTIME_DIR": str(tmp / "rt"), "ECHOSPEAK_DATA_DIR": str(tmp / "data"), "HOME": str(tmp / "home")}


def test_the_tmux_server_never_inherits_the_callers_data_folders(monkeypatch):
    monkeypatch.setattr(lab, "CURRENT", {})
    for name, value in (("XDG_DATA_HOME", "/home/someone/.local/share"), ("XDG_STATE_HOME", "/x"),
                        ("XDG_CONFIG_HOME", "/x"), ("XDG_CACHE_HOME", "/x"), ("ECHOSPEAK_DATA_DIR", "/x"),
                        ("TMUX", "/tmp/tmux-1000/default,1,0")):
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PATH", "/usr/bin")
    env = lab.lab_environ()
    assert not [k for k in env if k.startswith(lab.LEAKY)] and env["PATH"] == "/usr/bin"
    assert env["LOCAL_GPU_HANDOFF"] == "0" and env["LOCAL_GPU_PEERS"] == ""   # for a backend a TUI starts itself


def test_a_lab_environment_passes_the_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", "/home/someone/.local/share")
    lab.assert_isolated(lab_env(tmp_path), tmp_path)


def test_the_guard_refuses_a_data_folder_outside_the_lab(tmp_path):
    env = {**lab_env(tmp_path), "ECHOSPEAK_DATA_DIR": ""}
    env["XDG_DATA_HOME"] = "/home/someone/.local/share"   # what the incident's TUI saw
    with pytest.raises(RuntimeError, match="not isolated"):
        lab.assert_isolated(env, tmp_path)


def test_the_guard_refuses_a_runtime_folder_outside_the_lab(tmp_path):
    with pytest.raises(RuntimeError, match="not isolated"):
        lab.assert_isolated({**lab_env(tmp_path), "ECHOSPEAK_RUNTIME_DIR": "/run/user/1000/echospeak"}, tmp_path)


def test_backends_started_by_terminal_tests_never_ask_real_runtimes_to_unload(tmp_path, monkeypatch):
    """A lab or integration backend calls a scripted model on loopback; with the GPU handoff on it would ask the
    machine's llama-servers (8080, 8081) and Ollama (11434) to unload. Off, with no peers, whatever extra_env says."""
    monkeypatch.setenv("LOCAL_GPU_HANDOFF", "1")
    monkeypatch.setenv("LOCAL_GPU_PEERS", "http://127.0.0.1:8080,http://127.0.0.1:8081")
    dirs = {name: tmp_path / name for name in ("data", "logs", "home", "rt")}
    env = lab.backend_env(dirs, "http://127.0.0.1:9/v1", "k", "m", {"LOCAL_GPU_HANDOFF": "1"})
    assert env["LOCAL_GPU_HANDOFF"] == "0" and env["LOCAL_GPU_PEERS"] == ""


def test_real_model_labs_keep_the_handoff_they_need(tmp_path, monkeypatch):
    """rootlab, envprobe and mcplab call the real model servers: there the handoff makes room on the card."""
    monkeypatch.delenv("LOCAL_GPU_HANDOFF", raising=False)
    monkeypatch.delenv("LOCAL_GPU_PEERS", raising=False)
    dirs = {name: tmp_path / name for name in ("data", "logs", "home", "rt")}
    env = lab.backend_env(dirs, "http://127.0.0.1:8080/v1", "k", "m", handoff=True)
    assert "LOCAL_GPU_HANDOFF" not in env and "LOCAL_GPU_PEERS" not in env


def _lab_folders(tmp_path) -> dict:
    return {name: tmp_path / name for name in ("data", "logs", "home", "rt", "state", "cwd")}


def test_every_tui_a_lab_starts_through_tmux_is_checked_first(tmp_path, monkeypatch):
    """Labs that forget ECHOSPEAK_DATA_DIR (commandlab, sessionlab) still get the lab backend's folder, and a TUI
    pointed anywhere else is refused before tmux runs."""
    monkeypatch.setattr(lab, "CURRENT", _lab_folders(tmp_path))
    ran: list = []
    monkeypatch.setattr(lab.subprocess, "run", lambda *a, **k: ran.append(a) or type("R", (), {"returncode": 0, "stdout": ""})())
    env = lab.lab_environ()
    assert env["ECHOSPEAK_DATA_DIR"] == str(tmp_path / "data") and env["HOME"] == str(tmp_path / "home")
    forgetful = f"env ECHOSPEAK_RUNTIME_DIR={tmp_path / 'rt'} HOME={tmp_path / 'home'} python echospeak new"
    lab.tmux("new-session", "-d", "-s", "lab", forgetful)
    assert len(ran) == 1
    for bad in (f"env ECHOSPEAK_DATA_DIR={tmp_path / 'other'} python echospeak",          # inside, not the backend's
                "env ECHOSPEAK_RUNTIME_DIR=/run/user/1000/echospeak python echospeak",         # outside
                "env ECHOSPEAK_DATA_DIR=/home/someone/.local/share/ai.echospeak.desktop/runtime python echospeak"):
        with pytest.raises(RuntimeError, match="not isolated"):
            lab.tmux("new-session", "-d", "-s", "lab", bad)
    assert len(ran) == 1
