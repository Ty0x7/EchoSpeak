"""A sandboxed command can't reach this PC's services through their socket files, and names still resolve online.

Every socket these tests connect to is one they made. The PC's own services are only looked for, never contacted."""
from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import threading
import uuid
from pathlib import Path

import pytest

from agent.lean import linux_sandbox as sb

live = pytest.mark.skipif(not sb.available()[0], reason="bubblewrap can't create a sandbox on this machine")
CONNECT = "python3 -c \"import socket,sys; c=socket.socket(socket.AF_UNIX); c.settimeout(5); c.connect({address}); print(c.recv(99).decode())\""


@contextlib.contextmanager
def _service(address):
    """A harmless service: it greets whoever connects."""
    server = socket.socket(socket.AF_UNIX)
    server.bind(address)
    server.listen(4)

    def serve():
        with contextlib.suppress(OSError):
            while True:
                peer, _ = server.accept()
                peer.sendall(b"REACHED")
                peer.close()

    threading.Thread(target=serve, daemon=True).start()
    try:
        yield
    finally:
        server.close()


def _run(tmp_path: Path, script: str, *, writable=None, **more) -> subprocess.CompletedProcess:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    (tmp_path / "home").mkdir(exist_ok=True)
    argv = sb.wrap(["bash", "-c", script], cwd=project, writable=writable or [project], home=tmp_path / "home", **more)
    return subprocess.run(argv, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                          env=sb.sandbox_env(os.environ))


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    """A stand-in for /run in a short path (a socket path holds about 100 characters)."""
    folder = Path(f"/var/tmp/es-run-{uuid.uuid4().hex[:8]}")
    folder.mkdir()
    monkeypatch.setattr(sb, "RUN_DIR", folder, raising=False)
    monkeypatch.setattr(sb, "RUN_KEEP", ("media",), raising=False)
    yield folder
    subprocess.run(["rm", "-r", str(folder)], check=False)


@live
@pytest.mark.parametrize("network", [False, True])
def test_live_no_service_socket_of_this_pc_is_in_the_sandbox(tmp_path, network):
    result = _run(tmp_path, "find /run /tmp -type s 2>/dev/null; echo done", network=network)
    assert result.stdout.split() == ["done"], result.stdout


@live
@pytest.mark.parametrize("network", [False, True])
def test_live_a_service_in_the_run_folder_is_out_of_reach(tmp_path, run_dir, network):
    address = str(run_dir / "service.sock")
    with _service(address):
        with socket.socket(socket.AF_UNIX) as probe:  # the service does answer outside the sandbox
            probe.connect(address)
            assert probe.recv(99) == b"REACHED"
        result = _run(tmp_path, CONNECT.format(address=f"'{address}'"), network=network)
    assert "REACHED" not in result.stdout and "FileNotFoundError" in result.stderr


@live
def test_live_an_abstract_socket_is_out_of_reach_without_network(tmp_path):
    name = "es-test-" + uuid.uuid4().hex
    with _service("\0" + name):
        result = _run(tmp_path, CONNECT.format(address=f"'\\\\0{name}'"))
    assert "REACHED" not in result.stdout and "ConnectionRefusedError" in result.stderr


@live
def test_live_a_socket_the_command_makes_itself_works(tmp_path):
    script = ("import socket,threading; s=socket.socket(socket.AF_UNIX); s.bind('/tmp/own.sock'); s.listen(1); "
              "c=socket.socket(socket.AF_UNIX); c.connect('/tmp/own.sock'); s.accept()[0].sendall(b'own'); print(c.recv(9).decode())")
    assert _run(tmp_path, f'python3 -c "{script}"').stdout.strip() == "own"


@live
@pytest.mark.parametrize("chain", ["direct", "two links", "relative"])
@pytest.mark.parametrize("network", [False, True])
def test_live_name_servers_stay_readable_when_their_file_is_in_the_run_folder(tmp_path, run_dir, monkeypatch, chain, network):
    real = run_dir / "resolver" / "stub.conf"
    real.parent.mkdir()
    real.write_text("nameserver 127.0.0.53\n")
    (run_dir / "resolver" / "service.sock").write_text("not for the sandbox")
    link = tmp_path / "resolv.conf"
    if chain == "two links":
        (run_dir / "resolv.conf").symlink_to("resolver/stub.conf")
        link.symlink_to(run_dir / "resolv.conf")
    else:
        link.symlink_to(os.path.relpath(real, tmp_path) if chain == "relative" else real)
    monkeypatch.setattr(sb, "RESOLV_CONF", link, raising=False)
    result = _run(tmp_path, f"cat {link}; ls {run_dir}/resolver", network=network)
    assert "nameserver 127.0.0.53" in result.stdout and "service.sock" not in result.stdout, result.stderr


@live
def test_live_this_pcs_own_name_servers_stay_readable(tmp_path):
    if not Path("/etc/resolv.conf").is_file():
        pytest.skip("no /etc/resolv.conf here")
    assert _run(tmp_path, "cat /etc/resolv.conf", network=True).stdout == Path("/etc/resolv.conf").read_text()


@pytest.mark.parametrize("kind", ["missing", "a plain file", "dangling"])
def test_name_servers_outside_the_run_folder_need_nothing(tmp_path, run_dir, monkeypatch, kind):
    link = tmp_path / "resolv.conf"
    if kind == "a plain file":
        link.write_text("nameserver 192.0.2.1\n")
    elif kind == "dangling":
        link.symlink_to(run_dir / "gone.conf")
    monkeypatch.setattr(sb, "RESOLV_CONF", link, raising=False)
    argv = sb.wrap(["true"], cwd=tmp_path, writable=[tmp_path], home=tmp_path)
    assert not any("conf" in part for part in argv)


@live
def test_live_a_usb_drive_stays_readable_and_a_project_on_it_writable(tmp_path, run_dir):
    drive = run_dir / "media" / "me" / "USB"
    project = drive / "project"
    project.mkdir(parents=True)
    (drive / "photo.txt").write_text("photo")
    result = _run(tmp_path, f"cat {drive}/photo.txt; echo ok > {project}/made.txt; echo x > {drive}/no.txt", writable=[project])
    assert "photo" in result.stdout and (project / "made.txt").read_text() == "ok\n" and not (drive / "no.txt").exists()


@live
def test_live_the_whole_computer_as_workspace_still_hides_the_run_folder(tmp_path):
    result = _run(tmp_path, "find /run /tmp -type s 2>/dev/null; ls /proc | grep -c '^[0-9]'", writable=[Path("/")])
    assert result.returncode == 0 and int(result.stdout) < 10, result.stdout + result.stderr


@live
def test_live_git_npm_and_pip_start_in_the_sandbox(tmp_path):
    script = ("git init -q . && git -c user.name=a -c user.email=a@b commit -q --allow-empty -m first && git log --oneline | wc -l; "
              "python3 -m venv --without-pip .venv && .venv/bin/python -c 'print(2)'; "
              "if command -v npm >/dev/null; then npm --version >/dev/null && echo 3; else echo 3; fi")
    result = _run(tmp_path, script)
    assert result.stdout.split() == ["1", "2", "3"], result.stderr
