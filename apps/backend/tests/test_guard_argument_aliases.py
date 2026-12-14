"""#324: every name a file tool accepts for its target reaches the guards and the secret mask under the name they read.

Found by the independent reviewer of session s12's #323 fix (13 December 2026). The file tools' own schemas accept
more names than the toolbox renamed: file_write {"file": …}, file_delete {"dir": …} and file_copy {"to": …} acted on a
file the overwrite guard, the removal guard and the approval card's preview never saw. file_read {"file": ".env"} came
back with its values shown, because the secret mask reads only path.
"""
from __future__ import annotations

import json
import threading

import pytest

from agent.lean import file_changes, overwrite_scope, policy, removal_scope
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox
from agent.tools import _tool_execution_context

REGISTRY_FILE_TOOLS = ("file_write", "file_copy", "file_move", "file_delete")


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    from config import config

    for name in ("enable_system_actions", "allow_file_write"):
        monkeypatch.setattr(config, name, True, raising=False)
    monkeypatch.setattr(policy, "audit", lambda *a, **kw: None)


@pytest.fixture
def box():
    from agent.tool_registry import ToolRegistry
    from agent.tools import TOOL_METADATA, get_available_tools

    ToolRegistry.register_from_metadata(get_available_tools(), TOOL_METADATA)  # as at app start (agent/core.py)
    return Toolbox(toolsets=["core"], session_id="t")


def _schema(box, name):
    return box.entries[name].func.args_schema


def _choices(field):
    return [c for c in (getattr(getattr(field, "validation_alias", None), "choices", None) or []) if isinstance(c, str)]


def test_every_name_a_file_tool_accepts_reaches_the_name_it_accepts_first(box):
    walked = 0
    for name in REGISTRY_FILE_TOOLS:
        assert name in box.entries and name not in box.native
        schema = _schema(box, name)
        for key, field in schema.model_fields.items():
            names = _choices(field)
            for other in names[1:]:
                raw = {**{_choices(f)[0]: f"{k}-value" for k, f in schema.model_fields.items()
                          if f.is_required() and k != key and _choices(f)}, other: "target"}
                _, args = box.normalize_call(name, dict(raw))
                assert args.get(names[0]) == "target" and other not in args, (name, other)
                # The tool reads the same value from either spelling: the guards now read what the tool acts on.
                assert getattr(schema.model_validate(raw), key) == getattr(schema.model_validate(args), key)
                walked += 1
    assert walked >= 10


@pytest.mark.parametrize(("name", "args", "key"), [
    ("file_write", {"file": "main.py", "content": "x"}, "path"),
    ("file_write", {"filepath": "main.py", "content": "x"}, "path"),
    ("file_delete", {"file": "notes"}, "path"), ("file_delete", {"filepath": "notes"}, "path"),
    ("file_delete", {"dir": "notes"}, "path"), ("file_delete", {"folder": "notes"}, "path"),
    ("file_copy", {"src": "a.txt", "dest": "b.txt"}, "dst"), ("file_copy", {"src": "a.txt", "to": "b.txt"}, "dst"),
    ("file_move", {"from": "a.txt", "to": "b.txt"}, "dst"), ("file_read", {"file": ".env"}, "path"),
    ("file_read", {"filepath": ".env"}, "path"),
])
def test_the_spellings_the_review_found(box, name, args, key):
    _, normalized = box.normalize_call(name, dict(args))
    assert normalized.get(key)


def test_a_name_already_given_is_never_overridden(box):
    _, args = box.normalize_call("file_write", {"path": "a.md", "file": "b.md", "content": "x"})
    assert args["path"] == "a.md"
    _, args = box.normalize_call("file_read", {"path": "a.md", "file": ".env"})
    assert args["path"] == "a.md"


@pytest.mark.parametrize("blank", ["", None])
def test_an_empty_name_counts_as_not_given(box, blank, tmp_path):
    # Found in review of e9dc44c: the native file_read opens `path or file`, so {"path": "", "file": ".env"} read .env.
    _, args = box.normalize_call("file_read", {"path": blank, "file": ".env"})
    assert args["path"] == ".env" and "file" not in args
    root = tmp_path / "proj"
    root.mkdir()
    (root / "main.py").write_text("def main():\n    return 41\n")
    _, write = box.normalize_call("file_write", {"path": blank, "file": "main.py", "content": "x = 1\n"})
    assert write["path"] == "main.py" and overwrite_scope.overwrite("file_write", write, root) is not None
    assert _schema(box, "file_write").model_validate(write).path == "main.py"   # the tool writes what was checked


def test_the_guards_see_the_target_under_any_spelling(box, tmp_path):
    root = tmp_path / "proj"
    (root / "notes").mkdir(parents=True)
    (root / "main.py").write_text("def main():\n    return 41\n")
    (root / "notes" / "keep.md").write_text("keep\n")
    (root / "a.txt").write_text("a\n")
    (root / "b.txt").write_text("b\n")
    _, write = box.normalize_call("file_write", {"file": "main.py", "content": "x = 1\n"})
    assert overwrite_scope.overwrite("file_write", write, root) is not None             # replacing main.py is checked
    _, delete = box.normalize_call("file_delete", {"dir": "notes"})
    assert removal_scope.removal("file_delete", delete, root) is not None               # removing notes/ is checked
    _, copy = box.normalize_call("file_copy", {"src": "a.txt", "to": "b.txt"})
    assert overwrite_scope.overwrite("file_copy", copy, root) is not None               # copying over b.txt is checked
    token = _tool_execution_context.set({"strict_scope": True, "project_root": str(root), "lean_runtime": True,
                                         "enforce_tools": True, "allowed_tool_names": list(REGISTRY_FILE_TOOLS)})
    try:
        preview = file_changes.proposed("file_write", write, str(root))
    finally:
        _tool_execution_context.reset(token)
    assert preview and preview["op"] == "write" and preview["removed"] == 2              # the card shows main.py's lines go


@pytest.mark.parametrize("spelling", [{"file": ".env"}, {"filepath": ".env"}, {"path": "", "file": ".env"},
                                      {"path": None, "file": ".env"},
                                      # Found in review of f1ba448: native arguments are not type-checked, and the
                                      # tool falls through any falsy path to file.
                                      {"path": False, "file": ".env"}, {"path": 0, "file": ".env"},
                                      {"path": [], "file": ".env"}, {"path": {}, "file": ".env"}])
def test_a_secrets_file_read_as_file_comes_back_masked(spelling):
    secret = "sk-live-4f9a1c7e2b"
    reads = {}

    def read(args):
        # As the real file_read (agent/lean/coding.py): it opens `path or file`.
        reads["opened"] = args.get("path") or args.get("file") or ""
        if reads["opened"] != ".env":
            return "Error: not found"
        return f"API_KEY={secret}\nDEBUG=true\n"

    stub = NativeTool("file_read", "Read a file", {"type": "object", "properties": {"path": {"type": "string"}}}, read)
    box = Toolbox(toolsets=["core"], extra_tools=[stub], session_id="chat")  # file_read is native, as in the runtime
    box.native["file_read"] = stub
    acting = []

    class Model:
        def stream_turn(self, messages, tools=None, **kwargs):
            acting.append(json.dumps(messages))
            if len(acting) == 1:
                return ModelTurn(tool_calls=[ToolCall("a", "file_read", json.dumps(spelling))])
            return ModelTurn(content="It sets an API key.")

    turn = LeanTurn(client=Model(), persona=AgentPersona(id="echo", name="Echo"), system_prompt="t", history=[],
                    toolbox=box, session_id="chat", request_id="r", execution_id="e", emit=lambda e: None,
                    cancel=threading.Event(), persist_tool_runs=False)
    turn.run("What does .env set?")
    assert reads.get("opened") == ".env"                     # the tool opened the secrets file
    assert secret not in acting[-1] and "API_KEY" in acting[-1]   # and the model saw it masked


def test_the_mask_hides_a_secrets_file_whatever_name_the_call_used():
    from agent.lean.secret_files import guard_output

    out = "Read 30 of 30 chars from .env\nAPI_KEY=sk-live-4f9a1c7e2b\n"
    for args in ({"path": ".env"}, {"file_path": ".env"}, {"file": ".env"}, {"filepath": ".env"},
                 {"filename": ".env"}, {"path": False, "file": ".env"}, {"path": 0, "file": ".env"}):
        assert "sk-live-4f9a1c7e2b" not in guard_output("file_read", args, out), args
    assert guard_output("file_read", {"path": "notes.md"}, out) == out      # an ordinary file is shown as it is
