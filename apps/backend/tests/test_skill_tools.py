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
    assert tools[0].always and tools[0].parallel_safe, "listed even when a small model's tools are focused"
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
