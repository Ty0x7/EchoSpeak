"""Linux wiring (11.18.15): screen capture on Wayland, reminders with the app closed, companion autostart
and the desktop entry. Everything uses temp dirs and fakes: no real grim,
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


def test_notify_send_runs_with_a_clean_environment(tmp_path, monkeypatch, host_calls):
    from agent import host_exec, notifications

    bindir = _fake_bin(tmp_path, "notify-send", "exit 0\n")  # found on PATH, never executed: the runner is faked
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("WAYLAND_DISPLAY", "w")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_x/lib")
    monkeypatch.setenv("APPDIR", "/tmp/.mount_x")
    seen = {}
    host_exec.set_runner(lambda argv, **kw: seen.update(argv=argv, env=kw["env"]) or subprocess.CompletedProcess(argv, 0, b"", b""))
    assert notifications.notify_send("Hi", "there") is True
    assert seen["argv"][-3:] == ["--", "Hi", "there"] and seen["argv"][0].endswith("notify-send")
    assert "APPDIR" not in seen["env"] and "/tmp/.mount_x" not in seen["env"].get("LD_LIBRARY_PATH", "")


def test_notify_send_missing_is_false_not_an_error(tmp_path, monkeypatch):
    from agent import notifications

    monkeypatch.setenv("PATH", str(tmp_path))
    assert notifications.notify_send("a", "b") is False


# ── 4. companion autostart ───────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def autostart_env(tmp_path, monkeypatch, host_calls):
    from agent.companion import install

    cfg = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    monkeypatch.setenv("ECHOSPEAK_COMPANION_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(install.shutil, "which", lambda name, **kw: "/usr/bin/" + name)
    calls = []

    class Calls(list):
        pass

    def view():
        return [tuple(c[2:]) for c in host_calls if c[:2] == ["/usr/bin/systemctl", "--user"]]

    return install, cfg, type("V", (), {"clear": staticmethod(lambda: host_calls.clear()),
                                         "index": staticmethod(lambda x: view().index(x)),
                                         "__contains__": lambda self, x: x in view()})()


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


# ── H1: no test can reach a real host command ───────────────────────────────────────────────────────────────
def test_tests_never_reach_the_real_systemctl_or_notify_send(host_calls):
    from agent import host_exec

    assert host_exec.current_runner() is not host_exec.real_run  # the autouse recorder is in place
    with pytest.raises(host_exec.HostCommandBlocked):
        host_exec.real_run(["systemctl", "--user", "stop", "anything"])
    with pytest.raises(host_exec.HostCommandBlocked):
        host_exec.real_run(["notify-send", "x"])


def test_the_existing_autostart_test_path_is_faked(tmp_path, monkeypatch, host_calls):
    """What tests/test_companion_observe.py::test_autostart_entry_points_at_the_launcher does, without its own fake."""
    from agent.companion import install

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("ECHOSPEAK_COMPANION_HOME", str(tmp_path / "h"))
    install.set_autostart(True)
    install.set_autostart(False)
    assert any(c[-2:] == ["stop", install.AUTOSTART_UNIT] for c in host_calls)  # recorded, not run


def test_a_preset_restart_goes_through_the_same_door(tmp_path, monkeypatch, host_calls):
    from agent import preset_windows

    preset = tmp_path / "p.ini"
    preset.write_text("[Qwen4-35B-A3B]\nctx-size = 32768\n")
    monkeypatch.setitem(preset_windows.PRESETS, "Qwen4-35B-A3B", {"file": str(preset), "unit": "test.service"})
    preset_windows.apply("Qwen4-35B-A3B", 16384)  # no run= given: the default must be the guarded runner
    assert host_calls == [["systemctl", "--user", "restart", "test.service"]]


# ── M1: one side owns each reminder ──────────────────────────────────────────────────────────────────────────
def test_hidden_tab_at_60s_cannot_double_a_reminder_the_os_showed(feed):
    shown = []
    item = feed.push("Stand up", "x")
    assert feed.deliver_to_os(lambda t, b: shown.append(t) or True, grace=0) == 1   # OS at once
    assert feed.web_claim([item["seq"]]) == []                                       # the tab polls 60 s later: nothing to show
    assert shown == ["Stand up"]


def test_tab_that_claims_first_owns_it_and_the_os_skips(feed):
    shown = []
    item = feed.push("Stand up", "x")
    assert feed.web_claim([item["seq"]]) == [item["seq"]]
    assert feed.deliver_to_os(lambda t, b: shown.append(t) or True, grace=0) == 0 and shown == []
    assert feed.since(0)["items"][0]["shown_by"] == "web"
    assert feed.web_claim([item["seq"]]) == []                                       # a second claim wins nothing


@pytest.mark.parametrize("take", ["web", "app"])
def test_a_claim_during_the_os_send_does_not_show_it_twice(feed, take):
    first, second = feed.push("one", "x"), feed.push("two", "x")
    won, sent = [], []

    def claim():
        return feed.web_claim([first["seq"], second["seq"]]) if take == "web" else [i["seq"] for i in feed.claim()]

    def send(title, body):  # the page or the app asks while the first notification is on its way
        sent.append(title)
        won.extend(claim())
        return True

    feed.deliver_to_os(send, grace=0)
    assert sent == ["one"] and won == [second["seq"]]  # each reminder has exactly one owner
    assert [i["shown_by"] for i in feed.since(0)["items"]] == ["os", take]


@pytest.mark.parametrize("fails", ["false", "raises"])
def test_a_failed_send_gives_the_reminder_back(feed, fails):
    item = feed.push("one", "x")

    def send(title, body):
        if fails == "raises":
            raise OSError("no bus")
        return False

    assert feed.deliver_to_os(send, grace=0) == 0
    assert feed.since(0)["items"][0]["shown_by"] == ""
    assert feed.web_claim([item["seq"]]) == [item["seq"]]  # a page can still show it


def test_no_permission_tab_never_claims_so_the_os_shows_it(feed):
    shown = []
    feed.push("Stand up", "x")
    feed.since(0)  # the tab polls, but without permission it never calls web_claim
    assert feed.deliver_to_os(lambda t, b: shown.append(t) or True, grace=0) == 1


def test_the_app_owns_what_it_claims(feed):
    item = feed.push("a", "b")
    feed.claim()
    assert feed.web_claim([item["seq"]]) == [] and feed.since(0)["items"][0]["shown_by"] == "app"


def test_os_shown_items_say_so(feed):
    feed.push("a", "b")
    feed.deliver_to_os(lambda t, b: True, grace=0)
    assert feed.since(0)["items"][0]["shown_by"] == "os"


def test_web_claim_route(feed):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routes import lean

    app = FastAPI()
    app.include_router(lean.router)
    item = feed.push("a", "b")
    r = TestClient(app).post("/lean/notifications/web-claim", json={"seqs": [item["seq"], 999]})
    assert r.status_code == 200 and r.json() == {"seqs": [item["seq"]]}


# ── LOW ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_failed_notify_send_backs_off(feed, monkeypatch):
    calls = []
    feed.push("A", "b")
    t = [time.time()]
    monkeypatch.setattr(feed.time, "time", lambda: t[0])
    send = lambda a, b: calls.append(1) or False
    feed.deliver_to_os(send, grace=0)
    feed.deliver_to_os(send, grace=0)            # same instant: not retried
    t[0] += 2
    feed.deliver_to_os(send, grace=0)
    assert len(calls) == 1
    t[0] += feed.RETRY_FIRST + 1
    feed.deliver_to_os(send, grace=0)
    assert len(calls) == 2
    t[0] += feed.RETRY_FIRST + 1                 # the second wait is longer than the first
    feed.deliver_to_os(send, grace=0)
    assert len(calls) == 2


def test_delivery_thread_does_not_start_under_testing():
    from api import server

    assert server.os_delivery_wanted() is False  # ECHOSPEAK_TESTING is set by conftest


def test_desktop_entry_exec_is_escaped_and_the_path_kept(tmp_path):
    odd = tmp_path / 'My Apps' / 'a&b|c$d"e%f.AppImage'
    odd.parent.mkdir()
    odd.write_text("x")
    link = tmp_path / "EchoSpeak.AppImage"
    link.symlink_to(odd)
    apps = tmp_path / "apps"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home")}
    for target in (odd, link):
        r = subprocess.run(["bash", str(SCRIPT), "--appimage", str(target), "--version", "1.2.3",
                            "--applications-dir", str(apps), "--icons-dir", str(tmp_path / "i")],
                           env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        line = [l for l in (apps / "echospeak.desktop").read_text().splitlines() if l.startswith("Exec=")][0][5:]
        assert _exec_argv(line) == [str(target)]  # the path as given: the symlink is not resolved


def _exec_argv(value):
    """The Desktop Entry spec read backwards: string escapes (\\\\ -> \\), then quoted arguments, then %% -> %."""
    value = value.replace("\\\\", "\\")
    out, arg, quoted, i = [], "", False, 0
    while i < len(value):
        c = value[i]
        if quoted and c == "\\":
            i += 1
            arg += value[i]
        elif c == '"':
            quoted = not quoted
        elif c == " " and not quoted:
            out.append(arg)
            arg = ""
        else:
            arg += c
        i += 1
    out.append(arg)
    return [a.replace("%%", "%") for a in out]


@pytest.mark.parametrize("name, version", [("a\nHidden=true.AppImage", "1.2.3"), ("a.AppImage", "1.2.3\nExec=/bin/other"),
                                           ("a\rb.AppImage", "1.2.3"), ("a.AppImage", "1.2\t3")])
def test_desktop_entry_refuses_control_characters(tmp_path, name, version):
    """A line break in the path or the version would add lines of its own to the menu entry."""
    appimage = tmp_path / name
    appimage.write_text("x")
    apps = tmp_path / "apps"
    r = subprocess.run(["bash", str(SCRIPT), "--appimage", str(appimage), "--version", version,
                        "--applications-dir", str(apps), "--icons-dir", str(tmp_path / "i")],
                       env={"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home")}, capture_output=True, text=True)
    assert r.returncode == 2 and "control characters" in r.stderr
    assert not (apps / "echospeak.desktop").exists()


def test_desktop_entry_script_refuses_the_real_folders_under_testing(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home"), "ECHOSPEAK_TESTING": "1"}
    appimage = tmp_path / "x.AppImage"
    appimage.write_text("x")
    r = subprocess.run(["bash", str(SCRIPT), "--appimage", str(appimage), "--version", "1"], env=env,
                       capture_output=True, text=True)
    assert r.returncode != 0 and not (tmp_path / "home").exists()
