"""The terminal says once, in the backend's words, that the settings file itself has a problem."""

import asyncio

from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from echospeak_cli import control
from test_layout_matrix import make_tui

DAMAGED = {"key": "settings_file", "message": "Your settings file was damaged."}
NO_KEY = {"key": "cloud.api_key", "message": "Add a key."}


def test_a_damaged_settings_file_is_said_once_and_again_when_it_comes_back(monkeypatch):
    answers = [[NO_KEY, DAMAGED], [DAMAGED], [NO_KEY], [DAMAGED]]
    said = []
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        tui, _ = make_tui()
        monkeypatch.setattr(control, "refresh_schema", lambda client: None)
        monkeypatch.setattr(control, "settings_answer",
                            lambda client: {"settings": {"voice_read_aloud": True}, "issues": answers[0]})
        tui.note = lambda text, *a, **k: said.append(text)
        for expected in (1, 1, 1, 2):
            asyncio.run(tui._load_settings())
            answers.pop(0)
            assert said == [DAMAGED["message"]] * expected
        assert tui.settings == {"voice_read_aloud": True}


def test_an_older_backend_without_issues_has_no_notice():
    assert control.settings_notice({}) == control.settings_notice({"issues": None}) == ""
