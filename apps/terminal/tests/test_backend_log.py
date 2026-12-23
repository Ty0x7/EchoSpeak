"""The detached backend's log is started afresh once it is long, with the last one kept."""

import pytest

from echospeak_cli import backend, discovery


class _Exited:
    pid, returncode = 4242, 3

    def __init__(self, *_, stdout=None, **__):
        stdout.write(b"the reason it failed\n")

    def poll(self):
        return self.returncode

    def wait(self):
        return self.returncode


def _start(tmp_path, monkeypatch):
    """A start whose backend exits at once: everything up to and including the log handling runs."""
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    env = {"ECHOSPEAK_LOGS_DIR": str(logs), "ECHOSPEAK_DATA_DIR": str(tmp_path)}
    monkeypatch.setattr(discovery, "backend_paths", lambda _env: (tmp_path, "python"))
    monkeypatch.setattr(discovery, "free_port", lambda: 1)
    monkeypatch.setattr(discovery, "serve_env", lambda *_: env)
    monkeypatch.setattr(backend, "_write_record", lambda *_: None)
    monkeypatch.setattr(backend, "lock_holder", lambda *_: None)
    monkeypatch.setattr(backend.subprocess, "Popen", _Exited)
    with pytest.raises(backend.BackendError) as failed:
        backend.start_detached(env)
    assert "the reason it failed" in str(failed.value)
    return logs / backend.LOG_NAME


def test_a_long_log_is_set_aside_at_the_next_start(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "LOG_LIMIT", 1000, raising=False)
    log = _start(tmp_path, monkeypatch)
    log.write_bytes(b"old " * 500)
    _start(tmp_path, monkeypatch)
    kept = log.with_name(log.name + ".1")
    assert log.stat().st_size < 1000 and b"old" not in log.read_bytes()
    assert kept.read_bytes() == b"old " * 500
    assert log.stat().st_mode & 0o777 == 0o600 and kept.stat().st_mode & 0o777 == 0o600


def test_a_short_log_keeps_growing(tmp_path, monkeypatch):
    log = _start(tmp_path, monkeypatch)
    first = log.read_bytes()
    assert _start(tmp_path, monkeypatch).read_bytes().startswith(first)
    assert not log.with_name(log.name + ".1").exists()
