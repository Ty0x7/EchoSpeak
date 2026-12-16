"""scripts/migrate_companion_reports.py on a synthetic store in a temp dir: dry run by default, verified backup,
tags only Companion reports, deletes nothing, refuses while a backend uses the data dir."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agent.companion import knowledge
from agent.companion.digest import analyse
from agent.memory import AgentMemory

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "migrate_companion_reports.py"
spec = importlib.util.spec_from_file_location("migrate_companion_reports", SCRIPT)
migrate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migrate)

REPORT = "## Summary\nThe zombie-game bug is fixed (PR #397).\n\n## Verification\n- 12 passed.\n"


def _legacy_store(data_dir: Path) -> tuple[Path, dict[str, str]]:
    """A store shaped like the owner's before the kind: reports saved as plain project memories."""
    memory = AgentMemory(memory_path=str(data_dir / "memory" / "conversation_index"))
    ids = {}
    for n, agent in enumerate(["claude-code", "codex"]):
        event = {"id": f"e{n}", "agent": agent, "session_id": f"s{n}abcdef", "turn_id": f"t{n}", "at": time.time(),
                 "project": "echospeak", "meta": {}}
        ids[agent] = memory.add_memory_item(  # exactly what remember() wrote before 16 Dec, no kind
            knowledge.memory_text(event, analyse(REPORT)), memory_type="project", source="echo-companion",
            project_path="/w", project_id="p1", scope="project", source_item_id=event["id"],
            semantic_key=f"companion:{agent}:{event['session_id']}:{event['turn_id']}")
    ids["own"] = memory.add_memory_item("The game uses WebGL; the black screen bug is in the render loop.",
                                        memory_type="project", project_path="/w", project_id="p1", scope="project")
    # Report-shaped text the owner typed himself: not from the Companion, left alone.
    ids["lookalike"] = memory.add_memory_item(
        "Sam reported on 2026-12-01 10:00 (session abc123): the boss fight is too hard.", memory_type="note")
    ids["name"] = memory.add_memory_item("The user's name is Sam.", memory_type="profile", pinned=True)
    path = data_dir / migrate.RECORDS
    assert path.is_file() and all(ids.values())
    return path, ids


def test_dry_run_is_the_default_and_changes_nothing(tmp_path, capsys):
    path, _ids = _legacy_store(tmp_path)
    before = path.read_bytes()
    assert migrate.main(["--data-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert '"to_tag": 2' in out and "Dry run: 2 report(s)" in out
    assert path.read_bytes() == before and not list(path.parent.glob("records.json.backup-*"))


def test_apply_backs_up_verifies_and_tags_only_companion_reports(tmp_path, capsys):
    path, ids = _legacy_store(tmp_path)
    original = path.read_bytes()
    assert migrate.main(["--data-dir", str(tmp_path), "--apply"]) == 0
    out = capsys.readouterr().out
    [backup] = path.parent.glob("records.json.backup-*")
    assert backup.read_bytes() == original and (backup.stat().st_mode & 0o777) == 0o600
    assert "Before:" in out and "After: " in out and "Tagged 2 report(s)" in out
    records = json.loads(path.read_text())["records"]
    assert len(records) == len(json.loads(original)["records"])           # nothing deleted
    for key in ("claude-code", "codex"):
        r = records[ids[key]]
        assert r["kind"] == "agent_report" and r["metadata"]["kind"] == "agent_report"
        assert r["memory_type"] == "project" and r["active"] and r["text"].startswith(("Claude Code", "Codex"))
    for key in ("own", "lookalike", "name"):
        assert "kind" not in records[ids[key]]
    # The tagged store, reopened, keeps the reports out of the default projection and in on request.
    memory = AgentMemory(memory_path=str(path.parent))
    default = memory.runtime_memory_projection("zombie game bug black screen", session_id="", project_id="p1")
    asked = memory.runtime_memory_projection("zombie game bug black screen", session_id="", project_id="p1",
                                             include_agent_reports=True)
    assert not any("reported on" in r["content"] and "PR #397" in r["content"] for r in default)
    assert any("WebGL" in r["content"] for r in default)
    assert sum("PR #397" in r["content"] for r in asked) == 2
    # A second run finds nothing to do and makes no second backup.
    assert migrate.main(["--data-dir", str(tmp_path), "--apply"]) == 0
    assert "Nothing to tag" in capsys.readouterr().out and len(list(path.parent.glob("records.json.backup-*"))) == 1


def test_refuses_while_a_backend_uses_the_data_dir(tmp_path, capsys):
    path, _ids = _legacy_store(tmp_path)
    before = path.read_bytes()
    backend = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                               env={**os.environ, "ECHOSPEAK_DATA_DIR": str(tmp_path)})
    try:
        time.sleep(0.2)
        assert migrate.main(["--data-dir", str(tmp_path), "--apply"]) == 3
        assert "Refusing" in capsys.readouterr().err and path.read_bytes() == before
        assert migrate.main(["--data-dir", str(tmp_path), "--apply", "--force"]) == 0
        assert '"to_tag": 0' in capsys.readouterr().out
    finally:
        backend.kill()
        backend.wait()


def test_missing_store_is_an_error(tmp_path):
    assert migrate.main(["--data-dir", str(tmp_path / "nothing")]) == 2


@pytest.mark.parametrize("flags", [["--apply", "--dry-run"]])
def test_apply_and_dry_run_are_exclusive(tmp_path, flags):
    with pytest.raises(SystemExit):
        migrate.main(["--data-dir", str(tmp_path), *flags])
