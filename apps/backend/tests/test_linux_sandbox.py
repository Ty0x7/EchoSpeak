"""The Linux terminal sandbox (bubblewrap): mount order, hidden credentials, and live confinement."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agent.lean import linux_sandbox as sb


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519").write_text("PRIVATE KEY", encoding="utf-8")
    (home / ".netrc").write_text("machine x password y", encoding="utf-8")
    (home / "notes.txt").write_text("hello", encoding="utf-8")
    return home


def _mounts(args: list[str]) -> list[tuple[str, str]]:
    out, i = [], 0
    while i < len(args):
        if args[i] in {"--bind", "--ro-bind"}:
            out.append((args[i], args[i + 2]))
            i += 3
        elif args[i] == "--tmpfs":
            out.append(("--tmpfs", args[i + 1]))
            i += 2
        else:
            i += 1
    return out


def test_credentials_stay_hidden_when_the_workspace_is_the_home_folder(tmp_path):
    home = _home(tmp_path)
    mounts = _mounts(sb.wrap(["true"], cwd=home, writable=[home], home=home))
    assert mounts.index(("--bind", str(home))) < mounts.index(("--tmpfs", str(home / ".ssh")))
    assert ("--ro-bind", str(home / ".netrc")) in mounts  # /dev/null over the file


def test_a_workspace_inside_a_hidden_folder_stays_usable(tmp_path):
    home = _home(tmp_path)
    data = tmp_path / "data"
    project = data / "projects" / "demo"
    project.mkdir(parents=True)
    mounts = _mounts(sb.wrap(["true"], cwd=project, writable=[project], hidden=[data], home=home))
    assert mounts.index(("--tmpfs", str(data))) < len(mounts) - 1 - mounts[::-1].index(("--bind", str(project)))


def test_network_is_off_unless_allowed(tmp_path):
    assert "--unshare-net" in sb.wrap(["true"], cwd=tmp_path, writable=[tmp_path], home=tmp_path)
    assert "--unshare-net" not in sb.wrap(["true"], cwd=tmp_path, writable=[tmp_path], network=True, home=tmp_path)


def test_a_chat_network_is_joined_never_this_pcs(tmp_path):
    home = _home(tmp_path)
    joined = sb.wrap(["true"], cwd=tmp_path, writable=[tmp_path], home=home, netns=(41, 42))
    assert joined[1:4] == ["--user=/proc/self/fd/41", "--net=/proc/self/fd/42", "--preserve-credentials"]
    assert joined[joined.index("sh") + 1] == (sb.bwrap_path() or "bwrap")  # after closing 41 and 42
    assert joined[joined.index("--uid") + 1] == str(os.getuid())  # you, not uid 0 of the holder's namespace
    assert "--unshare-net" not in joined
    allowed = sb.wrap(["true"], cwd=tmp_path, writable=[tmp_path], home=home, network=True, netns=(41, 42))
    assert not any("/proc/self/fd/" in a for a in allowed)  # network=true runs as before


def test_socket_variables_are_dropped():
    env = sb.sandbox_env({"PATH": "/usr/bin", "SSH_AUTH_SOCK": "/run/user/1/ssh", "DBUS_SESSION_BUS_ADDRESS": "x"})
    assert env == {"PATH": "/usr/bin"}


live = pytest.mark.skipif(not sb.available()[0], reason="bubblewrap can't create a sandbox on this machine")


class _TestDeadline(BaseException):
    """Not an Exception (nor OSError, as TimeoutError is): `except OSError` or `except Exception` can't swallow it."""


_DEADLINE = float(os.environ.get("ECHOSPEAK_TEST_DEADLINE", "60"))


@pytest.fixture(autouse=True)
def _deadline_and_cleanup(request):
    """A hang fails this test after _DEADLINE s instead of stalling the suite (#414 hung the sealed full suite), and
    whatever a test started in the sandbox ends with it: servers, chat networks and their forwarders.

    Review r4: the timeout raised TimeoutError, an OSError, so code catching OSError swallowed it and the test passed.
    Now it raises a BaseException, re-arms itself so a second hang is bounded too, and teardown fails the test
    whenever the deadline fired, caught or not."""
    import signal
    import threading

    armed = threading.current_thread() is threading.main_thread()
    fired: list[int] = []

    def expire(signum, frame):
        fired.append(1)
        if len(fired) >= 3:  # review r5 (L2): a catch-all retry loop would never end; end the run instead
            import faulthandler
            import sys

            capture = request.config.pluginmanager.getplugin("capturemanager")
            if capture is not None:
                capture.suspend_global_capture(in_=False)  # so the reason reaches the run's log, not the capture
            sys.stderr.write(f"\ntest hit its {_DEADLINE:g} s deadline 3 times; ending the run\n")
            faulthandler.dump_traceback(all_threads=True)
            sys.stderr.flush()
            os._exit(70)
        signal.setitimer(signal.ITIMER_REAL, min(_DEADLINE, 10.0))  # still bounded if this one is swallowed too
        raise _TestDeadline(f"test hit its {_DEADLINE:g} s deadline")

    if armed:
        previous = signal.signal(signal.SIGALRM, expire)
        signal.setitimer(signal.ITIMER_REAL, _DEADLINE)
    try:
        yield
    finally:
        if armed:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
        try:
            from agent.lean import terminal

            holders = [held["popen"] for held in terminal._NETWORKS.values()]
            terminal.stop_servers()
            terminal.stop_all_processes()
            for popen in holders:  # exact pids only: the holders this test made
                if popen.poll() is None:
                    popen.kill()
        finally:  # review r5 (L3): a cleanup error doesn't hide the deadline
            if fired:
                pytest.fail(f"test hit its {_DEADLINE:g} s deadline ({len(fired)} time(s)), even if it caught the "
                            "timeout")


def _run(tmp_path: Path, script: str, *, network: bool = False) -> subprocess.CompletedProcess:
    home = _home(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    args = sb.wrap(["bash", "-c", script], cwd=project, writable=[project], network=network, home=home)
    return subprocess.run(args, capture_output=True, text=True, timeout=30,
                          env=sb.sandbox_env({**os.environ, "HOME": str(home)}))


@live
def test_live_writes_land_only_in_the_workspace(tmp_path):
    result = _run(tmp_path, 'echo ok > out.txt; echo x > "$HOME/escape.txt"; echo x > /etc/escape; cat out.txt')
    assert "ok" in result.stdout
    assert (tmp_path / "project" / "out.txt").read_text().strip() == "ok"
    assert not (tmp_path / "home" / "escape.txt").exists()
    assert "Read-only file system" in result.stderr


@live
def test_live_credentials_are_hidden_but_other_home_files_are_readable(tmp_path):
    result = _run(tmp_path, 'ls -A "$HOME/.ssh" | wc -l; cat "$HOME/.netrc"; cat "$HOME/notes.txt"')
    assert result.stdout.split() == ["0", "hello"]
    assert "password" not in result.stdout  # the file is masked: reading it fails ("Permission denied")


@live
def test_live_no_network_and_no_view_of_other_processes(tmp_path):
    result = _run(tmp_path, "cat /proc/net/dev | grep -c ':' ; ls /proc | grep -c '^[0-9]'")
    interfaces, processes = (int(x) for x in result.stdout.split())
    assert interfaces == 1  # loopback only
    assert processes < 10


@live
def test_live_no_new_privileges(tmp_path):
    result = _run(tmp_path, "grep NoNewPrivs /proc/self/status")
    assert result.stdout.split()[-1] == "1"


# ── Terminal wiring: where commands run, approvals, and no silent unconfined fallback ──

from agent.lean import terminal as term  # noqa: E402


def _mode(monkeypatch, configured: str, *, bwrap: bool, docker: bool = False) -> None:
    monkeypatch.setattr(term.config, "terminal_execution_mode", configured, raising=False)
    monkeypatch.setattr(term, "bwrap_available", lambda: bwrap)
    monkeypatch.setattr(term, "docker_available", lambda max_age=30.0: docker)


def test_auto_prefers_bwrap_on_linux_then_docker_then_host(monkeypatch):
    _mode(monkeypatch, "auto", bwrap=True, docker=True)
    assert term.resolved_mode() == "bwrap"
    _mode(monkeypatch, "auto", bwrap=False, docker=True)
    assert term.resolved_mode() == "docker"
    _mode(monkeypatch, "auto", bwrap=False, docker=False)
    assert term.resolved_mode() == "host"


def test_sandboxed_commands_ask_only_when_they_leave_the_sandbox(monkeypatch):
    _mode(monkeypatch, "auto", bwrap=True)
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    assert term.approval_for({"command": "pytest -q"}) == (False, "")
    assert term.approval_for({"command": "pip install x", "network": True})[0]
    assert term.approval_for({"command": "ls", "where": "host"})[0]
    assert term.approval_for({"command": "rm -rf build"})[0]  # still your real files


def test_explicit_bwrap_mode_refuses_instead_of_running_unconfined(monkeypatch, tmp_path):
    _mode(monkeypatch, "bwrap", bwrap=False)
    monkeypatch.setattr(sb, "available", lambda max_age=300.0: (False, "user namespaces are disabled"))
    launched = []
    monkeypatch.setattr(term, "_host_launch", lambda *a, **k: launched.append(a))
    t = term.Terminal(str(tmp_path))
    monkeypatch.setattr(t, "_cwd", lambda raw: (tmp_path, ""))
    out = t.run({"command": "echo hi"})
    assert "Linux sandbox can't start" in out and not launched


def test_evaluation_terminal_refuses_a_host_request_even_after_approval(monkeypatch, tmp_path):
    _mode(monkeypatch, "bwrap", bwrap=True)
    monkeypatch.setenv("ECHOSPEAK_TERMINAL_REQUIRE_SANDBOX", "1")
    launched = []
    terminal = term.Terminal(str(tmp_path))
    monkeypatch.setattr(terminal, "_cwd", lambda raw: (tmp_path, ""))
    monkeypatch.setattr(terminal, "_launch", lambda *a, **k: launched.append(a))

    out = terminal.run({"command": "printf harmless", "where": "host"})
    assert "requires the Linux sandbox" in out
    assert not launched


@live
def test_live_terminal_run_is_confined(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    _mode(monkeypatch, "auto", bwrap=True)
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    monkeypatch.setattr(term, "workspace_roots", lambda root="": [project])
    t = term.Terminal(str(project))
    monkeypatch.setattr(t, "_cwd", lambda raw: (project, ""))
    outside = Path.home() / f".echospeak-sandbox-probe-{os.getpid()}"
    out = t.run({"command": f"echo inside > made.txt; echo x > {outside}; cat made.txt"})
    assert (project / "made.txt").read_text().strip() == "inside"
    assert not outside.exists()
    assert "Read-only file system" in out


# ── A server started in one call answers the next one (owner's zombie session, 16 December 2026) ──

_FETCH = """python3 - <<'PY'
import time, urllib.request
for _ in range(60):
    try:
        print("status", urllib.request.urlopen("http://127.0.0.1:{port}/", timeout=1).status)
        break
    except OSError:
        time.sleep(0.1)
else:
    print("refused")
PY"""


def _sandbox_terminal(monkeypatch, tmp_path: Path) -> "term.Terminal":
    project = tmp_path / "project"
    project.mkdir()
    _mode(monkeypatch, "bwrap", bwrap=True)
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    monkeypatch.setattr(term, "workspace_roots", lambda root="": [project])
    t = term.Terminal(str(project))
    monkeypatch.setattr(t, "_cwd", lambda raw: (project, ""))
    monkeypatch.setattr(term, "_owner", lambda: (None, "chat-live"))  # commands of one chat
    return t


@live
def test_live_a_server_from_one_call_answers_the_next_call(monkeypatch, tmp_path):
    t = _sandbox_terminal(monkeypatch, tmp_path)
    port = 40000 + os.getpid() % 20000
    try:
        started = t.process_start({"command": f"exec python3 -m http.server {port} --bind 127.0.0.1", "wait_seconds": 2})
        assert "started in the background" in started and "Your browser can open it at" in started
        assert "status 200" in t.run({"command": _FETCH.format(port=port), "timeout": 30})
    finally:
        term.stop_all_processes()


@live
def test_live_the_sandbox_still_cannot_reach_this_pcs_ports(monkeypatch, tmp_path):
    import http.server
    import threading

    t = _sandbox_terminal(monkeypatch, tmp_path)
    server = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        t.process_start({"command": "exec sleep 30", "wait_seconds": 1})  # the session's network now exists
        assert "refused" in t.run({"command": _FETCH.format(port=server.server_address[1]), "timeout": 30})
    finally:
        server.shutdown()
        term.stop_all_processes()


# ── Security review of #414: join by held namespace files, never by pid; no session, no sharing ──

def test_a_command_joins_the_chat_network_by_held_files_not_by_pid(monkeypatch, tmp_path):
    t = _sandbox_terminal(monkeypatch, tmp_path)
    monkeypatch.setattr(term, "_owner", lambda: (None, "chat-1"))
    monkeypatch.setattr(term, "session_network", lambda session: (os.dup(0), os.dup(0)))
    seen, real_wrap = {}, sb.wrap

    def fake_wrap(argv, **kwargs):
        seen["args"] = real_wrap(argv, **kwargs)
        return ["true"]

    monkeypatch.setattr(sb, "wrap", fake_wrap)
    t.run({"command": "true"})
    args = seen["args"]
    assert args[0].endswith("nsenter") and "-t" not in args
    assert args[1].startswith("--user=/proc/self/fd/") and args[2].startswith("--net=/proc/self/fd/")
    assert "--unshare-net" not in args


def test_calls_without_a_session_never_share_a_network(monkeypatch, tmp_path):
    t = _sandbox_terminal(monkeypatch, tmp_path)
    monkeypatch.setattr(term, "_owner", lambda: (None, ""))
    asked = []
    monkeypatch.setattr(term, "session_network", lambda session: asked.append(session))
    seen = {}

    def fake_wrap(argv, **kwargs):
        seen.update(kwargs)
        return ["true"]

    monkeypatch.setattr(sb, "wrap", fake_wrap)
    t.run({"command": "true"})
    assert not asked and not seen.get("netns")  # wrap() then adds --unshare-net: a network of its own


@live
def test_live_the_chat_network_outlives_the_thread_that_made_it():
    import threading
    import time

    if not term.shutil.which("nsenter"):
        pytest.skip("nsenter isn't installed")
    try:
        worker = threading.Thread(target=term.session_network, args=("thread-probe",))
        worker.start()
        worker.join()  # a tool call's pool thread ends with its batch
        time.sleep(1.0)
        held = term._NETWORKS["thread-probe"]
        assert held["popen"].poll() is None
    finally:
        term.end_session_networks()


@live
def test_live_a_chat_command_runs_as_you_with_loopback_only(monkeypatch, tmp_path):
    t = _sandbox_terminal(monkeypatch, tmp_path)
    try:
        out = t.run({"command": "id -u; grep -c : /proc/net/dev; echo hi > mine.txt"})
        assert out.splitlines()[1:3] == [str(os.getuid()), "1"]
        assert (tmp_path / "project" / "mine.txt").stat().st_uid == os.getuid()
        assert "chat-live" in term._NETWORKS  # it went through the chat network
    finally:
        term.stop_all_processes()


# ── The owner's browser reaches a sandbox dev server through a one-way forwarder (owner-approved option b) ──

_URL = __import__("re").compile(r"Your browser can open it at http://127\.0\.0\.1:(\d+)")


def _get(port: int, host: str = "127.0.0.1") -> int:
    import urllib.request

    return urllib.request.urlopen(f"http://{host}:{port}/", timeout=3).status


@live
def test_live_the_users_browser_reaches_a_sandbox_server_on_a_safe_port(monkeypatch, tmp_path):
    import http.server
    import threading

    from agent import desktop_open

    t = _sandbox_terminal(monkeypatch, tmp_path)
    host_side = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=host_side.serve_forever, daemon=True).start()
    try:
        # Inside, the server takes 8080: on this PC that is a model port, so the browser gets another one.
        started = t.process_start({"command": "exec python3 -m http.server 8080 --bind 127.0.0.1", "wait_seconds": 3})
        match = _URL.search(started)
        assert match, started
        port = int(match.group(1))
        assert port != 8080 and port >= 1024
        assert _get(port) == 200
        assert desktop_open.local_server_down(f"http://127.0.0.1:{port}/") == ""
        with pytest.raises(OSError):
            _get(port, "127.0.0.2")  # bound to 127.0.0.1 only, not every address
        # One way only: the sandbox still can't reach this PC's ports.
        assert "refused" in t.run({"command": _FETCH.format(port=host_side.server_address[1]), "timeout": 30})
        # The chat ends: the forwarder goes with it.
        term.stop_servers("chat-live")
        term.clear_session_processes("chat-live")
        with pytest.raises(OSError):
            _get(port)
    finally:
        host_side.shutdown()
        term.stop_all_processes()


@pytest.mark.parametrize("port", [80, 1023, 8080, 8081, 11434, 8094, 8095, 8096, 8797, 8802, 8810, 8819])
def test_the_forwarder_never_takes_a_reserved_port(port):
    chosen = term.host_port_for(port)
    assert chosen != port and chosen >= 1024


def test_the_forwarder_skips_echospeaks_own_port_and_busy_ports(monkeypatch):
    import socket

    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen()
    try:
        assert term.host_port_for(busy.getsockname()[1]) != busy.getsockname()[1]
        monkeypatch.setattr(term.config.api, "port", 47123, raising=False)
        assert term.host_port_for(47123) != 47123
    finally:
        busy.close()


# ── Security review of ba64625: teardown, one host range, limits, helper replies, no leaked descriptors ──

class _LocalForwards(term.ChatForwards):
    """The forwarder with its helper in this test's own network (sealed), and no watcher."""

    def _helper_command(self, child_fd: int) -> tuple[list[str], tuple[int, ...]]:
        import sys

        return [sys.executable, "-I", "-c", term._HELPER, str(child_fd)], (child_fd,)


def _local_forwards() -> "term.ChatForwards":
    return _LocalForwards("local-test", (-1, -1), watch=False)


def _listener(backlog: int = 16):
    import socket

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(backlog)
    return server


def _refused(port: int) -> bool:
    import socket

    with socket.socket() as probe:
        probe.settimeout(2)
        return probe.connect_ex(("127.0.0.1", port)) != 0


def test_closed_forwards_stop_listening_on_this_pc():
    inner = _listener()
    forwards = _local_forwards()
    try:
        host = forwards.sync()[inner.getsockname()[1]]
        assert not _refused(host)
        forwards.close_ports()
        assert _refused(host)  # a thread blocked in accept() used to keep the port open
        host = forwards.sync()[inner.getsockname()[1]]
        forwards.close()
        assert _refused(host)
    finally:
        forwards.close()
        inner.close()


def test_forwarded_ports_only_ever_use_the_dedicated_range():
    inner = _listener()
    forwards = _local_forwards()
    try:
        for port in (inner.getsockname()[1], 5173, 8080, 41000):
            chosen = term.host_port_for(port)
            assert term.FORWARD_RANGE[0] <= chosen <= term.FORWARD_RANGE[1]
        host = forwards.sync()[inner.getsockname()[1]]
        assert term.FORWARD_RANGE[0] <= host <= term.FORWARD_RANGE[1]
    finally:
        forwards.close()
        inner.close()


def test_a_busy_port_in_the_range_is_skipped(monkeypatch):
    import socket

    monkeypatch.setattr(term, "FORWARD_RANGE", (43100, 43102))
    busy = socket.socket()
    busy.bind(("127.0.0.1", 43100))
    busy.listen()
    try:
        assert term.host_port_for(5173) in (43101, 43102)
    finally:
        busy.close()


def test_forwarded_ports_per_chat_are_capped(monkeypatch):
    monkeypatch.setattr(term, "MAX_FORWARDED_PORTS", 2)
    inners = [_listener() for _ in range(3)]
    forwards = _local_forwards()
    try:
        assert len(forwards.sync()) == 2 and forwards.skipped >= 1
    finally:
        forwards.close()
        for inner in inners:
            inner.close()


def test_connections_per_chat_are_capped(monkeypatch):
    import socket

    monkeypatch.setattr(term, "MAX_FORWARD_CONNECTIONS", 1)
    inner = _listener()
    forwards = _local_forwards()
    try:
        host = forwards.sync()[inner.getsockname()[1]]
        first = socket.create_connection(("127.0.0.1", host), timeout=3)
        inner.settimeout(5)
        accepted, _ = inner.accept()  # the first one reached the server
        second = socket.create_connection(("127.0.0.1", host), timeout=3)
        second.settimeout(3)
        assert second.recv(1) == b""  # closed at once: over the limit
        for sock in (first, accepted, second):
            sock.close()
    finally:
        forwards.close()
        inner.close()


def test_the_ports_reply_is_bounded():
    assert "[:64]" in term._HELPER  # one SEQPACKET message, at most 64 ports: it can't spill into the next reply


def test_a_slow_connect_doesnt_poison_or_stall_the_next_one():
    import socket
    import time

    slow = _listener(backlog=0)
    fillers = []
    for _ in range(4):  # fill the accept queue so the next connect hangs (SYNs dropped)
        filler = socket.socket()
        filler.setblocking(False)
        filler.connect_ex(slow.getsockname())
        fillers.append(filler)
    fast = _listener()
    forwards = _local_forwards()
    try:
        with pytest.raises(OSError):
            forwards._ask(f"connect {slow.getsockname()[1]}".encode(), timeout=0.5)
        started = time.monotonic()
        data, fds = forwards._ask(f"connect {fast.getsockname()[1]}".encode(), timeout=3)
        assert data == b"ok" and time.monotonic() - started < 2
        with socket.socket(fileno=fds[0]) as conn:
            assert conn.getpeername()[1] == fast.getsockname()[1]  # its own reply, not the slow one's
    finally:
        forwards.close()
        for sock in (slow, fast, *fillers):
            sock.close()


@live
def test_live_the_sandbox_gets_no_namespace_descriptors(monkeypatch, tmp_path):
    t = _sandbox_terminal(monkeypatch, tmp_path)
    try:
        out = t.run({"command": "ls -l /proc/$$/fd"})
        assert "net:[" not in out and "user:[" not in out, out
    finally:
        term.stop_all_processes()


# ── Full-suite hang of bfd0dcb: holders end with their backend, tests always end theirs ──

def _holder_alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != b"Z"


@live
def test_live_a_holder_ends_when_its_backend_dies():
    import signal
    import sys
    import time

    if not term.shutil.which("nsenter"):
        pytest.skip("nsenter isn't installed")
    code = ("from agent.lean import terminal as t; t.session_network('orphan'); "
            "print(t._NETWORKS['orphan']['popen'].pid, flush=True); import time; time.sleep(60)")
    backend = Path(term.__file__).resolve().parents[2]
    child = subprocess.Popen([sys.executable, "-c", code], cwd=backend, stdout=subprocess.PIPE, text=True)
    pid = 0
    try:
        pid = int(child.stdout.readline())
        started = term._start_time(pid)
        os.kill(child.pid, signal.SIGKILL)  # a crash: no cleanup runs
        child.wait(timeout=10)
        deadline = time.monotonic() + 10
        while _holder_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not _holder_alive(pid)
    finally:
        if child.poll() is None:
            os.kill(child.pid, signal.SIGKILL)
        if pid and _holder_alive(pid) and term._start_time(pid) == started:  # still that holder, not a reused pid
            os.killpg(pid, signal.SIGKILL)  # this holder's own group (it started a session), nothing else


def test_choosing_a_host_port_never_connects_to_a_forward():
    import socket

    first, second = _listener(), _listener()
    forwards = _local_forwards()
    try:
        assert len(forwards.sync()) >= 2  # the second port's choice used to probe the first forward
        first.settimeout(1)
        with pytest.raises(socket.timeout):
            first.accept()  # nothing reached the server behind the first forward
    finally:
        forwards.close()
        first.close()
        second.close()


# ── Security review r4 of f74722c: a timeout always fails the test, even inside `except OSError` ──

_PROBE_HEADER = ("import time\n"
                 "from tests.test_linux_sandbox import _deadline_and_cleanup  # noqa: F401  (autouse: applies here)\n\n")
# Review r5 (L1): each probe pins one part of the deadline. With a 1 s deadline:
_PROBES = _PROBE_HEADER + """
def test_uncatchable_by_except_exception():   # the deadline is a BaseException: the call itself fails
    try:
        time.sleep(30)
    except Exception:
        pass

def test_caught_once_still_fails():            # caught on purpose: teardown fails it anyway
    try:
        time.sleep(30)
    except BaseException:
        return

def test_caught_twice_is_rearmed():            # the deadline re-arms, so a second hang is cut short too
    for _ in range(2):
        try:
            time.sleep(5)
        except BaseException:
            pass
"""
_RETRY_FOREVER = _PROBE_HEADER + """
def test_catch_all_retry_loop():               # never gives up: after 3 deadlines the run is ended
    while True:
        try:
            time.sleep(30)
        except BaseException:
            pass
"""


def _run_probe(tmp_path: Path, name: str, source: str) -> subprocess.CompletedProcess:
    import sys

    probe = tmp_path / name
    probe.write_text(source)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "tests.conftest", "-c", "pytest.ini",
         "--rootdir", ".", "-o", "addopts=", str(probe)],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=45,
        env={**os.environ, "ECHOSPEAK_TEST_DEADLINE": "1", "COLUMNS": "400"})


def test_a_swallowed_deadline_still_fails_the_test(tmp_path):
    result = _run_probe(tmp_path, "test_probe_swallowed.py", _PROBES)
    out = result.stdout
    assert result.returncode == 1, out[-3000:]
    import re

    summary = out.strip().splitlines()[-1]
    assert re.match(r"1 failed, 2 passed, (\d+ warnings?, )?3 errors in ", summary), out[-3000:]
    assert "FAILED" in out and "test_uncatchable_by_except_exception - tests.test_linux_sandbox._TestDeadline" in out, \
        out[-3000:]
    assert "ERROR" in out and "test_caught_once_still_fails - Failed: test hit its 1 s deadline (1 time(s))" in out, \
        out[-3000:]
    assert "test_caught_twice_is_rearmed - Failed: test hit its 1 s deadline (2 time(s))" in out, out[-3000:]


def test_a_catch_all_retry_loop_is_ended_after_three_deadlines(tmp_path):
    result = _run_probe(tmp_path, "test_probe_retry.py", _RETRY_FOREVER)
    assert result.returncode == 70, (result.returncode, result.stdout[-1500:], result.stderr[-1500:])
    assert "hit its 1 s deadline 3 times; ending the run" in result.stderr, result.stderr[-1500:]


def test_start_time_survives_a_non_utf8_process_name():
    import sys

    child = subprocess.Popen([sys.executable, "-c",
                              "import ctypes, sys, time; ctypes.CDLL(None).prctl(15, b'\\xff\\xfeprobe', 0, 0, 0); "
                              "print('ready', flush=True); time.sleep(20)"], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "ready"
        assert term._start_time(child.pid)  # read, not a UnicodeDecodeError
        assert _holder_alive(child.pid)
    finally:
        child.kill()
        child.wait(timeout=10)


@live
def test_live_fixture_sandbox_keeps_system_command_links_working(tmp_path):
    """Issue #426: a /usr/bin command that works on this machine works in the judge's fixture sandbox too.

    On Ubuntu /usr/bin/awk is a link through /etc/alternatives. The fixture sandbox mounted /usr but not
    /etc/alternatives, so awk was a dead link there and EchoBench v2 T1BLD43 scored 00000 on GitHub's runner
    while passing on Arch. Only links whose real target lies under /usr are checked: those are the ones the
    sandbox means to offer (a link into /opt is outside it on purpose)."""
    import shutil
    expected = sorted(name for name in ("awk", "sh", "find", "sort", "sed", "grep", "tr", "wc", "env")
                      if (path := shutil.which(name, path="/usr/bin")) and os.path.realpath(path).startswith("/usr/"))
    assert "awk" in expected and "sh" in expected
    probe = ("import os, sys; names = sys.argv[1:]; "
             "print(' '.join(n for n in names if not os.path.exists('/usr/bin/' + n)))")
    proc = sb.python_fixture(tmp_path, ["-c", probe, *expected], timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "", f"dead inside the fixture sandbox: {proc.stdout.strip()}"
    awk = sb.python_fixture(tmp_path, ["-c", "import subprocess; print(subprocess.run(['sh', '-c', "
                                       "\"printf 'a.TXT\\\\n' | awk '{print tolower($0)}'\"], capture_output=True, "
                                       "text=True).stdout.strip())"], timeout=30)
    assert awk.stdout.strip() == "a.txt", (awk.stdout, awk.stderr)


def test_closing_the_chat_network_descriptors_needs_no_bash(tmp_path):
    """Issue #426 follow-up: POSIX sh only redirects descriptors 0-9. Ubuntu's sh (dash) read `exec 41>&-` as a
    command named 41 ("exec: 41: not found"), so every chat command failed there with exit 127, while bash on Arch
    accepted it. The wrapper must close the network descriptors without multi-digit shell redirections."""
    import re
    joined = sb.wrap(["true"], cwd=tmp_path, writable=[tmp_path], home=_home(tmp_path), netns=(41, 42))
    script = joined[joined.index("-c") + 1]
    assert not re.search(r"\d{2,}\s*[<>]&-", script), script


@live
def test_live_a_chat_command_does_not_inherit_the_network_descriptors(monkeypatch, tmp_path):
    """The sandboxed command sees only its own standard descriptors, not the chat network's (security review of
    #414), now that the closing no longer relies on bash."""
    t = _sandbox_terminal(monkeypatch, tmp_path)
    try:
        out = t.run({"command": "ls /proc/self/fd | sort -n | tr '\\n' ' '"})
        fds = [int(x) for x in out.splitlines()[-1].split()]
        assert "chat-live" in term._NETWORKS
        assert max(fds) <= 3, out  # 0-2 plus the one ls opens to read the folder
    finally:
        term.stop_all_processes()


def test_the_packaged_backend_closes_the_descriptors_with_its_own_flag(monkeypatch, tmp_path):
    """Review r2 of #428: the installed backend is a PyInstaller program; `program -I -S -c ...` would reach its
    argument parser ("the following arguments are required: --host") and every chat command would fail."""
    monkeypatch.setattr(sb.sys, "frozen", True, raising=False)
    monkeypatch.setattr(sb.sys, "executable", "/opt/EchoSpeak/backend/echospeak-backend")
    joined = sb.wrap(["true"], cwd=tmp_path, writable=[tmp_path], home=_home(tmp_path), netns=(41, 42))
    script = joined[joined.index("-c") + 1]
    assert script.startswith("exec /opt/EchoSpeak/backend/echospeak-backend --sandbox-close-fds 41 42 "), script
    assert " -c " not in script and "-I" not in script


def test_the_packaged_backends_flag_closes_both_descriptors_then_runs_the_command(tmp_path):
    """The frozen entry's --sandbox-close-fds branch, run from source the same way: both descriptors are closed and
    the command runs with its own arguments intact."""
    import subprocess
    import sys
    entry = Path(__file__).resolve().parents[2] / "desktop" / "backend" / "echospeak_backend.py"
    a, b = os.open(os.devnull, os.O_RDONLY), os.open(os.devnull, os.O_RDONLY)
    try:
        probe = "import os, sys; print(sorted(int(f) for f in os.listdir('/proc/self/fd'))); print(sys.argv[1:])"
        out = subprocess.run([sys.executable, str(entry), "--sandbox-close-fds", str(a), str(b),
                              sys.executable, "-c", probe, "A B;id", "$(id)"],
                             pass_fds=(a, b), capture_output=True, text=True, timeout=30)
    finally:
        os.close(a), os.close(b)
    assert out.returncode == 0, out.stderr
    fds, args = out.stdout.splitlines()
    assert str(a) not in fds.strip("[]").split(", ") and str(b) not in fds.strip("[]").split(", "), fds
    assert args == "['A B;id', '$(id)']"


def test_the_packaged_backend_runs_the_port_helper_with_its_own_flag(monkeypatch):
    """Review r2 of #428 (MEDIUM): the forwarder's helper was `program -I -c ...`, which a PyInstaller backend can't
    run, so a packaged install could never forward a sandbox dev server to the browser."""
    import sys

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/opt/EchoSpeak/backend/echospeak-backend")
    forwards = object.__new__(term.ChatForwards)
    forwards.fds = (41, 42)
    argv, keep = term.ChatForwards._helper_command(forwards, 7)
    assert argv[4:] == ["/opt/EchoSpeak/backend/echospeak-backend", "--sandbox-port-helper", "7"], argv
    assert keep == (41, 42, 7)


class _EntryFlagForwards(term.ChatForwards):
    """The forwarder with its helper started through the packaged entry's --sandbox-port-helper flag (from source)."""

    def _helper_command(self, child_fd: int) -> tuple[list[str], tuple[int, ...]]:
        import sys

        entry = Path(__file__).resolve().parents[2] / "desktop" / "backend" / "echospeak_backend.py"
        return [sys.executable, str(entry), "--sandbox-port-helper", str(child_fd)], (child_fd,)


def test_the_packaged_backends_port_helper_flag_forwards_a_server():
    """The frozen entry's branch runs the same helper: a server in the network is found and forwarded."""
    inner = _listener()
    forwards = _EntryFlagForwards("entry-flag-test", (-1, -1), watch=False)
    try:
        host = forwards.sync()[inner.getsockname()[1]]
        assert not _refused(host)
    finally:
        forwards.close()
        inner.close()
