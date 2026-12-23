"""/settle: say whether an action with an unknown outcome worked, so later changes can go on."""
from __future__ import annotations

import pytest
from prompt_toolkit.keys import Keys

from echospeak_cli import control
from echospeak_cli.client import ApiError
from echospeak_cli.tui import blocks as B
from echospeak_cli.tui.commands import COMMANDS, lookup
from test_sessions import RecordingClient, press, session, settle

WORK = {"id": "work-1", "status": "unknown", "revision": 4, "session_id": "t-models", "objective": "Import the list",
        "unclear": "Running `python import.py`"}


class Client(RecordingClient):
    def __init__(self, works, elsewhere=()):
        super().__init__()
        self.works, self.elsewhere, self.posted = list(works), list(elsewhere), []

    def get(self, path, **params):
        if path == "/lean/work":
            return {"works": self.works if params.get("session_id") else [*self.works, *self.elsewhere]}
        return super().get(path, **params)

    def post(self, path, body=None):
        self.posted.append((path, body))
        return {"status": "ready"}


def _said(tui) -> str:
    return " ".join(str(getattr(b, "text", "")) for b in tui.transcript if isinstance(b, B.Note))


def _play(client, *keys):
    seen = {}

    async def go(tui):
        tui._dispatch("/settle")
        await settle(tui)
        seen["dialog"] = tui.dialog
        if keys:
            tui.dialog.opened_at = 0   # the guard against keys typed before the card appeared
            press(tui, *keys)
            await settle(tui)
        seen["said"] = _said(tui)
    session(go, client)
    return seen


@pytest.mark.parametrize("key, words", [("y", "it worked"), ("n", "it didn't work")])
def test_one_key_settles_it(key, words):
    client = Client([WORK])
    seen = _play(client, key)
    assert "python import.py" in " ".join(text for _, text in seen["dialog"].body)
    assert client.posted == [("/lean/work/work-1", {"action": "ready", "revision": 4, "session_id": "t-models",
                                                    "reconciliation": f"The owner checked: {words}."})]
    assert "go on" in seen["said"]


def test_leaving_it_changes_nothing():
    client = Client([WORK])
    seen = _play(client, Keys.Escape)
    assert client.posted == [] and "/settle" in seen["said"]


def test_nothing_to_settle():
    client = Client([{**WORK, "status": "completed"}])
    seen = _play(client)
    assert seen["dialog"] is None and client.posted == [] and "nothing" in seen["said"].lower()


def test_an_action_from_another_chat_is_found_when_this_one_has_none():
    other = {**WORK, "id": "work-2", "session_id": "t-pong"}
    assert [w["id"] for w in control.unsettled(Client([], [other]), "t-models")] == ["work-2"]
    assert [w["id"] for w in control.unsettled(Client([WORK], [other]), "t-models")] == ["work-1"]


def test_the_command_waits_for_the_turn_to_end():
    command = lookup("/settle", COMMANDS)
    assert command and not command.live   # until then the work is still running and can't be settled


class _Plain:
    """The plain prompt, as main.py's commands use it."""

    def __init__(self, client, *answers):
        import io

        from echospeak_cli.render import Renderer
        from echospeak_cli.repl import App, Out

        self.text, given = io.StringIO(), list(answers)

        def ask(_prompt):
            if not given:
                raise EOFError
            return given.pop(0)

        self.app = App(client, Renderer(), Out(self.text), interactive=True, ask=ask)
        self.app.session = {"thread_id": "t-models"}


@pytest.mark.parametrize("answers, posted", [(("what", "n"), ["The owner checked: it didn't work."]), (("y",), ["The owner checked: it worked."]), ((), [])])
def test_the_plain_prompt_has_it_too(answers, posted):
    from echospeak_cli.main import slash

    client = Client([WORK])
    plain = _Plain(client, *answers)
    assert slash(plain.app, "/settle")
    assert [body["reconciliation"] for _, body in client.posted] == posted
    assert "python import.py" in plain.text.getvalue()


def test_a_refused_answer_is_shown():
    class Changed(Client):
        def post(self, path, body=None):
            raise ApiError(409, "Work changed; refresh before deciding")

    plain = _Plain(Changed([WORK]), "y")
    from echospeak_cli.main import slash

    slash(plain.app, "/settle")
    assert "Work changed" in plain.text.getvalue()
