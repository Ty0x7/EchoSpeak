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


# ── what is typed while the first message is on its way keeps its order ──
def test_a_message_typed_while_the_first_is_being_submitted_does_not_overtake(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        slow = {"ensure_session": 0.04, "<lambda>": 0.2}        # <lambda> is submit

        async def call(fn, *args, **kwargs):
            await asyncio.sleep(slow.get(getattr(fn, "__name__", ""), 0.01))
            return fn(*args, **kwargs)
        tui.call = call
        for text in ("one", "two", "three"):
            press(tui, *text, Keys.Enter)
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.06)
        assert tui.running                                      # "one" is being submitted
        await _say(tui, "four")
        assert tui.client.sent == [("new-1", "one")]
        assert [text for _sid, text in tui.client.steered] == ["two", "three", "four"]
        assert [p.text for p in tui.pending] == ["two", "three", "four"]
    session(go, SlowBackend())


def test_added_messages_arrive_in_order_even_when_one_is_slow(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        await _say(tui, "one")
        pauses = iter([0.1, 0.01, 0.01])

        async def call(fn, *args, **kwargs):
            await asyncio.sleep(next(pauses, 0.01))
            return fn(*args, **kwargs)
        tui.call = call
        await _say(tui, "two", "three", "four")
        assert [text for _sid, text in tui.client.steered] == ["two", "three", "four"]
    session(go, SlowBackend())


def test_new_typed_while_the_chat_is_being_created_waits_for_the_turn_and_then_runs(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        await _say(tui, "one", "/new")
        assert tui.sid == "new-1" and tui.deferred == ["/new"] and tui.running      # as during any run
        tui.run = None                                          # the turn ends
        await tui._run_deferred()
        assert not tui.sid and tui.deferred == []
        await _say(tui, "two")
        assert tui.client.sent == [("new-1", "one"), ("new-2", "two")]
    session(go, SlowBackend())


def test_new_still_runs_when_the_first_message_could_not_be_sent(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch, new=False)
        monkeypatch.setattr(A, "submit", lambda client, sid, text, rid, agent: (_ for _ in ()).throw(ConnectError("gone"))
                            if text == "one" else client.sent.append((sid, text)))
        await _say(tui, "one", "/new", "two")
        assert tui.deferred == [] and tui.client.sent == [("new-1", "two")]         # /new first, then the message
    session(go, SlowBackend())


def test_a_command_typed_while_nothing_is_sent_runs_at_once(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch, new=False)
        await _say(tui, "/new")
        assert not tui.sid and tui.deferred == []
    session(go, SlowBackend())


def test_a_message_added_just_as_the_run_ends_starts_the_next_one(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch, new=False)
        await _say(tui, "one")
        tui.client.steer_refused = True

        def ended(thread_id, message, request_id=""):           # the run ended and the chat was left meanwhile
            tui.run = None
            tui._open_chat(None)
            raise ApiError(409, "no active run")
        tui.client.steer = ended
        await _say(tui, "two")
        await _say(tui, "three")
        assert tui.client.sent[1:] == [("t-models", "two"), ("new-1", "three")] and not tui._sending.locked()
    session(go, SlowBackend())


# ── another chat is opened, or /stop is typed, while the first message is on its way ──
class Chats(SlowBackend):
    """A backend that takes an added message only for a chat where something runs."""
    def steer(self, thread_id, message, request_id=""):
        if thread_id not in [sid for sid, _text in self.sent]:
            raise ApiError(409, "Nothing is running in this Session; send it as a message instead.")
        super().steer(thread_id, message, request_id)


def _hold(tui, *names):
    """Calls to these wait until the test lets them go."""
    gates = {name: asyncio.Event() for name in names}

    async def call(fn, *args, **kwargs):
        await asyncio.sleep(0.002)
        name = getattr(fn, "__name__", "")
        if name in gates:
            await gates[name].wait()
        return fn(*args, **kwargs)
    tui.call = call
    return gates


async def _type(tui, *texts):
    for text in texts:
        press(tui, *text, Keys.Enter)
        await asyncio.sleep(0.03)


OTHER = {"thread_id": "t-pong", "title": "Pong"}


def _lines(tui):
    return [b.text for b in tui.transcript if isinstance(b, B.UserLine)]


def _notes(tui):
    return " | ".join(str(b.text) for b in tui.transcript if isinstance(b, B.Note))


@pytest.mark.parametrize("held", ["ensure_session", "<lambda>"])          # being created, being submitted
def test_a_chat_opened_while_the_first_is_being_created_stays_open(monkeypatch, held):
    async def go(tui):
        followed = _slow(tui, monkeypatch)
        gates = _hold(tui, held)
        await _type(tui, "one", "two")
        await tui._resume_row(OTHER)
        assert tui.sid == "t-pong"
        gates[held].set()
        await asyncio.sleep(0.1)
        assert tui.sid == "t-pong" and not tui.running and followed == [] and tui.pending == []
        await _type(tui, "three")
        c = tui.client
        assert c.created == ["one"] and c.sent == [("new-1", "one"), ("t-pong", "three")]
        assert c.steered == [("new-1", "two")]                  # typed in the first chat, so it belongs there
        assert _lines(tui)[-1] == "three" and "two" not in _lines(tui)
        assert "chat you left" in _notes(tui)
    session(go, Chats())


def test_a_message_typed_in_the_other_chat_before_the_first_exists_goes_to_the_other(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        gates = _hold(tui, "ensure_session")
        await _type(tui, "one")
        await tui._resume_row(OTHER)
        await _type(tui, "for pong")
        gates["ensure_session"].set()
        await asyncio.sleep(0.1)
        assert tui.client.sent == [("new-1", "one"), ("t-pong", "for pong")]
        assert tui.sid == "t-pong" and tui.running
    session(go, Chats())


def test_a_new_chat_from_the_list_while_the_first_is_being_created(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        gates = _hold(tui, "ensure_session")
        await _type(tui, "one")
        await tui.cmd_new([])                                   # ctrl+n in the session list
        gates["ensure_session"].set()
        await asyncio.sleep(0.1)
        assert not tui.sid and not tui.running
        await _type(tui, "two")
        assert tui.client.sent == [("new-1", "one"), ("new-2", "two")]
    session(go, Chats())


def test_a_new_chat_from_the_list_during_a_run_leaves_the_run(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        await _type(tui, "one")
        await asyncio.sleep(0.1)
        await tui.cmd_new([])
        assert not tui.running
        await _type(tui, "two")
        await asyncio.sleep(0.1)
        assert tui.client.sent == [("new-1", "one"), ("new-2", "two")]
    session(go, Chats())


def test_the_old_title_arriving_late_does_not_bring_the_old_chat_back(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch, new=False)
        gates = _hold(tui, "thread")
        late = asyncio.ensure_future(tui._refresh_title())
        await asyncio.sleep(0.01)
        await tui._switch(OTHER)
        gates["thread"].set()
        await late
        assert tui.sid == "t-pong"
    session(go, Chats())


def test_the_old_chat_is_off_the_screen_as_soon_as_messages_go_to_the_new_one(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch, new=False)
        tui.emit(B.UserLine("something old"))
        gate = asyncio.Event()

        async def slow_name(_pid):
            await gate.wait()
            return ""
        tui._project_name = slow_name
        switching = asyncio.ensure_future(tui._switch(OTHER))
        await asyncio.sleep(0.01)
        assert tui.sid == "t-pong" and "something old" not in _lines(tui)
        gate.set()
        await switching
    session(go, Chats())


def test_a_command_that_waited_in_the_chat_you_left_does_not_run_in_the_other(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        gates = _hold(tui, "ensure_session")
        await _type(tui, "one", "/new")
        await tui._resume_row(OTHER)
        gates["ensure_session"].set()
        await asyncio.sleep(0.1)
        assert tui.sid == "t-pong" and tui.deferred == [] and "/new did not run" in _notes(tui)
    session(go, Chats())


@pytest.mark.parametrize("creating", [True, False])
def test_a_waiting_command_does_not_follow_to_a_new_chat_from_the_list(monkeypatch, creating):
    from prompt_toolkit.keys import Keys

    async def go(tui):
        _slow(tui, monkeypatch)
        gates = _hold(tui, "ensure_session") if creating else {}
        await _type(tui, "one")
        await asyncio.sleep(0.1)
        await _type(tui, "/new")                                # waits for the chat or for the run
        assert tui.deferred == ["/new"]
        tui.open_sessions()
        tui._browser_key(Keys.ControlN)
        await asyncio.sleep(0.1)
        if creating:
            gates["ensure_session"].set()
            await asyncio.sleep(0.1)
        assert not tui.sid and tui.deferred == [] and "/new did not run" in _notes(tui)
        await _type(tui, "two")
        await asyncio.sleep(0.1)
        assert tui.client.sent == [("new-1", "one"), ("new-2", "two")]
    session(go, Chats())


def test_a_message_for_the_chat_you_left_that_cannot_be_sent_is_shown(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        gates = _hold(tui, "ensure_session")
        await _type(tui, "one")
        await tui._resume_row(OTHER)
        gates["ensure_session"].set()
        await asyncio.sleep(0.1)
        assert tui.sid == "t-pong" and tui.client.sent == []
        assert "not sent" in _notes(tui) and "one" in _notes(tui)
    session(go, Chats(fail_first=1))


@pytest.mark.parametrize("texts, back", [(["one"], "one"), (["one", "two", "three"], "one\ntwo\nthree"),
                                         (["//usr/bin is what"], "//usr/bin is what")])
def test_stop_while_the_chat_is_being_created_gives_the_text_back(monkeypatch, texts, back):
    async def go(tui):
        _slow(tui, monkeypatch)
        gates = _hold(tui, "ensure_session")
        await _type(tui, *texts, "/stop")
        assert tui.buffer.text == back and "nothing is running" not in _notes(tui)
        assert "back in the message box" in _notes(tui)
        gates["ensure_session"].set()
        await asyncio.sleep(0.1)
        assert tui.client.sent == [] and tui.client.steered == [] and not tui.running
        press(tui, Keys.Enter)                                  # and it can be sent after all, once
        await asyncio.sleep(0.1)
        assert tui.client.sent == [("new-1", back.replace("//", "/"))] and len(tui.client.created) == 1
    session(go, Chats())


def test_stop_in_the_other_chat_leaves_the_first_message_alone(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        gates = _hold(tui, "ensure_session")
        await _type(tui, "one")
        await tui._resume_row(OTHER)
        await _type(tui, "/stop")
        assert tui.buffer.text == "" and "nothing is running" in _notes(tui)
        gates["ensure_session"].set()
        await asyncio.sleep(0.1)
        assert tui.client.sent == [("new-1", "one")]
    session(go, Chats())


def test_stop_does_not_take_back_a_message_that_is_already_going_out(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        await _type(tui, "one")
        await asyncio.sleep(0.1)
        gates = _hold(tui, "steer")
        await _type(tui, "two")
        tui.run = None                                          # the turn ends while "two" is on its way to it
        await _type(tui, "/stop")
        gates["steer"].set()
        await asyncio.sleep(0.1)
        assert tui.buffer.text == "" and tui.client.steered == [("new-1", "two")]
    session(go, Chats())


def test_a_message_and_new_in_one_read_keep_the_command(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch)
        press(tui, *"one", Keys.Enter, *"/new", Keys.Enter)
        await asyncio.sleep(0.2)
        assert tui.client.sent == [("new-1", "one")] and tui.deferred == ["/new"]
        tui.run = None
        await tui._run_deferred()
        assert not tui.sid
    session(go, Chats())


def test_new_and_a_message_in_one_read_go_to_the_new_chat(monkeypatch):
    async def go(tui):
        _slow(tui, monkeypatch, new=False)
        press(tui, *"/new", Keys.Enter, *"one", Keys.Enter)
        await asyncio.sleep(0.2)
        assert tui.client.sent == [("new-1", "one")] and tui.sid == "new-1"
    session(go, Chats())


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
