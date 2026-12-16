"""Three harness bugs from the owner's Bonsai session (16 Dec, EchoSpeak 11.18.12).

1. The identical-call guard refused to re-run `npm run build` after tsconfig.json was edited.
2. The note under the answer said the build "still fails" when a later build command had passed.
3. `port 34514 failed` in curl's output was summarised as "Tests: 34,514 failed".
"""

from __future__ import annotations

import pytest

from agent.lean import steps
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.verification import VerificationLedger
from tests.test_lean_runtime import ScriptedClient, _toolbox, _turn

BUILD = '{"command": "cd zombies-ts && npm run build 2>&1"}'
FAILED_BUILD = "[exit code 2]\nsrc/main.ts(3,1): error TS2307: Cannot find module './game'."


def _tool_result(client: ScriptedClient, call: int) -> str:
    return str(client.calls[call][-1]["content"])


# ── bug 1: re-running a check after a file changed is not a repeat ────────

@pytest.fixture(autouse=True)
def _allowed(monkeypatch):
    from config import config
    for switch in ("enable_system_actions", "allow_terminal_commands", "allow_file_write"):
        monkeypatch.setattr(config, switch, True)


def test_rerunning_the_same_build_after_an_edit_is_not_a_repeat(monkeypatch, tmp_path):
    from agent.lean import evidence
    monkeypatch.setattr(evidence, "_resolve", lambda raw: (tmp_path / str(raw)) if str(raw or "").strip() else None)

    def edit(args):
        target = tmp_path / args["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('{"compilerOptions": {}}', encoding="utf-8")
        return f"Edited {args['path']}"

    builds = []
    client = ScriptedClient([
        ModelTurn(tool_calls=[ToolCall("a", "terminal", BUILD)]),
        ModelTurn(tool_calls=[ToolCall("b", "terminal", BUILD)]),
        ModelTurn(tool_calls=[ToolCall("c", "file_edit", '{"path": "zombies-ts/tsconfig.json", "old_text": "a", "new_text": "b"}')]),
        ModelTurn(tool_calls=[ToolCall("d", "terminal", BUILD)]),
        ModelTurn(content="done"),
    ])
    box = _toolbox({"terminal": lambda a: builds.append(1) or FAILED_BUILD, "file_edit": edit})
    result = _turn(client, box, []).run("build it")
    assert len(builds) == 3, "the build after the tsconfig.json edit must run"
    assert "already called" not in _tool_result(client, 4)
    assert result.text == "done"


def test_the_same_build_with_no_change_in_between_is_still_a_repeat():
    builds = []
    client = ScriptedClient([
        ModelTurn(tool_calls=[ToolCall("a", "terminal", BUILD)]),
        ModelTurn(tool_calls=[ToolCall("b", "terminal", BUILD)]),
        ModelTurn(tool_calls=[ToolCall("c", "terminal", BUILD)]),
        ModelTurn(content="done"),
    ])
    box = _toolbox({"terminal": lambda a: builds.append(1) or FAILED_BUILD})
    _turn(client, box, []).run("build it")
    assert len(builds) == 2
    assert "You already called terminal with exactly these arguments 2 times" in _tool_result(client, 3)


# ── bug 2: a later passing build is named, not hidden behind "still fails" ──

def test_a_later_passing_build_is_named_next_to_the_last_failure():
    ledger = VerificationLedger()
    ledger.observe("terminal", {"command": "npm run build"}, False, FAILED_BUILD, 1)
    ledger.observe("file_edit", {"path": "tsconfig.json"}, True, "Edited", 2)
    ledger.observe("terminal", {"command": "npx tsc && npx vite build"}, True, "[ok]\n✓ built in 1.2s", 3)
    note = ledger.summary_note()
    assert "still fails" not in note
    assert "the last build `npm run build` failed (exit 2)" in note
    assert "a later typecheck `npx tsc && npx vite build` passed" in note
    assert note.startswith("Partly verified")  # `npm run build` itself wasn't re-run: not claimed as verified


def test_only_a_later_pass_of_the_same_kind_of_check_is_named():
    # A pass before the failure isn't "later": the failure stands as it was.
    ledger = VerificationLedger()
    ledger.observe("terminal", {"command": "npx tsc && npx vite build"}, True, "[ok]\n✓ built in 1.2s", 1)
    ledger.observe("terminal", {"command": "npm run build"}, False, FAILED_BUILD, 2)
    ledger.observe("terminal", {"command": "pytest -q"}, True, "[ok]\n3 passed in 0.1s", 3)
    note = ledger.summary_note()
    assert "build `npm run build`: exit 2 still fails" in note and "a later" not in note
    # Passing tests don't build anything: the failed build still fails.
    ledger = VerificationLedger()
    ledger.observe("terminal", {"command": "npm run build"}, False, FAILED_BUILD, 1)
    ledger.observe("terminal", {"command": "pytest -q"}, True, "[ok]\n3 passed in 0.1s", 2)
    note = ledger.summary_note()
    assert "still fails" in note and "a later" not in note


# ── bug 3: only test-runner summaries are test counts ─────────────────────

CURL = ("*   Trying 127.0.0.1:5173...\n"
        "* connect to 127.0.0.1 port 5173 from 127.0.0.1 port 34514 failed: Connection refused\n"
        "curl: (7) Failed to connect to 127.0.0.1 port 5173 after 0 ms: Couldn't connect to server\n"
        "[exit code 7]")


def test_a_port_number_before_failed_is_not_a_test_count():
    summary = steps.summarize("terminal", {}, True, CURL)
    assert "Tests:" not in summary and "34,514" not in summary
    assert summary.startswith("Exit code 7")


def test_real_test_runner_summaries_still_count():
    def summary(text: str) -> str:
        return steps.summarize("terminal", {}, True, text)

    assert summary("===== 12 passed in 0.4s =====\n[exit code 0]") == "Tests: 12 passed"
    assert summary("FAILED t.py::x\n1 failed, 3 passed in 0.21s\n[exit code 1]") == "Tests: 3 passed, 1 failed"
    assert summary("Test Suites: 1 failed, 1 total\nTests:       1 failed, 3 passed, 4 total\n[exit code 1]") == "Tests: 3 passed, 1 failed"
    assert summary(" Test Files  1 failed (1)\n      Tests  2 failed | 5 passed (7)\n[exit code 1]") == "Tests: 5 passed, 2 failed"
    assert summary("  3 passing (12ms)\n  1 failing\n[exit code 1]") == "Tests: 3 passed, 1 failed"
    assert summary("test result: FAILED. 4 passed; 1 failed; 0 ignored\n[exit code 101]") == "Tests: 4 passed, 1 failed"
    assert summary("--- PASS: TestA (0.00s)\n--- FAIL: TestB (0.00s)\nFAIL\n[exit code 1]") == "Tests: 1 passed, 1 failed"
    assert summary("Download 3 passed checks failed to load\n[exit code 1]").startswith("Exit code 1")
