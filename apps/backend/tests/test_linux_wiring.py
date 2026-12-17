"""Linux wiring (11.18.15): screen capture on Wayland, reminders with the app closed, companion autostart,
the desktop entry, and the start-at-login setting. Everything uses temp dirs and fakes: no real grim,
notify-send, systemctl, autostart file or desktop entry is touched."""

import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Linux desktop wiring")

REPO = Path(__file__).resolve().parents[3]


def _png(color, size=(8, 6)):
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def _fake_bin(tmp_path, name, body):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return d


# ── 1. screen capture ────────────────────────────────────────────────────────────────────────────────────────
def test_wayland_capture_uses_grim_not_mss(tmp_path, monkeypatch):
    from io_module import vision

    png = tmp_path / "shot.png"
    png.write_bytes(_png((10, 200, 30)))
    bindir = _fake_bin(tmp_path, "grim", f'cat "{png}"\n')
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-fake")
    monkeypatch.setitem(sys.modules, "mss", None)  # importing mss would raise: it must not be used
    image = vision.capture_screen()
    assert image is not None and image.shape[:2] == (6, 8)
    assert image[0, 0].tolist() == [30, 200, 10]  # BGR


def test_black_frame_is_an_error_not_an_image(tmp_path, monkeypatch):
    from io_module import vision

    png = tmp_path / "black.png"
    png.write_bytes(_png((0, 0, 0)))
    bindir = _fake_bin(tmp_path, "grim", f'cat "{png}"\n')
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-fake")
    assert vision.capture_screen() is None
    assert "black" in vision.last_capture_error().lower()
    result = vision.VisionManager().capture_and_analyze()
    assert "black" in result["error"].lower()


def test_wayland_without_grim_says_so(tmp_path, monkeypatch):
    from io_module import vision

    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-fake")
    monkeypatch.setitem(sys.modules, "mss", None)
    assert vision.capture_screen() is None
    assert "grim" in vision.last_capture_error()


def test_failing_grim_reports_its_message(tmp_path, monkeypatch):
    from io_module import vision

    bindir = _fake_bin(tmp_path, "grim", 'echo "compositor doesn\'t support screencopy" >&2\nexit 1\n')
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-fake")
    assert vision.capture_screen() is None
    assert "screencopy" in vision.last_capture_error()


def test_vision_route_error_carries_the_reason(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import asyncio
    from api.routes import system
    from io_module import vision

    monkeypatch.setattr(vision, "capture_screen", lambda: (setattr(vision, "_last_error", "grim is missing"), None)[1])
    monkeypatch.setattr(system, "get_vision_manager", lambda: vision.VisionManager())
    with pytest.raises(HTTPException) as err:
        asyncio.run(system.analyze_screen())
    assert err.value.status_code == 500 and err.value.detail == "grim is missing"


# ── 2. reminders with the app closed ─────────────────────────────────────────────────────────────────────────
@pytest.fixture
def feed():
    from agent import notifications

    notifications.reset()
    yield notifications
    notifications.reset()


def test_unclaimed_reminder_goes_to_the_os_when_no_app_is_polling(feed):
    sent = []
    feed.push("Stand up", "Time to stretch")
    n = feed.deliver_to_os(lambda t, b: sent.append((t, b)) or True, grace=0)
    assert n == 1 and sent == [("Stand up", "Time to stretch")]
    assert feed.claim() == []  # marked shown: the app opening later does not replay it
    assert feed.deliver_to_os(lambda t, b: sent.append((t, b)) or True, grace=0) == 0


def test_no_double_notification_while_the_app_is_polling(feed):
    sent = []
    feed.claim()  # the desktop shell's poll
    feed.push("Stand up", "Time to stretch")
    assert feed.deliver_to_os(lambda t, b: sent.append((t, b)) or True, grace=0) == 0 and sent == []
    assert len(feed.claim()) == 1


def test_polling_that_stopped_hands_over_to_the_os(feed, monkeypatch):
    sent = []
    feed.claim()
    feed.push("Stand up", "x")
    real = time.time()
    monkeypatch.setattr(feed.time, "time", lambda: real + feed.APP_POLL_WINDOW + 1)
    assert feed.deliver_to_os(lambda t, b: sent.append(t) or True, grace=0) == 1


def test_old_items_are_dropped_not_replayed(feed, monkeypatch):
    sent = []
    feed.push("Old", "x")
    real = time.time()
    monkeypatch.setattr(feed.time, "time", lambda: real + feed.MAX_AGE + 5)
    assert feed.deliver_to_os(lambda t, b: sent.append(t) or True, grace=0) == 0 and sent == []
    assert feed.claim() == []


def test_failed_send_is_retried(feed):
    feed.push("A", "b")
    assert feed.deliver_to_os(lambda t, b: False, grace=0) == 0
    assert feed.deliver_to_os(lambda t, b: True, grace=0) == 1


def test_notify_send_runs_with_a_clean_environment(tmp_path, monkeypatch):
    from agent import notifications

    log = tmp_path / "log"
    bindir = _fake_bin(tmp_path, "notify-send", f'echo "$@" > "{log}"\necho "LD=$LD_LIBRARY_PATH" >> "{log}"\n')
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent")
    monkeypatch.setenv("WAYLAND_DISPLAY", "w")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_x/lib")
    monkeypatch.setenv("APPDIR", "/tmp/.mount_x")
    assert notifications.notify_send("Hi", "there") is True
    text = log.read_text()
    assert "EchoSpeak" in text and "Hi" in text and "there" in text and "/tmp/.mount_x" not in text


def test_notify_send_missing_is_false_not_an_error(tmp_path, monkeypatch):
    from agent import notifications

    monkeypatch.setenv("PATH", str(tmp_path))
    assert notifications.notify_send("a", "b") is False


# ── 4. companion autostart ───────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def autostart_env(tmp_path, monkeypatch):
    from agent.companion import install

    cfg = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    monkeypatch.setenv("ECHOSPEAK_COMPANION_HOME", str(tmp_path / "home"))
    calls = []
    monkeypatch.setattr(install, "_systemctl", lambda *a: calls.append(a) or True)
    return install, cfg, calls


def test_turning_autostart_off_stops_it_now_and_at_login(autostart_env):
    install, cfg, calls = autostart_env
    install.set_autostart(True)
    entry = cfg / "autostart" / "echo-companion.desktop"
    assert entry.exists()
    calls.clear()
    out = install.set_autostart(False)
    assert not entry.exists() and out["enabled"] is False
    assert ("daemon-reload",) in calls
    assert ("stop", install.AUTOSTART_UNIT) in calls
    assert calls.index(("daemon-reload",)) < calls.index(("stop", install.AUTOSTART_UNIT))


def test_unit_name_is_the_generated_one():
    from agent.companion import install

    assert install.AUTOSTART_UNIT == "app-echo\\x2dcompanion@autostart.service"


def test_autostart_on_sets_restart_on_failure_and_off_removes_it(autostart_env):
    install, cfg, calls = autostart_env
    install.set_autostart(True)
    drop = cfg / "systemd" / "user" / (install.AUTOSTART_UNIT + ".d") / "echospeak-restart.conf"
    assert "Restart=on-failure" in drop.read_text() and "[Service]" in drop.read_text()
    install.set_autostart(False)
    assert not drop.exists()


def test_systemctl_failure_does_not_break_the_toggle(tmp_path, monkeypatch):
    from agent.companion import install

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("PATH", str(tmp_path))  # no systemctl at all
    assert install.set_autostart(False)["enabled"] is False


# ── 5. start Echo at login (the setting only) ────────────────────────────────────────────────────────────────
def test_start_backend_at_login_defaults_off_and_persists():
    from config import config

    assert config.start_backend_at_login is False
    assert config.to_public_dict()["start_backend_at_login"] is False


# ── 3. desktop entry ─────────────────────────────────────────────────────────────────────────────────────────
SCRIPT = REPO / "apps" / "desktop" / "scripts" / "install-desktop-entry.sh"


def _run_entry(tmp_path, version="11.18.15", extra=()):
    apps, icons = tmp_path / "apps", tmp_path / "icons"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home")}
    appimage = tmp_path / "EchoSpeak.AppImage"
    appimage.write_text("x")
    cmd = ["bash", str(SCRIPT), "--appimage", str(appimage), "--version", version,
           "--applications-dir", str(apps), "--icons-dir", str(icons), *extra]
    return subprocess.run(cmd, env=env, capture_output=True, text=True), apps / "echospeak.desktop", appimage


def test_desktop_entry_matches_the_window_class(tmp_path):
    r, entry, appimage = _run_entry(tmp_path)
    assert r.returncode == 0, r.stderr
    text = entry.read_text()
    assert "StartupWMClass=echospeak-desktop" in text
    assert f"Exec={appimage}\n" in text and "%U" not in text
    assert "11.18.15" in text and "EchoSpeak" in text


def test_desktop_entry_is_refreshed_on_every_install(tmp_path):
    r, entry, _ = _run_entry(tmp_path, "11.18.14")
    assert "11.18.14" in entry.read_text()
    entry.write_text("[Desktop Entry]\nStartupWMClass=EchoSpeak\nComment=old (11.15.0)\n")
    r, entry, _ = _run_entry(tmp_path, "11.18.15")
    text = entry.read_text()
    assert "StartupWMClass=echospeak-desktop" in text and "11.15.0" not in text and "11.18.15" in text


def test_template_matches_the_tauri_window_class():
    tpl = (REPO / "apps" / "desktop" / "linux" / "echospeak.desktop.in").read_text()
    assert "StartupWMClass=echospeak-desktop" in tpl


def test_an_open_web_page_shows_its_own_notifications(feed):
    sent = []
    feed.since(0)  # a browser tab's poll
    feed.push("Stand up", "x")
    assert feed.deliver_to_os(lambda t, b: sent.append(t) or True, grace=0) == 0 and not sent
