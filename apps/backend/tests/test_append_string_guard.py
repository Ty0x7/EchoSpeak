"""file_write's `append`, read the way the tool reads it, by the overwrite guard (#178) and the approval card's preview.

Found by the independent reviewer of session s12's 6b.4 (13 December 2026). The tool's pydantic schema turns the string
"false" (or "0", "no", "off") into False and replaces the file whole. The overwrite check read the raw value, counted
"false" as an append and skipped itself; the preview showed the old text kept, with the new text added after it.
"""
from __future__ import annotations

import pytest

from agent.lean import file_changes, overwrite_scope
from agent.tools import FileWriteArgs, _tool_execution_context
from tests.test_overwrite_scope import FILES, _project, _run


@pytest.fixture(autouse=True)
def _permissions_on(monkeypatch):
    from config import config

    for name in ("permissions_enabled", "enable_system_actions", "allow_file_write"):
        monkeypatch.setattr(config, name, True, raising=False)


@pytest.mark.parametrize(("value", "appends"), [
    (False, False), ("false", False), ("False", False), ("0", False), (0, False), ("no", False), ("off", False),
    (True, True), ("true", True), ("1", True), (1, True), ("yes", True), ("on", True),
    ("sometimes", False), (None, False),  # the tool refuses these: nothing is written, so nothing is appended
])
def test_append_is_read_as_the_tool_reads_it(value, appends):
    assert overwrite_scope.write_appends({"append": value}) is appends
    try:
        tool = FileWriteArgs.model_validate({"path": "x", "content": "", "append": value}).append
    except Exception:  # noqa: BLE001
        tool = False
    assert tool is appends


@pytest.mark.parametrize("value", ["false", "0", "no", "off"])
def test_a_whole_file_write_spelled_as_a_string_is_still_checked(tmp_path, monkeypatch, value):
    root = _project(tmp_path)
    assert overwrite_scope.overwrite("file_write", {"path": "main.py", "content": "x = 1\n", "append": value}, root)
    out = _run(monkeypatch, root, "Write a short script that prints today's date.",
               [("file_write", {"path": "main.py", "content": "import datetime\n", "append": value})])
    assert len(out["blocked"]) == 1 and "main.py" in out["blocked"][0]
    assert out["text"]["main.py"] == FILES["main.py"]


def test_a_real_append_is_still_not_an_overwrite(tmp_path):
    root = _project(tmp_path)
    assert overwrite_scope.overwrite("file_write", {"path": "main.py", "content": "x = 1\n", "append": "true"}, root) is None


def test_the_preview_shows_the_write_the_tool_will_make(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "notes.txt").write_text("old line\n", encoding="utf-8")
    token = _tool_execution_context.set({"strict_scope": True, "project_root": str(root), "lean_runtime": True,
                                         "enforce_tools": True, "allowed_tool_names": ["file_write"]})
    try:
        replace = file_changes.proposed("file_write", {"path": "notes.txt", "content": "new\n", "append": "false"}, str(root))
        append = file_changes.proposed("file_write", {"path": "notes.txt", "content": "new\n", "append": True}, str(root))
    finally:
        _tool_execution_context.reset(token)
    assert replace["removed"] == 1 and replace["added"] == 1 and replace["total_lines"] == 1   # old line goes
    assert append["removed"] == 0 and append["added"] == 1 and append["total_lines"] == 2      # old line kept
