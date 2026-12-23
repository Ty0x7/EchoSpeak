"""Two messages sent one right after the other belong to one conversation, and one run at a time."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("prompt_toolkit")
pytest.importorskip("rich")

from prompt_toolkit.keys import Keys  # noqa: E402

from echospeak_cli.client import ApiError, ConnectError  # noqa: E402
from echospeak_cli.tui import app as A  # noqa: E402
from echospeak_cli.tui import blocks as B  # noqa: E402
from echospeak_cli.tui.state import outcome_blocks  # noqa: E402

from test_sessions import RecordingClient, press, session  # noqa: E402


class SlowBackend(RecordingClient):
    def __init__(self, fail_first=0, steer_refused=False):
        super().__init__()
        self.created, self.sent, self.steered, self.queued = [], [], [], []
        self.fail_first, self.steer_refused = fail_first, steer_refused

    def create_thread(self, title="", project_id="", idempotency_key=""):
        if self.fail_first:
            self.fail_first -= 1
            raise ConnectError("connection refused")
        self.created.append(title)
        return {"thread_id": f"new-{len(self.created)}", "title": title, "environment": "chat"}

    def thread(self, thread_id):
        return {"thread_id": thread_id, "title": "t", "environment": "chat"}

    def steer(self, thread_id, message, request_id=""):
        if self.steer_refused:
            raise ApiError(409, "no active run")
        self.steered.append((thread_id, message))
        self.steered_for = request_id

    def queue(self, thread_id, message):
        self.queued.append((thread_id, message))
        return {"client_request_id": "q1"}


def _slow(tui, monkeypatch, new=True):
    async def call(fn, *args, **kwargs):
        await asyncio.sleep(0.02)
        return fn(*args, **kwargs)

    followed = []
    tui.call = call
    tui.buffer._load_history_task = SimpleNamespace(cancel=lambda: None)   # sending clears the box, which cancels it
    if new:
        tui.core.session = None
    monkeypatch.setattr(A, "submit", lambda client, sid, text, rid, agent: client.sent.append((sid, text)))
    tui._follow = lambda rid, first=None, after=0: followed.append(rid)
    return followed


async def _say(tui, *texts):
    for text in texts:
        press(tui, *text, Keys.Enter)
        await asyncio.sleep(0.005)
    await asyncio.sleep(0.4)


def test_two_quick_messages_in_a_new_chat_share_one_conversation(monkeypatch):
    async def go(tui):
        followed = _slow(tui, monkeypatch)
        await _say(tui, "first question", "second line", "third line")
        c = tui.client
        assert c.created == ["first question"] and c.sent == [("new-1", "first question")]
        assert c.steered == [("new-1", "second line"), ("new-1", "third line")]        # added to the running answer
        assert c.steered_for == tui.run.request_id
        assert len(followed) == 1 and tui.run.request_id == followed[0]                # the one whose answer is shown
        assert [b.text for b in tui.transcript if isinstance(b, B.UserLine)] == ["first question"]
        assert [p.text for p in tui.pending] == ["second line", "third line"]
    session(go, SlowBackend())


def test_two_quick_messages_in_an_open_chat_start_one_run(monkeypatch):
    async def go(tui):
        followed = _slow(tui, monkeypatch, new=False)
        await _say(tui, "one", "two")
        assert tui.client.sent == [("t-models", "one")] and len(followed) == 1
        assert tui.client.steered == [("t-models", "two")]
    session(go, SlowBackend())


def test_a_second_message_the_run_cannot_take_waits_in_line(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        await _say(tui, "one", "two")
        assert tui.client.queued == [("new-1", "two")] and tui.client.created == ["one"]
    session(go, SlowBackend(steer_refused=True))


def test_when_the_first_message_cannot_be_sent_the_second_still_goes(monkeypatch):
    async def go(tui):
        followed = _slow(tui, monkeypatch)
        await _say(tui, "one", "two")
        assert tui.client.created == ["two"] and tui.client.sent == [("new-1", "two")] and len(followed) == 1
        assert any("cannot reach the backend" in str(getattr(b, "text", "")) for b in tui.transcript)
    session(go, SlowBackend(fail_first=1))


# ── how a run ends ──────────────────────────────────────────────────
def _headline(glyphs, **over):
    args = {"outcome": None, "work": None, "journal": "completed", "success": None, "error": "", "caps_glyphs": glyphs, **over}
    return outcome_blocks(**args)[0].headline


def test_a_run_ended_by_a_restart_does_not_say_you_stopped_it():
    from echospeak_cli.tui.theme import Glyphs
    g = Glyphs()
    assert _headline(g, journal="interrupted", error="EchoSpeak restarted during this run.") \
        == "Stopped: EchoSpeak restarted during this run"
    assert _headline(g, journal="cancelled") == "Stopped: you stopped it"
    assert _headline(g, journal="interrupted", outcome={"status": "stopped", "reason": "you stopped it"}) \
        == "Stopped: you stopped it"                        # it had already been stopped before the restart
