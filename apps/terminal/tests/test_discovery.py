import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from echospeak_cli import backend, discovery


def _endpoint(directory, **over):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = {"schema": 1, "pid": os.getpid(), "host": "127.0.0.1", "port": 9123, "auth_key": "filekey",
            "auth_required": True, "version": "9.9.9"}
    data.update(over)
    path = directory / "endpoint.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh)
    return path


def test_flag_beats_env_beats_file(tmp_path):
    rt = tmp_path / "rt"
    _endpoint(rt)
    env = {"ECHOSPEAK_RUNTIME_DIR": str(rt), "ECHOSPEAK_URL": "http://127.0.0.1:7000", "ECHOSPEAK_KEY": "envkey"}
    e = discovery.discover("http://localhost:6000", "flagkey", env=env)
    assert (e.url, e.key, e.source) == ("http://localhost:6000", "flagkey", "flag")
    e = discovery.discover(env=env)
    assert (e.url, e.key, e.source) == ("http://127.0.0.1:7000", "envkey", "env")
    env.pop("ECHOSPEAK_URL")
    e = discovery.discover(env=env)
    assert (e.url, e.key, e.source, e.version) == ("http://127.0.0.1:9123", "filekey", "endpoint-file", "9.9.9")
    # An explicit --key overrides the file's key.
    assert discovery.discover(key="flagkey", env=env).key == "flagkey"


def test_default_when_nothing_found(tmp_path):
    e = discovery.discover(env={"ECHOSPEAK_RUNTIME_DIR": str(tmp_path / "none")})
    assert (e.url, e.key, e.source) == (discovery.DEFAULT_URL, "", "default")


def test_runtime_dir_order_matches_backend(tmp_path):
    env = {"XDG_RUNTIME_DIR": "/run/user/1", "ECHOSPEAK_DATA_DIR": str(tmp_path)}
    assert discovery.runtime_dirs(env) == [discovery.Path("/run/user/1/echospeak"), tmp_path / "runtime"]
    assert discovery.data_dir({"XDG_DATA_HOME": "/x"}) == discovery.Path("/x/ai.echospeak.desktop/runtime")


def test_unsafe_or_stale_files_are_ignored(tmp_path):
    rt = tmp_path / "rt"
    env = {"ECHOSPEAK_RUNTIME_DIR": str(rt)}
    path = _endpoint(rt)
    os.chmod(path, 0o644)
    assert discovery.discover(env=env).source == "default"
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    path.unlink()
    _endpoint(rt, pid=dead.pid)
    assert discovery.discover(env=env).source == "default"
    path.unlink()
    target = _endpoint(tmp_path / "other")
    path.symlink_to(target)
    assert discovery.discover(env=env).source == "default"


def test_wildcard_host_maps_to_loopback(tmp_path):
    _endpoint(tmp_path / "rt", host="0.0.0.0")
    assert discovery.discover(env={"ECHOSPEAK_RUNTIME_DIR": str(tmp_path / "rt")}).url == "http://127.0.0.1:9123"


def test_plain_http_to_remote_host_is_refused():
    with pytest.raises(discovery.DiscoveryError):
        discovery.discover("http://192.168.1.4:8000", env={})
    with pytest.raises(discovery.DiscoveryError):
        discovery.discover(env={"ECHOSPEAK_URL": "http://example.com"})
    assert discovery.discover("http://192.168.1.4:8000", env={}, insecure_remote=True).url == "http://192.168.1.4:8000"
    assert discovery.discover("https://example.com", env={}).url == "https://example.com"
    assert discovery.discover("http://[::1]:8000", env={}).source == "flag"


def test_serve_env_mirrors_desktop_launcher(tmp_path):
    env = discovery.serve_env(8123, "k" * 10, env={"ECHOSPEAK_DATA_DIR": str(tmp_path / "d"), "ECHOSPEAK_KEY": "x",
                                                    "ECHOSPEAK_URL": "http://h"})
    assert env["API_AUTH_ENABLED"] == "true" and env["API_AUTH_LOCALHOST_BYPASS"] == "false"
    assert env["API_HOST"] == "127.0.0.1" and env["API_PORT"] == "8123" and env["API_AUTH_KEY"] == "k" * 10
    assert "ECHOSPEAK_KEY" not in env and "ECHOSPEAK_URL" not in env
    assert oct((tmp_path / "d").stat().st_mode & 0o777) == "0o700"


def test_a_lab_backends_endpoint_never_captures_the_owners_terminal(tmp_path):
    """#213: the shared file names a backend for another data folder; the terminal must skip it."""
    owner = tmp_path / "share" / "ai.echospeak.desktop" / "runtime"
    owner.mkdir(parents=True)
    xdg = tmp_path / "xdg"
    _endpoint(xdg / "echospeak", port=39321, data_dir=str(tmp_path / "lab-data"), auth_key="labkey")
    env = {"XDG_RUNTIME_DIR": str(xdg), "XDG_DATA_HOME": str(tmp_path / "share"), "HOME": str(tmp_path)}
    assert discovery.find_endpoint(env) is None
    assert discovery.discover(env=env).source == "default"
    # the owner's own endpoint, in the owner's folder's runtime dir, is found
    _endpoint(owner / "runtime", port=39117, data_dir=str(owner))
    found = discovery.find_endpoint(env)
    assert found["port"] == 39117
    # and a lab terminal pointed at the lab folder finds the lab backend, not the owner's
    (xdg / "echospeak" / "endpoint.json").unlink()  # the pre-fix stray file; fixed backends never write it
    lab_env = {**env, "ECHOSPEAK_DATA_DIR": str(tmp_path / "lab-data")}
    _endpoint(tmp_path / "lab-data" / "runtime", port=39400, data_dir=str(tmp_path / "lab-data"))
    assert discovery.find_endpoint(lab_env)["port"] == 39400


def test_files_without_a_data_folder_are_still_accepted(tmp_path):
    _endpoint(tmp_path / "rt")
    assert discovery.find_endpoint({"ECHOSPEAK_RUNTIME_DIR": str(tmp_path / "rt")})["port"] == 9123


# ── a backend that has exited but whose terminal is still open ─────
def _zombie(code="pass"):
    """A child that has exited and that nobody has collected yet (its parent, this test, is still running)."""
    child = subprocess.Popen([sys.executable, "-c", code])
    _until(lambda: Path(f"/proc/{child.pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z")
    return child


def _until(done, seconds=10.0):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "did not happen in time"
        time.sleep(0.02)


def _gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


needs_proc = pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")


@needs_proc
def test_an_exited_backend_is_not_running_while_its_terminal_stays_open(tmp_path):
    child = _zombie()
    try:
        env = {"ECHOSPEAK_RUNTIME_DIR": str(tmp_path / "rt"), "ECHOSPEAK_DATA_DIR": str(tmp_path / "data")}
        _endpoint(tmp_path / "rt", pid=child.pid)
        assert not discovery._pid_alive(child.pid)
        assert discovery.find_endpoint(env) is None and not backend.status(env).running
        assert discovery.discover(env=env).source == "default"           # so the next command starts a new one
    finally:
        child.wait()


@needs_proc
def test_stop_returns_as_soon_as_the_backend_has_exited(tmp_path):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        env = {"ECHOSPEAK_RUNTIME_DIR": str(tmp_path / "rt"), "ECHOSPEAK_DATA_DIR": str(tmp_path / "data")}
        _endpoint(tmp_path / "rt", pid=child.pid)
        assert backend.stop(env, any_backend=True, wait=3.0) == f"backend pid {child.pid} stopped"
    finally:
        child.kill()
        child.wait()


def test_a_running_process_is_alive_whoever_owns_it():
    assert discovery._pid_alive(os.getpid())
    assert discovery._pid_alive(1)                                        # another user's process
    assert not discovery._pid_alive(0)


def test_the_terminal_that_started_the_backend_collects_it_when_it_exits(tmp_path, monkeypatch):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "app.py").write_text("import time; time.sleep(60)")
    env = {**os.environ, "ECHOSPEAK_RUNTIME_DIR": str(tmp_path / "rt"), "ECHOSPEAK_DATA_DIR": str(tmp_path / "data"),
           "ECHOSPEAK_BACKEND_DIR": str(tmp_path / "app"), "ECHOSPEAK_BACKEND_PYTHON": sys.executable}
    env.pop("ECHOSPEAK_LOGS_DIR", None)
    monkeypatch.setattr(backend, "_ready", lambda _client: True)
    started = backend.start_detached(env)
    try:
        assert not _gone(started.pid)
        os.kill(started.pid, signal.SIGKILL)
        _until(lambda: _gone(started.pid))
    finally:
        if not _gone(started.pid):
            os.kill(started.pid, signal.SIGKILL)


def test_a_backend_that_fails_to_start_still_reports_its_exit_code(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "app.py").write_text("import sys; print('no such setting'); sys.exit(3)")
    env = {**os.environ, "ECHOSPEAK_RUNTIME_DIR": str(tmp_path / "rt"), "ECHOSPEAK_DATA_DIR": str(tmp_path / "data"),
           "ECHOSPEAK_BACKEND_DIR": str(tmp_path / "app"), "ECHOSPEAK_BACKEND_PYTHON": sys.executable}
    env.pop("ECHOSPEAK_LOGS_DIR", None)
    with pytest.raises(backend.BackendError, match="exited with code 3") as failed:
        backend.start_detached(env, wait=20)
    assert "no such setting" in str(failed.value)
