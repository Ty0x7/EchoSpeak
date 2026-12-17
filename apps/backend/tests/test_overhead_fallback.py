"""The fixed overhead (system prompt + tool schemas) on the fallback branches: search-first (H1b) and Tasks (H2) on
main's instructions, without H1's trim.

The owner's decision: if the second live check of the H1 trim fails, ship search-first and Tasks
on today's instructions without the trim. H1's -2,500 bar does not apply here; this file holds these branches to
their own bar instead:
- **no net growth**: everything a turn sends except the Tasks checklist stays at or under main 973d0c8's, measured
  with the same estimate (MAIN_973D0C8). Search-first's 42-token rule is paid for by deferring read_output on the
  coding profile until a long result is saved;
- the Tasks rule and schema have the owner's own budget, at most 230 (tests/test_task_list.py, on the Tasks branch).

The bar is an ESTIMATE (characters / 4.2 for the prompt, / 3.85 for the tool JSON), not a tokenizer count; the real
counts are reported in the PR. The turns are built as the fixed-overhead measurement builds them (helpers from H1's
tests/test_fixed_overhead.py, which these branches don't have).
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import state, threads
from agent.lean import rooms
from agent.lean import runtime as lean_runtime
from agent.lean.provider import Endpoint
from agent.lean.toolbox import ToolResult
from config import config

# The default personality a fresh install copies to its data folder (agent/lean/soul_defaults.py).
SOUL = Path(__file__).resolve().parents[1] / "SOUL.md"
SYS_CHARS_PER_TOKEN = 4.2
TOOL_CHARS_PER_TOKEN = 3.85

# The measured requests (a request with a project, and one without).
REQUESTS = {"project": "In game/main.js, make step3 return x * 3 instead. Keep everything else.",
            "chat": "Fix the bug in my game so the screen is not black."}

# The prompt names the computer's kernel and home folder (agent/lean/prompt.py _environment, agent/lean/app_facts.py),
# and the file roots are under the home folder. They differ between machines (a CI runner's are longer), so the
# measurement pins them. The estimate counts characters only, and these have the lengths main 973d0c8 was measured
# with (MAIN_973D0C8): a 16-character kernel release and a 9-character home folder. The bar itself is unchanged.
PINNED_KERNEL = "6.8.0-10-generic"
PINNED_HOME = "/srv/user"


def estimate(system_prompt: str, tools: list[dict]) -> tuple[int, int]:
    return (round(len(system_prompt) / SYS_CHARS_PER_TOKEN),
            round(len(json.dumps(tools, ensure_ascii=False)) / TOOL_CHARS_PER_TOKEN))


@pytest.fixture
def owner_setup(tmp_path, monkeypatch, request):
    # The same computer on every machine (see PINNED_KERNEL): kernel, home folder and the default file roots under it.
    import platform
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "release", lambda: PINNED_KERNEL)
    monkeypatch.setenv("HOME", PINNED_HOME)
    monkeypatch.setattr(config, "file_tool_root", f"{PINNED_HOME}/Documents", raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [f"{PINNED_HOME}/Desktop"], raising=False)
    chats = threads.ThreadManager(tmp_path / "threads.json")
    monkeypatch.setattr(threads, "get_thread_manager", lambda: chats)
    room_store = rooms.RoomStore(tmp_path / "rooms.json")
    monkeypatch.setattr(rooms, "get_room_store", lambda: room_store)
    store = state.StateStore(tmp_path / "state")
    monkeypatch.setattr(state, "_state_store", store)
    # Outside any git checkout, as the harness evaluation's project folders are (no git section in the prompt).
    folder = Path(tempfile.mkdtemp(prefix="ovh-proj-", dir="/tmp"))
    request.addfinalizer(lambda: shutil.rmtree(folder, ignore_errors=True))
    (folder / "game").mkdir(parents=True)
    (folder / "game" / "main.js").write_text("".join(f"function step{i}(x) {{ return x + {i}; }}\n" for i in range(40)))
    import agent.projects
    manager = agent.projects.ProjectManager(tmp_path / "projects")
    project = manager.create_project(name="proj", workspace_root=str(folder), trust_state="trusted")
    monkeypatch.setattr(agent.projects, "get_project_manager", lambda: manager)
    monkeypatch.setattr(config, "assistant_mode", "unified", raising=False)
    # As at app start: the registry tools (web search, calculate, weather, ...).
    from agent.tool_registry import ToolRegistry
    from agent.tools import TOOL_METADATA, get_available_tools
    ToolRegistry.register_from_metadata(get_available_tools(), TOOL_METADATA)
    # A default install's switches: file writes and the terminal on (as in the harness evaluation).
    monkeypatch.setattr(config, "enable_system_actions", True, raising=False)
    monkeypatch.setattr(config, "allow_terminal_commands", True, raising=False)
    monkeypatch.setattr(config, "allow_file_write", True, raising=False)
    monkeypatch.setattr(lean_runtime.LeanSession, "_recall", lambda self, query, limit=8, **k: [])
    monkeypatch.setattr(lean_runtime.LeanSession, "_endpoint_for", lambda *a, **k: Endpoint(
        provider="localai", model="Qwen4-35B-A3B", base_url="http://127.0.0.1:1", api_key="", local=True))
    # find_tools by keywords only (the embedding model may or may not be installed here).
    from agent import semantic
    monkeypatch.setattr(semantic, "similarities", lambda *a, **k: None)
    return chats, store, project.id


def first_request(owner_setup, profile: str, message: str = ""):
    chats, store, project_id = owner_setup
    message = message or REQUESTS[profile]
    chat = chats.create_thread(title="t", source="web")
    if profile == "project":
        store.update_thread_state(chat.thread_id, active_project_id=project_id)
    session = lean_runtime.LeanSession(
        agent=SimpleNamespace(memory=SimpleNamespace(), _load_soul=lambda: SOUL.read_text(encoding="utf-8")),
        session_id=chat.thread_id, request_id="r", emit=lambda _e: None, cancel=threading.Event(), source="web",
        room=rooms.get_room_store().by_thread(chat.thread_id))
    assert session.environment == ("code" if profile == "project" else "chat")
    # What _run_execution decides from the request: the measured project request ("... instead") reads as a stated
    # change, so the memory-correction memory_save was offered in the 11.18.9 run; the chat request does not.
    from agent.lean import memory_quality
    scope = memory_quality.requested_scope(message)
    if scope and not memory_quality.explicit_write(message) and memory_quality.states_change(message):
        session._memory_correction_scope = scope
    # The answerer _run_execution picks for these environments.
    persona = session._code_persona() if profile == "project" else session._chat_persona()
    return session._build_turn(persona, message, history=[], depth=0)


# main 973d0c8 by the same estimate (system, tools), measured in a fresh worktree.
MAIN_973D0C8 = {"project": 4272 + 3526, "chat": 3624 + 3195}
TASKS = "task_list"
TASKS_BUDGET = 230   # the Tasks rule and schema, as sent (owner decision; tests/test_task_list.py)


def test_tasks_stays_in_its_own_budget(owner_setup):
    from agent.lean import task_list
    turn = first_request(owner_setup, "project")
    sent = [s for s in turn.toolbox.schemas() if s["function"]["name"] == TASKS]
    assert len(sent) == 1
    assert sum(estimate(task_list.RULE + "\n", sent)) <= TASKS_BUDGET


def without_tasks(turn) -> tuple[int, int]:
    """The turn's fixed part by the estimate, less the Tasks rule and schema when the turn has them (their own budget,
    owner decision). Each is taken out exactly once, as the turn sends it."""
    prompt, schemas = turn.system_prompt, turn.toolbox.schemas()
    listed = [s for s in schemas if s["function"]["name"] == TASKS]
    if listed:
        from agent.lean import task_list
        rule = task_list.RULE + "\n"
        assert prompt.count(rule) == 1 and len(listed) == 1
        prompt = prompt.replace(rule, "")
    return estimate(prompt, [s for s in schemas if s not in listed])


@pytest.mark.parametrize("profile", ["project", "chat"])
def test_no_net_growth_over_main(owner_setup, profile):
    """Owner decision: search-first and Tasks may ship without H1's trim. They don't grow the rest of the
    fixed part past main's: search-first pays for its rule (read_output waits on the coding profile)."""
    system, tools = without_tasks(first_request(owner_setup, profile))
    assert system + tools <= MAIN_973D0C8[profile], (
        f"{profile}: system {system} + tools {tools} = {system + tools} estimated tokens without Tasks; "
        f"main 973d0c8 sends {MAIN_973D0C8[profile]}")


def test_read_output_waits_on_the_coding_profile_until_a_result_is_saved(owner_setup):
    turn = first_request(owner_setup, "project")
    assert "read_output" in turn.toolbox.deferred
    assert "read_output" not in [s["function"]["name"] for s in turn.toolbox.schemas()]
    turn._shorten("terminal", "line of build output\n" * 3000, 2000, False)
    assert "read_output" not in turn.toolbox.deferred
    assert "read_output" in [s["function"]["name"] for s in turn.toolbox.schemas()]


def test_chat_lists_read_output_as_before(owner_setup):
    turn = first_request(owner_setup, "chat")
    assert "read_output" in [s["function"]["name"] for s in turn.toolbox.schemas()]
