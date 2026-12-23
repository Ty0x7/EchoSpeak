"""Half an answer is never delivered as a finished one.

A stream that broke inside HTTP 200 (or just ended) partway through an answer counted as a complete reply, with no
error and no note. The model is now asked for the rest once; if it doesn't come, the text stays with a note. The pieces
of an answer join without a blank line, in the reply, the stream of events and the saved timeline.
Scripted model, and the real client over a mock transport; no model server.
"""
from __future__ import annotations

import json

import httpx
import pytest

from agent.lean import loop, provider
from agent.lean.provider import ChatClient, Endpoint, ModelTurn, ProviderError, ToolCallCutOff
from tests.test_stuck_not_budget import Model, call, tool, turn_for

NOTE = "This reply was cut off before its end. Say “continue” for the rest."
HALF = "Before you upgrade: 1. Back up the database. 2. Run the "
REST = "migration. 3. Restart the server."


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch):
    monkeypatch.setattr(loop, "TRANSIENT_PAUSES", (0.0, 0.0))
    monkeypatch.setattr(provider, "_MARKS_THE_END", set(), raising=False)


def _notes(result):
    return [row["text"] for row in result.timeline if row["kind"] == "note"]


def _shown(events):
    """The text on screen, built from the events as a client builds it."""
    steps: dict[int, str] = {}
    for event in events:
        if event["type"] == "agent_token":
            steps[event["step"]] = steps.get(event["step"], "") + event["data"]
        elif event["type"] == "text_replace":
            steps[event["step"]] = event["text"]
    return "\n\n".join(text.strip() for text in steps.values() if text.strip())


def _play(*replies, **attrs):
    def script(n):
        reply = replies[min(n, len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return ModelTurn(**vars(reply)) if isinstance(reply, ModelTurn) else reply

    model = Model(script)
    turn, events = turn_for(model, [WORK], **attrs)
    return turn.run("How do I upgrade?"), model, events


WORK = tool("work", lambda a: "built", part="")


def _broken(text, **kw):
    return ModelTurn(content=text, stream_error="slot crashed", incomplete=True, **kw)


# ── the real client ─────────────────────────────────────────────────────
def _row(text="", finish=None, **extra):
    return "data: " + json.dumps({"choices": [{"delta": {"content": text}, "finish_reason": finish}], **extra}) + "\n\n"


ERROR = 'data: {"error": {"message": "slot crashed"}}\n\n'
DONE = "data: [DONE]\n\n"


def _serve(*bodies, model="fixture"):
    asked = []

    def respond(request):
        asked.append(json.loads(request.content))
        return httpx.Response(200, text=bodies[min(len(asked), len(bodies)) - 1], headers={"content-type": "text/event-stream"})

    client = ChatClient(Endpoint("http://127.0.0.1:9/v1", "", model, "localai", True))
    client._http.close()
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    turn, events = turn_for(client, [WORK])
    return turn.run("How do I upgrade?"), asked, events


def test_an_answer_whose_stream_broke_is_finished():
    result, asked, events = _serve(_row(HALF) + ERROR, _row(REST, "stop") + DONE)
    # Before: the half was the reply, with success, no error and no note.
    assert result.text == HALF + REST and result.success and not result.stop_reason and _notes(result) == []
    assert len(asked) == 2 and "broke off partway" in asked[1]["messages"][-1]["content"]
    assert _shown(events) == result.text
    assert [row["text"] for row in result.timeline if row["kind"] == "text"] == [result.text]


def test_a_stream_that_keeps_breaking_is_asked_once_and_the_text_stays_with_a_note():
    result, asked, events = _serve(_row(HALF) + ERROR, _row("migration. 3. Rest") + ERROR, _row("never asked", "stop"))
    assert len(asked) == 2 and result.text == HALF + "migration. 3. Rest"
    assert _notes(result) == [NOTE] and result.stop_reason == "cut_off"
    assert [e["note"] for e in events if e["type"] == "answer_note"] == [NOTE]


def test_a_stream_that_just_ends_is_a_cut_on_a_server_that_marks_the_end():
    call_row = "data: " + json.dumps({"choices": [{"finish_reason": "tool_calls", "delta": {"tool_calls": [
        {"index": 0, "id": "c1", "function": {"name": "work", "arguments": "{}"}}]}}]}) + "\n\n"
    result, asked, _ = _serve(call_row + DONE, _row(HALF), _row(REST, "stop") + DONE)
    assert result.text == HALF + REST and len(asked) == 3 and _notes(result) == []


@pytest.mark.parametrize("end", ["", DONE], ids=["no mark at all", "only [DONE]"])
def test_a_server_that_never_sends_a_finish_reason_gets_no_note_and_no_extra_call(end):
    for _ in range(3):                                                 # also once EchoSpeak has seen its replies
        result, asked, _ = _serve(_row("Back up, then ") + _row("run the migration.") + end)
        assert result.text == "Back up, then run the migration." and len(asked) == 1
        assert result.success and not result.stop_reason and _notes(result) == []


def test_one_servers_habit_says_nothing_about_another():
    assert _serve(_row("Yes.", "stop") + DONE, model="a")[0].text == "Yes."
    result, asked, _ = _serve(_row("Back up first."), model="b")
    assert len(asked) == 1 and _notes(result) == []


def test_an_error_after_the_reply_was_finished_changes_nothing():
    result, asked, _ = _serve(_row("Back up first.", "stop") + ERROR)
    assert result.text == "Back up first." and len(asked) == 1 and _notes(result) == []


# ── the loop ────────────────────────────────────────────────────────────
def test_an_answer_still_cut_at_the_output_limit_says_so():
    cut = [ModelTurn(content=text, finish_reason="length") for text in
           ("```python\ntotal = pri", "ce * 2\n```\nDone and dus", "ted. And then the la")]
    result, model, events = _play(*cut)
    # Before: "total = pri\n\nce * 2", success, no note.
    assert result.text == "```python\ntotal = price * 2\n```\nDone and dusted. And then the la" == _shown(events)
    assert model.n == 3 and NOTE in _notes(result) and result.stop_reason == "cut_off"


def test_an_answer_continued_to_its_end_has_no_note():
    result, _, events = _play(ModelTurn(content="It costs", finish_reason="length"),
                              ModelTurn(content=" $499.", finish_reason="stop"))
    assert result.text == "It costs $499." == _shown(events) and _notes(result) == [] and not result.stop_reason


@pytest.mark.parametrize("before, after", [
    ("total = pri", "ce * 2"),                 # inside a word
    ("Now run the in", "stall script."),       # the piece before the cut is itself a word: no space is added
    ("if x > in", "dex:"),
    ("Use for", "mat()"),
    ("x = 1", "1"),                            # the rest begins like the piece before it: nothing is dropped
    ("He is a bar", "barian."),
    ("Run the", "the migration"),              # a small repeat is shown, not guessed away
    ("Run the ", "migration"),
    ("Run the", " migration"),
    ("def area(w, h):\n", "    return w * h"),
    ("Done.", "\n\nNext, restart."),
])
@pytest.mark.parametrize("size", [1, 3, 1000])
def test_the_pieces_join_exactly_as_they_were_written(before, after, size):
    class Streams(Model):
        def _reply(self, turn, kwargs):
            for at in range(0, len(turn.content), size):
                kwargs["on_content"](turn.content[at:at + size])
            return turn

    replies = [ModelTurn(content=before, finish_reason="length"), ModelTurn(content=after, finish_reason="stop")]
    turn, events = turn_for(Streams(lambda n: replies[n - 1]), [WORK])
    result = turn.run("Go on")
    assert result.text == before + after == _shown(events)


def test_a_model_that_thinks_before_going_on_still_writes_one_answer():
    class Thinks(Model):
        def _reply(self, turn, kwargs):
            kwargs["on_reasoning"]("Where was I?")
            return super()._reply(turn, kwargs)

    replies = [ModelTurn(content="total = pri", finish_reason="length"), ModelTurn(content="ce * 2", finish_reason="stop")]
    turn, _ = turn_for(Thinks(lambda n: replies[n - 1]), [WORK])
    assert turn.run("Go on").text == "total = price * 2"


def test_when_the_rest_never_comes_the_half_answer_is_kept():
    result, model, _ = _play(_broken(HALF), ModelTurn(content="", finish_reason="stop"))
    assert result.text == HALF.strip() and model.n == 2 and _notes(result) == [NOTE] and result.success
    result, model, _ = _play(ModelTurn(content=HALF, finish_reason="length"), ModelTurn(content=""))
    assert result.text == HALF.strip() and model.n == 4 and _notes(result) == [NOTE]
    result, _, _ = _play(_broken(HALF), ProviderError(503, "restarting"))
    assert result.text == HALF.strip() and not result.success and result.error and _notes(result) == [NOTE]


def test_a_failed_try_for_the_rest_keeps_the_first_part():
    result, _, events = _play(ModelTurn(content="It costs", finish_reason="length"),
                              ModelTurn(content="Again. Again.", finish_reason="repeated_prose"),
                              ModelTurn(content=" $499.", finish_reason="stop"))
    assert result.text == "It costs $499." == _shown(events)
    result, _, events = _play(ModelTurn(content="It costs", finish_reason="length"),
                              ModelTurn(content="Again. Again.", finish_reason="repeated_prose"))
    assert _notes(result) == []                                        # one reason is enough
    assert result.text == "It costs\n\nThe model got stuck repeating itself. I stopped this attempt." == _shown(events)


def test_a_call_cut_off_while_going_on_keeps_the_first_part_until_the_answer_ends():
    result, _, events = _play(ModelTurn(content="It costs", finish_reason="length"), ToolCallCutOff(["work"]),
                              ModelTurn(content=" $499.", finish_reason="stop"))
    assert result.text == "It costs $499." == _shown(events) and _notes(result) == [] and not result.stop_reason


def test_a_call_that_was_lost_with_the_stream_is_made_and_its_lead_in_is_not_the_answer():
    result, model, _ = _play(_broken("I'll build it now"), call(2, "work", part="a"),
                             ModelTurn(content="It is built.", finish_reason="stop"))
    assert result.text == "It is built." and model.n == 3 and _notes(result) == []


def test_a_half_answer_from_the_output_limit_stays_when_a_tool_call_follows():
    half = ModelTurn(content="Step one is backup. Step two: ", finish_reason="length")
    done = ModelTurn(content="Done.", finish_reason="stop")
    result, _, events = _play(half, call(2, "work", part="a"), done)
    assert result.text == "Step one is backup. Step two:\n\nDone." == _shown(events)
    # The same when the rest ends early once more, by a broken stream, before the call.
    result, _, _ = _play(half, _broken("restart. "), call(3, "work", part="a"), done)
    assert result.text == "Step one is backup. Step two: restart.\n\nDone."


def test_a_false_claim_beside_the_next_call_takes_back_only_itself():
    beside = call(2, "work", part="a")
    beside.content = "I've written notes.md. "
    result, _, events = _play(ModelTurn(content="Step one is backup. ", finish_reason="length"), beside,
                              ModelTurn(content="Step two is next.", finish_reason="stop"), promise_guard=True)
    assert any(e["type"] == "claim_nudge" for e in events)
    assert result.text == "Step one is backup.\n\nStep two is next." == _shown(events)


def test_each_answer_of_a_long_turn_gets_its_own_second_try():
    result, _, _ = _play(_broken("I'll build it"), call(2, "work", part="a"), _broken(HALF),
                         ModelTurn(content=REST, finish_reason="stop"))
    assert result.text == HALF + REST and _notes(result) == []


def test_stop_while_the_rest_is_written_adds_no_note():
    model = Model(lambda n: _broken(HALF) if n == 1 else (turn.cancel.set() or ModelTurn(content="migr", finish_reason="cancelled")))
    turn, _ = turn_for(model, [WORK])
    result = turn.run("How do I upgrade?")
    assert result.error == "cancelled" and result.text == HALF + "migr" and _notes(result) == []


def test_a_claim_in_the_first_part_is_checked_with_the_rest():
    """The checks read the whole answer; before, only the last piece."""
    result, model, _ = _play(_broken("I've sent the report to Sam by email. The "), ModelTurn(content="rest is easy.", finish_reason="stop"),
                             ModelTurn(content="Nothing was sent yet.", finish_reason="stop"), promise_guard=True)
    assert model.n == 3 and result.text == "Nothing was sent yet."
