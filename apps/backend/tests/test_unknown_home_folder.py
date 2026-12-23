"""`~name` of a user who doesn't exist, and the shell's `~-` and `~+`, are no home folder here. Working out where such a path
leads must not end the turn. No command runs: the terminal is a stub that records what it was given."""
from __future__ import annotations

import pytest

from agent.lean import secret_files
from tests.test_chat_grant_deletes import _play, _setup  # noqa: F401  (_setup is an autouse fixture)

COMMANDS = ["cd ~nobody-here && ls", "cd ~- && ls", "cd ~+ && ls", "cat ~nobody-here/a.txt", "cp a.txt ~nobody-here/b.txt",
            "echo x > ~nobody-here/a.txt", "sed -n 1,5p ~nobody-here/a.txt"]


@pytest.mark.parametrize("command", COMMANDS)
def test_a_command_with_an_unknown_home_folder_does_not_end_the_turn(monkeypatch, tmp_path, command):
    ran, _, _ = _play(monkeypatch, tmp_path, [("terminal", {"command": command}), ("terminal", {"command": "echo next"})], ["allow"] * 2)
    assert ran[-1] == "echo next"


@pytest.mark.parametrize("args", [{"command": "ls", "cwd": "~nobody-here"}, {"command": "rm -rf ~nobody-here/x"}])
def test_other_places_a_call_names_a_folder(monkeypatch, tmp_path, args):
    ran, _, _ = _play(monkeypatch, tmp_path, [("terminal", args), ("terminal", {"command": "echo next"})], ["deny"])
    assert ran[-1] == "echo next"


@pytest.mark.parametrize("tool", ["file_read", "file_write", "file_edit", "file_delete", "file_list"])
def test_a_file_tool_given_such_a_path(monkeypatch, tmp_path, tool):
    ran, _, _ = _play(monkeypatch, tmp_path, [(tool, {"path": "~nobody-here/a.txt", "content": "x", "old_text": "a", "new_text": "b"}),
                                              ("terminal", {"command": "echo next"})], ["deny"])
    assert ran[-1] == "echo next"


def test_a_secrets_file_named_from_there_still_counts(tmp_path):
    assert secret_files.secret_paths_in_command("cd ~nobody-here && cat .e*", base=tmp_path) == [".env"]
