"""Long tool results are kept whole behind a chat-scoped handle instead of being cut."""
import json
import threading

import pytest

from agent.lean import policy, tool_outputs
from agent.lean.loop import LeanTurn
from agent.lean.personas import AgentPersona
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(tool_outputs, "root", lambda: tmp_path / "outputs")
    monkeypatch.setattr(policy, "_secret_values", lambda: [])


LOG = "\n".join(f"line {n}: {'ERROR disk full' if n == 4321 else 'ok'}" for n in range(1, 6001))


def test_slices_and_search_reach_the_middle_a_cut_would_lose():
    ref = tool_outputs.save("chat", "terminal", LOG, untrusted=False)
    shown = tool_outputs.preview(LOG, ref, 14000)
    assert "line 4321" not in shown and ref in shown and len(shown) < 14400
    assert "4321: line 4321: ERROR disk full" in tool_outputs.read("chat", {"id": ref, "query": "error"})
    part = tool_outputs.read("chat", {"id": ref, "offset": 100, "length": 50})
    assert "characters 100–150" in part and "Next: offset 150" in part


def github_directory_output(count=100, directory="docs"):
    from agent.safe_web_retrieval import SafePageResult

    repo = "https://api.github.com/repos/example/project"
    url = f"{repo}/contents/{directory}?ref=release"
    rows = []
    for i in range(count):
        name = {5: "005-échantillon.md", 81: "081-café-workflow.md"}.get(i, f"{i:03}-notes.md")
        path = f"{directory}/{name}"
        api_url = f"{repo}/contents/{path}?ref=release"
        html_url = f"https://github.com/example/project/blob/release/{path}"
        rows.append({"name": name, "path": path, "type": "dir" if i == 0 else "file", "size": i * 43,
                     "sha": f"{i:040x}", "url": api_url, "html_url": html_url,
                     "git_url": f"{repo}/git/blobs/{i:040x}", "download_url": html_url,
                     "_links": {"self": api_url, "git": f"{repo}/git/blobs/{i:040x}", "html": html_url}})
    output = SafePageResult(url=url, final_url=url, status_code=200, content_type="application/json",
                            text=json.dumps(rows, indent=2, ensure_ascii=False)[:24000], json_ld=[rows],
                            retrieved_at=1.0, metadata={"pagination": "one response"}).tool_text()
    return output + '\nquality={"status":"ok"}\nnote=Check this branch before citing.\nsource_id=synthetic-source', rows


def test_github_directory_projection_is_bounded_and_can_reopen_exact_entries():
    raw, rows = github_directory_output()
    ref = tool_outputs.save("chat", "safe_web_fetch", raw, untrusted=True, execution_id="turn",
                            project_root="/project-a", authority="project-a")
    shown = tool_outputs.preview(raw, ref, 14000, tool="safe_web_fetch", objective="workflow")
    assert len(shown) < 4000 and "of 100 entries in this response" in shown
    assert "https://api.github.com/repos/example/project/contents/docs?ref=release" in shown
    assert '"pagination": "one response"' in shown
    assert 'quality={"status":"ok"}' in shown and "Check this branch before citing." in shown
    assert "source_id=synthetic-source" in shown and "download_url" not in shown
    assert f"is saved as {ref}:" in shown[:180] and "read_output" in shown
    entry = next(line for line in shown.splitlines() if "workflow.md" in line)
    offset, length = map(int, entry.rsplit("@", 1)[1].split(":"))
    box = Toolbox(toolsets=["none"], session_id="chat")
    box.native.update(safe_web_fetch=NativeTool("safe_web_fetch", "Fetch", {}, lambda args: raw),
                      read_output=tool_outputs.tool("chat"))
    turn = LeanTurn(client=None, persona=AgentPersona(id="echo", name="Echo"), system_prompt="t", history=[], toolbox=box,
                    session_id="chat", request_id="r", execution_id="turn", emit=lambda e: None, cancel=threading.Event(),
                    persist_tool_runs=False)
    authority = "project-a"
    turn.bind_output_access(lambda: authority)
    read = box.native["read_output"].func
    wrapped = policy.wrap_untrusted("safe_web_fetch", shown)
    cleared = turn._clear_note({"name": "safe_web_fetch", "content": wrapped}, 250, "trimmed")
    assert ref in cleared and [row["id"] for row in tool_outputs.saved_in("chat", access=turn.output_access)] == [ref]
    excerpt = read({"id": ref, "offset": offset, "length": length})
    assert json.loads(excerpt.split("\n", 1)[1]) == rows[81]
    assert tool_outputs.load(ref, "chat", access=turn.output_access)[1] == raw
    assert policy.is_untrusted_source("read_output", None, {"id": ref})
    with pytest.raises(PermissionError):
        tool_outputs.read("chat", {"id": ref})
    with pytest.raises(PermissionError):
        tool_outputs.read("other-chat", {"id": ref}, access=turn.output_access)
    box.native.pop("safe_web_fetch")
    with pytest.raises(PermissionError):
        read({"id": ref})
    box.native["safe_web_fetch"] = NativeTool("safe_web_fetch", "Fetch", {}, lambda args: raw)
    authority = "project-b"
    with pytest.raises(PermissionError):
        read({"id": ref})


def test_directory_projection_falls_back_for_unrecognized_or_incomplete_evidence():
    raw, _ = github_directory_output()
    ref = tool_outputs.save("chat", "safe_web_fetch", raw, untrusted=True)
    for result in (raw.replace("api.github.com", "example.com"), raw[:18000],
                   raw.replace('"type": "file"', '"type": []', 1)):
        assert tool_outputs.preview(result, ref, 14000, tool="safe_web_fetch") == tool_outputs.preview(result, ref, 14000)
    assert tool_outputs.preview(raw, ref, 14000, tool="terminal") == tool_outputs.preview(raw, ref, 14000)
    assert tool_outputs.preview(raw, ref, 100, tool="safe_web_fetch") == tool_outputs.preview(raw, ref, 100)


def test_outputs_stay_in_their_chat_and_reject_bad_ids():
    ref = tool_outputs.save("chat", "terminal", LOG, untrusted=False)
    with pytest.raises(PermissionError):
        tool_outputs.read("other-chat", {"id": ref})
    with pytest.raises(ValueError):
        tool_outputs.read("chat", {"id": "../../secrets"})


def test_reopened_web_text_is_still_outside_content():
    web = tool_outputs.save("chat", "safe_web_fetch", "page", untrusted=True)
    local = tool_outputs.save("chat", "file_read", "notes", untrusted=False)
    assert policy.is_untrusted_source("read_output", None, {"id": web})
    assert not policy.is_untrusted_source("read_output", None, {"id": local})
    assert policy.is_untrusted_source("read_output", None, {"id": "out-" + "0" * 24})  # unknown counts as outside


def test_loop_saves_long_results_and_the_agent_can_read_them_back():
    big = NativeTool("dump_log", "Print the log", {"type": "object", "properties": {}}, lambda args: LOG)
    box = Toolbox(toolsets=["core"], extra_tools=[big, tool_outputs.tool("chat")], session_id="chat")
    box.native["dump_log"] = big
    seen = []

    class Model:
        def stream_turn(self, messages, **kwargs):
            seen.append(messages[-1]["content"])
            if len(seen) == 1:
                return ModelTurn(tool_calls=[ToolCall("a", "dump_log", "{}")])
            if len(seen) == 2:
                ref = seen[-1].split("is saved as ")[1].split(":")[0]
                return ModelTurn(tool_calls=[ToolCall("b", "read_output", json.dumps({"id": ref, "query": "ERROR"}))])
            return ModelTurn(content="Line 4321 says the disk is full.")

    LeanTurn(client=Model(), persona=AgentPersona(id="echo", name="Echo"), system_prompt="t", history=[], toolbox=box,
             session_id="chat", request_id="r", execution_id="e", emit=lambda e: None, cancel=threading.Event(),
             persist_tool_runs=False).run("What failed?")
    assert "is saved as out-" in seen[1] and len(seen[1]) < 15000
    assert "4321: line 4321: ERROR disk full" in seen[2]


def test_cleared_old_results_get_a_handle_instead_of_vanishing():
    box = Toolbox(toolsets=["core"], extra_tools=[tool_outputs.tool("chat")], session_id="chat")
    turn = LeanTurn(client=None, persona=AgentPersona(id="echo", name="Echo"), system_prompt="t", history=[], toolbox=box,
                    session_id="chat", request_id="r", execution_id="e", emit=lambda e: None, cancel=threading.Event(),
                    persist_tool_runs=False)
    note = turn._clear_note({"role": "tool", "name": "file_read", "content": "x" * 3000}, 500, "older tool output cleared")
    ref = note.split("saved as ")[1].split(",")[0]
    assert len(note) < 650 and tool_outputs.load(ref, "chat")[1] == "x" * 3000


# ── a guessed ID gets the real ones (owner session f75dae98, 18 November 2026: invented out-84652f9e09137b6a) ──
def test_a_guessed_id_is_answered_with_this_chats_real_outputs():
    real = tool_outputs.save("chat", "web_search", LOG, untrusted=True)
    tool_outputs.save("other-chat", "terminal", LOG, untrusted=False)
    for guess in ("out-84652f9e09137b6a", "out-" + "0" * 24, "out-50ca3488f69bf533185ac22eca038ac3899c7fc7b1fe1e55cc88af9cfd54480c"):
        with pytest.raises(ValueError) as err:
            tool_outputs.read("chat", {"id": guess})
        said = str(err.value)
        assert real in said and "web_search" in said      # the real ID, and what it holds
        assert said.count("out-") == 1 + (guess in said)  # never another chat's outputs
    # A path-like ID is still refused before anything is looked up.
    with pytest.raises(ValueError):
        tool_outputs.read("chat", {"id": "../../secrets"})


def test_a_guessed_id_in_a_chat_with_no_saved_outputs_says_so():
    with pytest.raises(ValueError) as err:
        tool_outputs.read("empty-chat", {"id": "out-84652f9e09137b6a"})
    assert "no saved outputs" in str(err.value) and "out-" not in str(err.value).replace("out-…", "").replace("out-84652f9e09137b6a", "")


def test_continuation_refs_require_session_execution_and_project(tmp_path, monkeypatch):
    monkeypatch.setattr(tool_outputs, "root", lambda: tmp_path)
    scoped = tool_outputs.save("chat", "terminal", "sample", untrusted=True,
                               execution_id="turn", project_root="/example")
    tool_outputs.save("chat", "terminal", "older", untrusted=False)
    assert tool_outputs.continuation_refs("chat", "turn", "/example") == [scoped]
    assert tool_outputs.continuation_refs("chat", "other", "/example") == []
    assert tool_outputs.continuation_refs("chat", "turn", "/other") == []
    assert tool_outputs.continuation_refs("other", "turn", "/example") == []
    assert tool_outputs.is_untrusted(scoped, "chat")


def test_known_handle_requires_the_current_authority_and_tool():
    big = NativeTool("file_read", "Read", {"type": "object"}, lambda args: "")
    terminal = NativeTool("terminal", "Run", {"type": "object"}, lambda args: "")
    box = Toolbox(toolsets=["none"], extra_tools=[big, terminal, tool_outputs.tool("chat")], session_id="chat")
    box.native.update(file_read=big, terminal=terminal)
    turn = LeanTurn(client=None, persona=AgentPersona(id="echo", name="Echo"), system_prompt="t", history=[], toolbox=box,
                    session_id="chat", request_id="r", execution_id="current", emit=lambda e: None, cancel=threading.Event(),
                    persist_tool_runs=False)
    authority = "owner-and-project-a"
    turn.bind_output_access(lambda: authority)
    read = box.native["read_output"].func
    scoped = tool_outputs.save("chat", "file_read", "synthetic", untrusted=False, execution_id="prior",
                               authority=authority, reusable=True)
    other_project = tool_outputs.save("chat", "file_read", "other", untrusted=False, execution_id="prior",
                                     authority="owner-and-project-b", reusable=True)
    prior_shell = tool_outputs.save("chat", "terminal", "prior", untrusted=False, execution_id="prior", authority=authority)
    shell = tool_outputs.save("chat", "terminal", "current", untrusted=False, execution_id="current", authority=authority)
    legacy = tool_outputs.save("chat", "file_read", "legacy", untrusted=False)
    legacy_meta = tool_outputs.root() / f"{legacy}.json"
    legacy_body = tool_outputs.root() / f"{legacy}.txt"
    original = legacy_meta.read_bytes(), legacy_body.read_bytes()
    assert set(json.loads(original[0])) == {"id", "session_id", "tool", "untrusted", "at", "chars"}

    assert "synthetic" in read({"id": scoped})
    assert "current" in read({"id": shell})
    for unavailable in (other_project, prior_shell, legacy):
        with pytest.raises(PermissionError):
            read({"id": unavailable})
    box.native.pop("file_read")
    with pytest.raises(PermissionError):
        read({"id": scoped})
    box.native["file_read"] = big
    with pytest.raises(ValueError) as error:
        read({"id": "out-abc"})
    assert scoped in str(error.value) and all(ref not in str(error.value) for ref in (other_project, prior_shell, legacy))
    authority = "changed-policy"
    with pytest.raises(PermissionError):
        read({"id": scoped, "authority": "owner-and-project-a"})
    assert tool_outputs.load(legacy, "chat")[1] == "legacy"
    assert (legacy_meta.read_bytes(), legacy_body.read_bytes()) == original


def test_trimming_a_reopened_result_keeps_its_original_handle():
    source = NativeTool("file_read", "Read", {"type": "object"}, lambda args: "")
    box = Toolbox(toolsets=["none"], session_id="chat")
    box.native.update(file_read=source, read_output=tool_outputs.tool("chat"))
    turn = LeanTurn(client=None, persona=AgentPersona(id="echo", name="Echo"), system_prompt="t", history=[], toolbox=box,
                    session_id="chat", request_id="r", execution_id="current", emit=lambda e: None, cancel=threading.Event(),
                    persist_tool_runs=False)
    turn.bind_output_access(lambda: "synthetic-authority")
    ref = tool_outputs.save("chat", "file_read", LOG, untrusted=False, execution_id="current",
                            authority="synthetic-authority")
    result = box.run("read_output", {"id": ref, "query": "line"})
    assert result.ok

    shortened = turn._shorten("read_output", result.output, 500, False)
    cleared = turn._clear_note({"name": "read_output", "content": result.output}, 250, "trimmed")
    assert ref in shortened and ref in cleared
    assert [row["id"] for row in tool_outputs.saved_in("chat", access=turn.output_access)] == [ref]

    earlier_copy = tool_outputs.save("chat", "read_output", "old excerpt", untrusted=False,
                                     execution_id="current", authority="synthetic-authority")
    with pytest.raises(PermissionError):
        tool_outputs.load(earlier_copy, "chat", access=turn.output_access)


@pytest.fixture
def project_session(tmp_path, monkeypatch):
    from agent import projects, state
    from agent.lean import runtime

    root = tmp_path / "workspace"
    root.mkdir()
    session_id = "output-scope"
    manager = projects.ProjectManager(tmp_path / "projects")
    store = state.StateStore(tmp_path / "state")
    monkeypatch.setattr(projects, "_project_manager", manager)
    monkeypatch.setattr(state, "get_state_store", lambda: store)
    project = manager.create_project("Synthetic workspace", workspace_root=str(root))
    store.update_thread_state(session_id, active_project_id=project.id)
    session = runtime.LeanSession(agent=object(), session_id=session_id, request_id="r", emit=lambda e: None,
                                  cancel=threading.Event())
    session.execution_id = "current"
    return session, store, project.id, root


def test_read_only_work_keeps_older_continuation_ranges_without_read_output(project_session, monkeypatch):
    session, store, project_id, root = project_session
    work = store.coordination.create(objective="Inspect the sample", agent_id="echo", session_id=session.session_id,
                                     project_id=project_id, tools=["file_read"])
    session.work_context = store.coordination.claim(work["id"], session_id=session.session_id)
    session.model_first = session.code_first = False
    session._user_message = "continue"
    monkeypatch.setattr(session, "_client_for", lambda *_: None)
    previous = {
        "execution_id": "prior",
        "execution": {"active_project_id": project_id, "metadata": {}},
        "tool_runs": [{
            "tool_name": "file_read", "project_id": project_id, "status": "complete",
            "canonical_arguments": {"path": "sample.txt"},
            "outcome": {"success": True, "output": f"{root / 'sample.txt'} (5 lines)\n1| recorded sample"},
        }],
    }

    def continued():
        # Read under the same principal, project, privacy mode and permissions as this turn (#280 review). Computed
        # during the build, as the previous turn recorded it during its own: tools register their policy flags then.
        if "read_authority" not in previous["execution"]["metadata"]:
            previous["execution"]["metadata"]["read_authority"] = session._read_authority()
        return "Inspect the sample", previous

    monkeypatch.setattr(session, "_continued", continued)

    turn = session._build_turn(AgentPersona(id="echo", name="Echo", toolsets=["core"]), "continue", history=[], depth=0)
    assert set(turn.toolbox.names) == {"file_read"}
    assert "sample.txt (lines 1-1" in turn.request_note
    assert "recorded sample" not in turn.request_note

    # Read under other settings (here: a different privacy mode), the same record carries nothing.
    previous["execution"]["metadata"]["read_authority"] = "read under other settings"
    turn = session._build_turn(AgentPersona(id="echo", name="Echo", toolsets=["core"]), "continue", history=[], depth=0)
    assert "sample.txt" not in turn.request_note and "continues earlier work" in turn.request_note


def test_output_authority_tracks_the_resolved_project_root(project_session):
    session, store, _, root = project_session
    authority = session._saved_output_authority()
    assert authority and authority == session._saved_output_authority()

    replacement = root.with_name("replacement")
    replacement.mkdir()
    root.rename(root.with_name("original"))
    try:
        root.symlink_to(replacement, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        pytest.skip("Directory symlinks require Windows Developer Mode or symlink privileges")
    new_authority = session._saved_output_authority()
    assert new_authority and new_authority != authority
    store.update_thread_state(session.session_id, active_project_id="other-project")
    assert session._saved_output_authority() == ""


def test_project_file_output_remains_readable_with_matching_grants(project_session, monkeypatch):
    session, store, project_id, root = project_session
    session.model_first = session.code_first = False
    monkeypatch.setattr(session, "_client_for", lambda *_: None)
    persona = AgentPersona(id="echo", name="Echo", toolsets=["core"])
    (root / "sample.txt").write_text("ordinary fixture line " * 1000, encoding="utf-8")
    first = session._build_turn(persona, "Inspect sample.txt", history=[], depth=0)
    messages = []
    first._run_tools([ToolCall("sample-read", "file_read", '{"path": "sample.txt"}')], messages, 1, {})
    rows = tool_outputs.saved_in(session.session_id, access=first.output_access)
    assert len(rows) == 1 and rows[0]["reusable"] is True
    ref = rows[0]["id"]

    session.execution_id = "next"
    next_turn = session._build_turn(persona, "Check that result", history=[], depth=0)
    example = next_turn.toolbox.run("read_output", {"id": ref, "offset": 5000, "length": 60})
    assert example.ok and "ordinary fixture line" in example.output

    coordinator = store.coordination
    work = coordinator.create(objective="Review summaries", agent_id="echo", session_id=session.session_id,
                              project_id=project_id, tools=["read_output"])
    session.work_context = coordinator.claim(work["id"], session_id=session.session_id)
    narrow_turn = session._build_turn(persona, "Review summaries", history=[], depth=0)
    assert set(narrow_turn.toolbox.names) == {"read_output"}
    assert tool_outputs.saved_in(session.session_id, access=narrow_turn.output_access) == []
