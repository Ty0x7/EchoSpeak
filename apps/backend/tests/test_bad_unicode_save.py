"""Half of a surrogate pair can't be written as UTF-8. It is replaced where text is saved, and what still can't be
saved is set aside: one bad record never stops the others."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from loguru import logger

from agent.query_journal import QueryJournal
from agent.state import StateStore

HALF, OTHER_HALF = "\ud83d", "\ude00"
BAD = f"café {HALF} 日本 {HALF}{OTHER_HALF} heron"
CLEAN = "café \ufffd 日本 😀 heron"


@pytest.fixture(autouse=True)
def _multi_writer(monkeypatch):
    monkeypatch.setenv("ECHOSPEAK_ALLOW_MULTI_WRITER", "1")


@pytest.fixture
def log():
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    yield lines
    logger.remove(sink)


def _say(store: StateStore, turn_id: str, text, **extra):
    return store.add_item(turn_id=turn_id, item_type="assistant_message", status="complete", session_id="chat-a",
                          payload={"text": text, **extra})


def _texts(store: StateStore, turn_id: str) -> list:
    return [item.payload.get("text") for item in store.list_items(turn_id)]


def test_a_reply_with_half_a_character_is_saved_and_the_next_ones_too(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    _say(store, turn.id, BAD, agent_name=f"Echo{HALF}")
    _say(store, turn.id, "second")

    reloaded = StateStore(tmp_path)
    # The running app shows what was saved, so the chat can be sent to the client as UTF-8.
    assert _texts(store, turn.id) == _texts(reloaded, turn.id) == ["hello", CLEAN, "second"]
    json.dumps(store.turn_projection(turn.id), ensure_ascii=False, default=str).encode("utf-8")
    assert [event.payload.get("text") for event in reloaded._events][-2:] == [CLEAN, "second"]
    hits = reloaded.search_messages("heron")
    assert len(hits) == 1 and hits[0]["agent"] == "Echo\ufffd" and "日本 😀" in hits[0]["snippet"]


def test_tool_runs_and_executions_with_half_a_character_are_saved(tmp_path: Path):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    run = store.create_tool_run(turn_id=turn.id, tool_name="terminal", session_id="chat-a",
                                canonical_arguments={"command": BAD})
    store.finish_tool_run(run.id, {"success": True, "status": "complete", "output": BAD})
    assert store.update_execution(turn.id, response_preview=BAD).response_preview == CLEAN

    reloaded = StateStore(tmp_path)
    saved = reloaded.get_tool_run(run.id)
    assert saved.canonical_arguments == {"command": CLEAN} and saved.outcome["output"] == CLEAN
    assert reloaded.get_execution(turn.id).response_preview == CLEAN


def test_ordinary_text_is_saved_unchanged(tmp_path: Path):
    text = "naïve 😀 日本 \ufffd \x00 \\ud83d"
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    _say(store, turn.id, text)
    assert _texts(StateStore(tmp_path), turn.id) == ["hello", text]


def test_an_event_that_can_not_be_saved_is_set_aside(tmp_path: Path, log):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="hello")
    with pytest.raises((TypeError, ValueError)):
        _say(store, turn.id, "private words", extra=object())
    _say(store, turn.id, "second")
    _say(store, turn.id, "third")

    reloaded = StateStore(tmp_path)
    assert _texts(reloaded, turn.id) == ["hello", "second", "third"]
    assert [event.payload.get("text") for event in reloaded._events][-2:] == ["second", "third"]
    assert len([line for line in log if "event" in line and "set aside" in line]) == 1
    assert not any("private words" in line for line in log)


def test_a_record_that_can_not_be_saved_does_not_stop_the_others(tmp_path: Path, log):
    store = StateStore(tmp_path)
    turn = store.create_execution(thread_id="chat-a", query="private words")
    with pytest.raises((TypeError, ValueError)):
        store.update_execution(turn.id, metadata={"bad": object()})
    for number in range(3):
        store.create_execution(thread_id=f"other-{number}", query="fine")
    assert len(StateStore(tmp_path).list_executions()) == 4
    assert len([line for line in log if "set aside" in line]) == 1
    assert not any("private words" in line for line in log)

    # Once it can be saved again, it is.
    store.update_execution(turn.id, metadata={"good": 1})
    assert StateStore(tmp_path).get_execution(turn.id).metadata == {"good": 1}


def test_shared_json_state_with_half_a_character_is_saved(tmp_path: Path):
    store = StateStore(tmp_path)
    store._write_json(tmp_path / "coordination-test.json", {"note": BAD})
    assert json.loads((tmp_path / "coordination-test.json").read_text(encoding="utf-8")) == {"note": CLEAN}


def test_the_stream_journal_keeps_the_run_going(tmp_path: Path, log):
    journal = QueryJournal(tmp_path / "streams.sqlite3")
    journal.claim("run", "chat-a", "x")
    journal.append("run", {"type": "content", "text": BAD})
    journal.append("run", {"type": "content", "text": "private words", "bad": object()})
    journal.append("run", {"type": "final", "text": "done"})
    events = journal.read("run", 0)
    assert [event["text"] for event in events] == [CLEAN, "done"]
    (json.dumps(events, ensure_ascii=False)).encode("utf-8")
    assert any("set aside" in line for line in log) and not any("private words" in line for line in log)


def test_a_long_tool_output_with_half_a_character_is_kept_whole(tmp_path: Path, monkeypatch):
    import config
    from agent.lean import tool_outputs

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    ref = tool_outputs.save("chat-a", "safe_web_fetch", BAD, untrusted=True)
    item, text = tool_outputs.load(ref, "chat-a")
    assert text == CLEAN and item["chars"] == len(CLEAN)


def test_a_tool_result_with_half_a_character_reaches_the_model_as_readable_text():
    from agent.lean.provider import ModelTurn, ToolCall
    from tests.test_lean_runtime import ScriptedClient, _toolbox, _turn

    client = ScriptedClient([ModelTurn(tool_calls=[ToolCall("c1", "lookup", "{}")]), ModelTurn(content="Done.")])
    _turn(client, _toolbox({"lookup": lambda args: BAD}), []).run("look it up")
    results = [message["content"] for message in client.calls[-1] if message.get("role") == "tool"]
    assert len(results) == 1 and CLEAN in results[0]


def _client(monkeypatch, provider: str, respond):
    import httpx
    from agent.lean import window
    from agent.lean.provider import ChatClient, Endpoint

    monkeypatch.setattr(window, "_fetch_ollama", lambda base, model: 0)  # never the real Ollama
    local = provider == "ollama"
    client = ChatClient(Endpoint("http://127.0.0.1:11434/v1" if local else "https://models.example/v1",
                                 "" if local else "key", "fixture", provider, local))
    client._http.close()
    client._http = httpx.Client(base_url=client.endpoint.base_url, transport=httpx.MockTransport(respond))
    return client


def test_a_reply_with_half_a_character_does_not_stop_the_next_step(monkeypatch):
    """The model says it, then calls a tool: its own words go back to it in the next request."""
    import httpx
    from tests.test_lean_runtime import _toolbox, _turn

    def stream(*deltas, finish):
        chunks = [{"choices": [{"delta": delta}]} for delta in deltas] + [{"choices": [{"delta": {}, "finish_reason": finish}]}]
        return httpx.Response(200, content="".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks).encode())

    requests: list[dict] = []

    def respond(request):
        requests.append(json.loads(request.content.decode("utf-8")))
        if len(requests) > 1:
            return stream({"content": "Done."}, finish="stop")
        # An emoji split over two chunks, and a half that never gets its other one.
        call = {"index": 0, "id": "c1", "function": {"name": "lookup", "arguments": "{}"}}
        return stream({"content": f"Herons {HALF}"}, {"content": f"{OTHER_HALF} and {HALF}"}, {"content": " more"},
                      {"tool_calls": [call]}, finish="tool_calls")

    events: list[dict] = []
    result = _turn(_client(monkeypatch, "ollama", respond), _toolbox({"lookup": lambda args: "found"}), events).run("look it up")
    assert result.success and result.text.endswith("Done.")
    said = [message["content"] for message in requests[1]["messages"] if message["role"] == "assistant"]
    assert said == ["Herons 😀 and \ufffd more"]
    # The words shown while they stream are whole too.
    assert "".join(event["data"] for event in events if event["type"] == "agent_token").startswith("Herons 😀 and \ufffd more")


@pytest.mark.parametrize("provider", ["ollama", "openai", "anthropic"])
def test_every_kind_of_request_can_be_sent(monkeypatch, provider):
    import httpx
    from agent.lean.provider import ProviderError

    sent: list[str] = []

    def respond(request):
        sent.append(request.content.decode("utf-8"))
        return httpx.Response(500, content=b"stop here")

    messages = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": BAD}, {"role": "user", "content": "go on"}]
    with pytest.raises(ProviderError):
        _client(monkeypatch, provider, respond).stream_turn(messages)
    assert len(sent) == 1 and CLEAN in sent[0] and messages[1]["content"] == BAD
