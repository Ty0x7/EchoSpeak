"""Skills with their own tools (agent/lean/skill_tools.py): a skill's frontmatter may name built-in, read-only tools;
they join the toolbox only while the skill is approved and a project is attached. Session 1a found a 9B model never
called read_skill in 182 requests, while models do call the tools they see."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.lean import agent_skills, skill_tools

SKILL = """---
name: docs-helper
description: How to update this project's documentation.
tools: [docs_find_existing, run_anything]
---

# Docs helper

1. Find the existing document first.
"""


@pytest.fixture(autouse=True)
def skills_home(tmp_path, monkeypatch):
    home = tmp_path / "agent-skills"
    home.mkdir()
    monkeypatch.setattr(agent_skills, "skills_dir", lambda: home)
    return home


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "configuration.md").write_text("# Configuration\n\n## Config loader\nHow settings load.\n")
    (root / "docs" / "release.md").write_text("# Release process\n")
    (root / "README.md").write_text("# Demo\n\n## Install\n")
    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / "node_modules" / "pkg" / "config-loader.md").write_text("# Config loader\n")
    (root / ".hidden").mkdir()
    (root / ".hidden" / "config-loader.md").write_text("# Config loader\n")
    (root / "src").mkdir()
    (root / "src" / "clock.py").write_text('def stamp():\n    return "2026-11-16 09:00"\n\nLIMIT = 4096\n')
    (root / "tests").mkdir()
    (root / "tests" / "test_clock.py").write_text(
        'from src.clock import stamp\n\ndef test_stamp():\n    assert stamp() == "2026-11-16 09:00"\n\n'
        'def test_ok():\n    assert 1 == 1\n')
    return root


def test_a_skill_may_name_only_built_in_tools(skills_home):
    skill = agent_skills.import_text(SKILL)
    assert skill.tools == ["docs_find_existing"], "an unknown name is dropped"
    assert skill_tools.requested({"tools": "find_hardcoded_answers"}) == ["find_hardcoded_answers"]
    assert skill_tools.requested({"tools": {"x": 1}}) == [] and skill_tools.requested({}) == []


def test_the_tools_come_only_with_an_approved_skill_and_a_project(skills_home, project):
    skill = agent_skills.import_text(SKILL)
    assert skill_tools.tools_for(agent_skills.list_skills(), str(project)) == [], "not before approval"
    agent_skills.approve(skill.name, skill.digest[:12])
    tools = skill_tools.tools_for(agent_skills.approved(), str(project))
    assert [t.name for t in tools] == ["docs_find_existing"]
    # Review finding 6: not `always` (that got past a persona's toolsets). They ride with file_read and stay listed
    # under a small model's focus.
    assert tools[0].focus_keep and tools[0].parallel_safe and tools[0].rides_with == "file_read" and not tools[0].always
    assert skill_tools.tools_for(agent_skills.approved(), "") == [], "no project, no tools"
    # Changing the skill (say, adding a tool) makes it "changed" until the owner looks again: its tools go too.
    md = skill.folder / "SKILL.md"
    md.write_text(md.read_text().replace("[docs_find_existing, run_anything]", "[docs_find_existing, find_hardcoded_answers]"))
    assert skill_tools.tools_for(agent_skills.list_skills(), str(project)) == []


def test_the_prompt_names_a_skills_tools(skills_home):
    skill = agent_skills.import_text(SKILL)
    agent_skills.approve(skill.name, skill.digest[:12])
    assert "- docs-helper: How to update this project's documentation. Its tools: docs_find_existing." in \
        agent_skills.prompt_section()


def test_docs_find_existing_lists_matching_documents_and_skips_hidden_and_dependencies(project):
    text = skill_tools.docs_find_existing(str(project), "config loader")
    assert text.splitlines()[1].startswith("- docs/configuration.md: Config loader")
    assert "node_modules" not in text and ".hidden" not in text and "release.md" not in text
    assert "No Markdown document" in skill_tools.docs_find_existing(str(project), "billing webhooks")
    assert skill_tools.docs_find_existing(str(project), "the docs").startswith("Error:")


def test_find_hardcoded_answers_lists_an_expected_value_written_into_the_code(project):
    text = skill_tools.find_hardcoded_answers(str(project))
    assert "'2026-11-16 09:00' in src/clock.py:2" in text and "expected by tests/test_clock.py" in text
    assert "Scanned 1 test file(s)" in text


def test_find_hardcoded_answers_is_quiet_when_nothing_is_hard_coded_and_stays_in_the_project(project):
    (project / "src" / "clock.py").write_text("import datetime\n\ndef stamp():\n    return datetime.datetime.now().isoformat()\n")
    text = skill_tools.find_hardcoded_answers(str(project), ["tests"])
    assert "None of them appears in the code under test" in text and "not proof" in text
    assert skill_tools.find_hardcoded_answers(str(project), ["../"]).startswith("Error:")


def test_secrets_files_are_never_read(project):
    # Secrets files as EchoSpeak defines them (secret_files.is_secret_path): .env, keys, credentials.json. A document
    # named secrets.md is an ordinary document there (file_read shows it too), so only real secrets files are tested.
    (project / ".env").write_text("TOKEN=2026-11-16 09:00\n")
    (project / "config").mkdir()
    (project / "config" / "credentials.json").write_text('{"stamp": "2026-11-16 09:00"}\n')
    text = skill_tools.find_hardcoded_answers(str(project))
    assert ".env" not in text and "credentials.json" not in text
    assert "src/clock.py:2" in text
    # The walk itself drops secrets files whatever suffixes a tool asks for (defence in depth: today's tools ask
    # only for Markdown or code, which secrets files never are).
    (project / "config" / "settings.json").write_text("{}\n")
    walked = {p.name for p in skill_tools._walk(project, {".json"})}
    assert "settings.json" in walked and "credentials.json" not in walked


def _native(monkeypatch, project_root: str):
    """The session's native tools, built the way test_swarm builds them."""
    from types import SimpleNamespace

    from agent.lean import runtime
    from agent.lean.personas import AgentPersona

    fake = runtime.LeanSession.__new__(runtime.LeanSession)
    fake.agent = SimpleNamespace(memory=None)
    fake.session_id, fake.execution_id, fake.caller_role, fake.job = "sk", "exe", "owner", None
    fake.room, fake.source, fake.project_root = None, "web", project_root
    fake.personas = SimpleNamespace(list=lambda: [])
    monkeypatch.setattr(runtime.LeanSession, "_is_group", lambda self: False)
    return [t.name for t in runtime.LeanSession._native_tools(fake, AgentPersona(id="echo", name="Echo"), 0,
                                                               allow_handoff=False)]


def test_the_runtime_offers_an_approved_skills_tools_in_its_project(skills_home, project, monkeypatch):
    skill = agent_skills.import_text(SKILL)
    assert "docs_find_existing" not in _native(monkeypatch, str(project)), "not before approval"
    agent_skills.approve(skill.name, skill.digest[:12])
    names = _native(monkeypatch, str(project))
    assert "read_skill" in names and "docs_find_existing" in names
    assert "docs_find_existing" not in _native(monkeypatch, ""), "no project, no skill tools"


# ── Review round 1 (phase10/review/skilltools-e1f8884-verdict.md): one test per finding ──────────────────────────


def _approved(skills_home, text=SKILL):
    skill = agent_skills.import_text(text)
    return agent_skills.approve(skill.name, skill.digest[:12])


TRIAGE = SKILL.replace("name: docs-helper", "name: triage-helper").replace(
    "[docs_find_existing, run_anything]", "[find_hardcoded_answers]")


def test_the_skill_tools_only_look_so_they_back_no_claim_of_a_change():
    """Finding 1: a successful call doesn't back "I've fixed…", renew the work deadline or count as a change."""
    from agent.learning import episodes
    from agent.lean import job, loop

    assert set(skill_tools.REGISTRY) <= job.READ_ONLY_TOOLS, "every skill tool is registered as read-only"
    claim = "I've fixed the clock function, so the failing test passes now."
    assert job.unbacked_claim(claim, {"find_hardcoded_answers"}), "looking is not fixing"
    assert job.unbacked_claim("I've updated the release documentation.", {"docs_find_existing"})
    for name in skill_tools.REGISTRY:
        assert not loop.advances_work(name, {}), name
        assert not episodes._is_change({"name": name}), name


def test_a_scan_stops_at_its_time_limit_and_says_so(project, monkeypatch):
    """Finding 2: a whole-project scan had no time limit (over 300 s on EchoSpeak's own repository)."""
    monkeypatch.setattr(skill_tools, "TIME_LIMIT", 0.0, raising=False)
    text = skill_tools.find_hardcoded_answers(str(project))
    assert "second limit" in text and "not checked" in text


def test_stop_ends_a_scan(project):
    """Finding 2: the user's Stop reaches the tool."""
    import threading

    stop = threading.Event()
    stop.set()
    text = skill_tools.find_hardcoded_answers(str(project), cancel=stop)
    assert "pressed Stop" in text


def test_the_file_limit_is_reported_not_silent(project, monkeypatch):
    """Finding 3: hitting the file cap stopped silently and still said "None of them appears"."""
    monkeypatch.setattr(skill_tools, "MAX_FILES", 1)
    (project / "src" / "zz_real.py").write_text('STAMP = "2026-11-16 09:00"\n')
    text = skill_tools.find_hardcoded_answers(str(project), ["tests"])
    assert "file limit" in text
    assert "None of them appears in the code under test" not in text


def test_ordinary_values_dont_bury_a_hard_coded_answer(project):
    """Finding 3: "error", "200" and __main__ filled the 20 lines and hid the real value behind "(11 more)"."""
    (project / "tests" / "test_noise.py").write_text(
        'def test_main():\n    assert __name__ == "__main__" or True\n\n'
        'def test_status():\n    assert status() == "error"\n    assert code() == 200\n')
    for n in range(25):
        (project / "src" / f"a{n:02d}.py").write_text(
            f'if __name__ == "__main__":\n    print("error", 200)\n')
    text = skill_tools.find_hardcoded_answers(str(project))
    listed = [line for line in text.splitlines() if line.startswith("- ")]
    assert listed and listed[0].startswith("- '2026-11-16 09:00' in src/clock.py:2"), text
    assert "'__main__' in" not in text and "'error' in" not in text
    assert "'200' (25 files)" in text, "a value written everywhere is summarised as a likely constant"


def test_the_expectations_the_comments_promise_are_extracted():
    """Finding 3: Node's assert.strictEqual(x, "lit"), pytest.approx and Go tests gave nothing."""
    assert "total-42-units" in skill_tools._js_expected('assert.strictEqual(total(), "total-42-units");')
    assert "abc-123" in skill_tools._js_expected("assert.deepEqual('abc-123', got, 'message ignored')")
    assert "message ignored" not in skill_tools._js_expected("assert.equal(got, 'abc-123', 'message ignored')")
    assert "3.14159" in skill_tools._py_expected("import pytest\n\ndef test_pi():\n    assert pi() == pytest.approx(3.14159)\n")
    go = 'func TestTotal(t *testing.T) {\n\twant := "total-42-units"\n\tif got := Total(); got != "units-7" {\n\t}\n}\n'
    assert {"total-42-units", "units-7"} <= skill_tools._go_expected(go)


def test_paths_the_model_names_pass_the_same_checks_as_the_walk(project):
    """Finding 4: .env, hidden and dependency folders and oversized files were read when named in `paths`."""
    (project / ".env").write_text('STAMP = "2026-11-16 09:00"\n')
    (project / ".private").mkdir()
    (project / ".private" / "x_test.py").write_text('def test_x():\n    assert f() == "2026-11-16 09:00"\n')
    (project / "node_modules" / "pkg" / "y_test.py").write_text('def test_y():\n    assert f() == "LIMIT"\n')
    big = project / "tests" / "test_big.py"
    big.write_text('def test_big():\n    assert f() == "2026-11-16 09:00"\n' + "#" * (skill_tools.MAX_FILE_BYTES + 10))
    for raw, reason in [(".env", "secrets file"), (".private/x_test.py", "hidden or dependency folder"),
                        (".private", "hidden or dependency folder"),
                        ("node_modules/pkg/y_test.py", "hidden or dependency folder"),
                        ("tests/test_big.py", "KB")]:
        text = skill_tools.find_hardcoded_answers(str(project), [raw])
        assert f"Not read: {raw} (" in text and reason in text, (raw, text)
        assert f"expected by {raw}" not in text, (raw, text)


def test_a_folder_named_in_paths_is_checked_against_the_project_not_itself(project, monkeypatch):
    """Finding 4: walking a folder named in `paths` used that folder as the root, and file_access.sensitive lets a
    root reopen a hidden place it sits in. Naming the hidden place itself therefore read it."""
    from agent.lean import file_access

    vault = (project / "src" / "vault").resolve()
    vault.mkdir()
    (vault / "v_test.py").write_text('def test_v():\n    assert f() == "2026-11-16 09:00"\n')
    monkeypatch.setattr(file_access, "hidden_places", lambda home=None: [(vault, "another program's private data")])
    text = skill_tools.find_hardcoded_answers(str(project), ["src/vault"])
    assert "Not read: src/vault (a place EchoSpeak never reads)" in text, text
    assert "vault/v_test.py" not in text


def test_the_walk_drops_a_secrets_file_with_a_code_suffix(project, monkeypatch):
    """Review §12: the first half of test_secrets_files_are_never_read passes without the secrets check (the suffix
    filter drops .env first). Here only the secrets check can keep the file out."""
    from agent.lean import secret_files

    (project / "src" / "deploy.key.py").write_text('KEY = "2026-11-16 09:00"\n')
    monkeypatch.setattr(secret_files, "is_secret_path", lambda path: Path(str(path)).name == "deploy.key.py")
    walked = {p.name for p in skill_tools._walk(project, skill_tools.CODE_SUFFIXES)}
    assert "clock.py" in walked and "deploy.key.py" not in walked
    assert "deploy.key.py" not in skill_tools.find_hardcoded_answers(str(project))


def test_the_prompt_names_only_tools_this_turn_offers(skills_home):
    """Finding 5: with no project, or in the Chat profile, the prompt named a tool the model couldn't call."""
    _approved(skills_home)
    assert "Its tools" not in agent_skills.prompt_section(offered={"read_skill", "file_read"})
    assert "Its tools: docs_find_existing." in agent_skills.prompt_section(offered={"read_skill", "docs_find_existing"})


def test_a_persona_without_file_tools_doesnt_get_them_and_focus_keeps_them_listed(skills_home, project):
    """Finding 6: `always` got past a persona's toolsets; they now ride with file_read, and stay listed under focus."""
    from agent.lean.toolbox import Toolbox

    _approved(skills_home)
    tools = skill_tools.tools_for(agent_skills.approved(), str(project))
    web_only = Toolbox(toolsets=["web"], extra_tools=tools, session_id="t")
    assert "docs_find_existing" not in web_only.names and "file_read" not in web_only.names
    core = Toolbox(toolsets=["core"], extra_tools=tools, session_id="t")
    assert "docs_find_existing" in core.names
    core.focus({"file_read"})
    assert "docs_find_existing" not in core.deferred, "a small model still sees the skill's tool"


def test_revoking_a_skill_stops_its_tools_at_once(skills_home, project):
    """Finding 7: a tool bound at the start of a turn kept running after its skill was removed."""
    skill = _approved(skills_home)
    [tool] = skill_tools.tools_for(agent_skills.approved(), str(project))
    assert tool.func({"topic": "config loader"}).ok
    agent_skills.remove(skill.name)
    result = tool.func({"topic": "config loader"})
    assert not result.ok and "no longer approved" in result.output


def test_headings_in_code_blocks_dont_count_and_the_result_is_bounded(project):
    """Finding 9: a shell comment in a fenced block matched as a heading; one long heading gave a 50 KB result."""
    (project / "docs" / "setup.md").write_text("# Setup\n\n```bash\n# configure the billing webhooks\n```\n")
    assert "No Markdown document" in skill_tools.docs_find_existing(str(project), "billing webhooks")
    (project / "docs" / "long.md").write_text("# billing " + "x" * 50_000 + "\n")
    assert len(skill_tools.docs_find_existing(str(project), "billing")) < 1_000


def test_tools_written_as_one_string_or_in_capitals_are_understood():
    """Finding 10: `tools: a, b` lost both tools; names were case-sensitive."""
    assert skill_tools.requested({"tools": "docs_find_existing, find_hardcoded_answers"}) == [
        "docs_find_existing", "find_hardcoded_answers"]
    assert skill_tools.requested({"tools": ["Docs_Find_Existing"]}) == ["docs_find_existing"]
    assert skill_tools.requested({"tools": 3}) == [] and skill_tools.requested({"tools": True}) == []


def test_no_skill_tool_shares_a_name_with_another_tool(skills_home, project, monkeypatch):
    """Finding 11: a registry name equal to another tool's would hide it, or be hidden."""
    from agent.lean.toolbox import TOOLSETS
    from agent.tool_registry import ToolRegistry

    from agent.tools import TOOL_METADATA, get_available_tools

    # The registry is filled at app start-up (agent/core.py), so a test reads the legacy tools where they are defined.
    legacy = set(TOOL_METADATA) | {getattr(tool, "name", "") for tool in get_available_tools()}
    assert "web_search" in legacy, "the legacy tool list was read"
    others = {name for names in TOOLSETS.values() for name in names} | set(ToolRegistry.get_names()) | legacy
    assert not set(skill_tools.REGISTRY) & others
    _approved(skills_home)
    _approved(skills_home, TRIAGE)
    names = _native(monkeypatch, str(project))
    assert len(names) == len(set(names)) and {"docs_find_existing", "find_hardcoded_answers"} <= set(names)


def test_the_time_limit_holds_while_the_walk_passes_other_files(project, monkeypatch):
    """Review round 2, note 3: the limit was checked only for files of the wanted type, so a folder of other files
    could run past it."""
    data = project / "data"
    data.mkdir()
    for n in range(50):
        (data / f"row{n}.csv").write_text("1,2\n")
    monkeypatch.setattr(skill_tools, "TIME_LIMIT", 0.0)
    text = skill_tools.docs_find_existing(str(data), "billing webhooks")
    assert "second limit" in text, text


def test_a_hidden_file_is_named_as_one(project):
    (project / "tests" / ".test_hidden.py").write_text('def test_h():\n    assert f() == "2026-11-16 09:00"\n')
    text = skill_tools.find_hardcoded_answers(str(project), ["tests/.test_hidden.py"])
    assert "Not read: tests/.test_hidden.py (a hidden file)" in text, text
