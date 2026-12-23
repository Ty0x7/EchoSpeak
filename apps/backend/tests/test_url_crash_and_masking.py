"""Two bugs from 19 December 2026.

- A tool call whose URL was a half-written f-string ("http://{host}:{int(ep[") failed the whole turn with
  "ValueError: Invalid IPv6 URL": the progress label (describe_call -> short_url) parsed it without a guard,
  before the tool even ran, five turns in a row.
- Terminal output from a command that named a secrets-looking file showed links as "https:[hidden: secret value]":
  the assignment mask read "https://github.com/…" as the setting `https` with a secret value, so the PR address
  `gh pr create` printed never reached the owner.
"""
from __future__ import annotations

import json
import threading

import pytest

from agent.lean.secret_files import HIDDEN, guard_output, mask

BAD_URL = "http://{host}:{int(ep['port'])}/lean/work"
PR = "https://github.com/Ty0x7/EchoSpeak/pull/468"


# ── the crash ────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [BAD_URL, "http://[::1", "https://]x/"])
def test_a_malformed_url_gets_a_label_instead_of_raising(url):
    from agent.lean.steps import short_url
    from agent.lean.toolbox import describe_call

    assert short_url(url)
    assert describe_call("safe_web_fetch", {"url": url}).startswith("Reading ")


def test_a_good_url_keeps_its_short_label():
    from agent.lean.steps import short_url

    assert short_url("https://www.rtings.com/microphone/reviews/best") == "rtings.com/microphone/reviews/best"


def _turn(tool_args: dict):
    from agent.lean.loop import LeanTurn
    from agent.lean.personas import AgentPersona
    from agent.lean.provider import ModelTurn, ToolCall
    from agent.lean.toolbox import NativeTool, Toolbox

    ran, events = [], []
    box = Toolbox(toolsets=["none"], session_id="url")
    box.native = {"safe_web_fetch": NativeTool("safe_web_fetch", "fetch", {"type": "object", "properties": {}},
                                               lambda a: ran.append(a["url"]) or "page text")}

    class Client:
        def __init__(self):
            self.turns = [ModelTurn(tool_calls=[ToolCall("f", "safe_web_fetch", json.dumps(tool_args))]),
                          ModelTurn(content="Done.")]

        def stream_turn(self, messages, **kw):
            return self.turns.pop(0)

    turn = LeanTurn(client=Client(), persona=AgentPersona(id="echo", name="Echo"), system_prompt="s", history=[],
                    toolbox=box, session_id="url", request_id="r", execution_id="e", emit=events.append,
                    cancel=threading.Event(), persist_tool_runs=False)
    return turn, ran, events


def test_a_turn_with_a_malformed_url_finishes():
    turn, ran, events = _turn({"url": BAD_URL})
    turn.run("Fetch it")
    assert ran == [BAD_URL]
    assert any(e["type"] == "tool_end" for e in events)


def test_a_label_that_fails_never_fails_the_turn(monkeypatch):
    from agent.lean import toolbox

    def broken(name, args):
        raise ValueError("label broke")

    monkeypatch.setattr(toolbox, "_describe_call", broken)
    turn, ran, events = _turn({"url": "https://example.com/"})
    turn.run("Fetch it")
    assert ran == ["https://example.com/"]
    start = next(e for e in events if e["type"] == "tool_start")
    assert start["label"] == "safe_web_fetch"  # the tool's name stands in for the label
    assert any(e["type"] == "tool_end" for e in events)


def test_answer_review_names_a_malformed_link_without_raising():
    from agent.lean.chat_run import _host

    assert _host(BAD_URL)
    assert _host("https://example.com/a") == "example.com"


# ── the masking ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_link_is_not_a_setting():
    assert mask(PR) == PR
    assert mask("  " + PR + "  ") == "  " + PR + "  "
    assert mask("12:" + PR) == "12:" + PR  # a grep or numbered line


def test_terminal_output_keeps_the_pr_link_when_the_command_names_a_secrets_file(tmp_path):
    (tmp_path / ".env").write_text("TOKEN=abcdef123456\n")
    command = f"cd {tmp_path} && git add .env && gh pr create --title x --body y"
    out = guard_output("terminal", {"command": command}, f"[ok]\n{PR}\n")
    assert PR in out and HIDDEN not in out


@pytest.mark.parametrize("line, secret", [
    ("https://ty:ghp_abcdefghijkl@github.com", "ghp_abcdefghijkl"),
    ("https://ghp_abcdefghijkl@github.com", "ghp_abcdefghijkl"),
    ("Pushing to postgres://app:s3cretpw@db.internal/app now", "s3cretpw"),  # a link inside ordinary output
])
def test_a_password_inside_a_link_is_still_hidden(line, secret):
    out = mask(line)
    assert secret not in out and HIDDEN in out
    assert "github.com" in out or "db.internal" in out  # the rest of the link stays readable


def test_a_key_colon_link_line_is_hidden_whole():
    # "remote: postgres://app:pw@…" reads as the setting `remote`, so its whole value goes, not just the password.
    out = mask("remote: postgres://app:s3cretpw@db.internal/app")
    assert "s3cretpw" not in out and "postgres://" not in out and out == "remote: " + HIDDEN


def test_settings_that_hold_links_are_still_hidden():
    out = mask("DATABASE_URL=postgres://app:pw@db/app\nhomepage: https://example.com/private-token")
    assert "postgres://" not in out and "private-token" not in out


def test_a_git_credentials_read_still_hides_every_line(tmp_path):
    creds = tmp_path / ".git-credentials"
    creds.write_text("https://ty:ghp_abcdefghijkl@github.com\n")
    out = guard_output("file_read", {"path": str(creds)}, f"{creds} (1 line)\n1| https://ty:ghp_abcdefghijkl@github.com")
    assert "ghp_abcdefghijkl" not in out
    out = guard_output("terminal", {"command": f"cat {creds}"}, "[ok]\nhttps://ty:ghp_abcdefghijkl@github.com")
    assert "ghp_abcdefghijkl" not in out
