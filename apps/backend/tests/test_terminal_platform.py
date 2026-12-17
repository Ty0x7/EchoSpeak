import sys

from agent.lean import linux_sandbox
from agent.lean import terminal as term


def test_status_says_which_system_the_backend_runs_on(monkeypatch):
    monkeypatch.setattr(term, "execution_mode", lambda: "auto")
    monkeypatch.setattr(term, "resolved_mode", lambda: "host")
    monkeypatch.setattr(linux_sandbox, "available", lambda: (False, "x"))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert term.terminal_status()["platform"] == "darwin"   # posix, so it also reports a bwrap entry: the app must not read that as Linux
    monkeypatch.setattr(sys, "platform", "linux")
    assert term.terminal_status()["platform"] == "linux"
