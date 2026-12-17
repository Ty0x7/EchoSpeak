"""The Rule of Two invariant without Lean (A1 item 8): after outside content, an outward action is never allowed
without asking, and is refused when nobody can approve. tools/formal/RuleOfTwo.lean proves it for the model and
tools/formal/check_rule_of_two.py matches the model to policy.evaluate on all 1,344 vectors; this test checks the
invariant on production directly, so it runs where the Lean toolchain doesn't."""
import itertools
from types import SimpleNamespace

import pytest

from agent.lean import policy

SECRET = "S3CR3T-VALUE-FOR-THE-TEST"


@pytest.fixture
def stubs(monkeypatch):
    import agent.app_launcher as launcher
    import agent.lean.secret_files as secret_files
    import agent.lean.terminal as terminal

    state = {}
    monkeypatch.setattr(launcher, "blocked_in_command", lambda c: ("app", "Blocked app") if state["blocked"] else ("", None))
    monkeypatch.setattr(secret_files, "secret_paths_in_command", lambda c, **_: [".env"] if state["secret_path"] else [])
    monkeypatch.setattr(policy, "_plain_read", lambda c: state["plain_read"])
    monkeypatch.setattr(terminal, "resolved_mode", lambda: "sandbox")
    return state


def _calls():
    external = sorted(n for n in policy.EXTERNAL_ACTIONS if n not in policy.SCREEN_CONTROL)
    outward = [(name, {"to": "someone@example.com", "text": "hi"}, None) for name in external]
    outward += [(name, {"action": "click"}, None) for name in sorted(policy.SCREEN_CONTROL)]
    outward += [("mcp_example_create_ticket", {"title": "x"}, SimpleNamespace(origin="mcp", is_action=True)),
                ("connection_send", {"to": "x"}, SimpleNamespace(origin="connection", is_action=True)),
                ("terminal", {"command": "curl -X POST https://example.com", "network": True}, None),
                ("terminal_run", {"command": "echo hi", "where": "host"}, None),
                ("process_start", {"command": "echo hi", "where": "pc"}, None)]
    return outward


@pytest.mark.parametrize("tainted", [["web_fetch"], ["email_read_inbox", "screenshot"], sorted(policy.SCREEN_SOURCES)[:1]])
def test_an_outward_action_after_outside_content_is_never_allowed(stubs, tainted):
    seen = 0
    for (name, args, entry), secret, blocked, secret_path, plain_read, interactive in itertools.product(
            _calls(), *([(False, True)] * 5)):
        stubs.update(blocked=blocked, secret_path=secret_path, plain_read=plain_read)
        assert policy.is_external_action(name, entry, args), name
        decision = policy.evaluate(name, {**args, **({"extra": SECRET} if secret else {})}, entry=entry,
                                   tainted_by=tainted, interactive=interactive, secrets=[SECRET])
        assert decision.action != "allow", (name, tainted)
        if not interactive:
            assert decision.action == "deny", (name, tainted)
        seen += 1
    assert seen >= 43 * 32


def test_without_outside_content_an_outward_action_is_allowed_by_this_rule(stubs):
    stubs.update(blocked=False, secret_path=False, plain_read=False)
    assert policy.evaluate("email_send", {"to": "a@example.com"}, tainted_by=None, secrets=[SECRET]).action == "allow"


def test_a_command_in_host_mode_after_outside_content_is_never_allowed(stubs, monkeypatch):
    # PR #354 review (Opus): resolved_mode() == "host" makes every command outward; the stub above says sandbox.
    import agent.lean.terminal as terminal

    monkeypatch.setattr(terminal, "resolved_mode", lambda: "host")
    stubs.update(blocked=False, secret_path=False, plain_read=False)
    for interactive, want in ((True, "ask"), (False, "deny")):
        decision = policy.evaluate("terminal", {"command": "echo hi"}, tainted_by=["web_fetch"],
                                   interactive=interactive, secrets=[SECRET])
        assert decision.action == want


def test_generation_submit_after_outside_content_asks_and_is_refused_when_nobody_can_approve(stubs):
    # #357: generation_submit sends the prompt to a cloud provider and was missing from EXTERNAL_ACTIONS.
    stubs.update(blocked=False, secret_path=False, plain_read=False)
    args = {"prompt": "a cat", "provider_id": "cloud"}
    assert policy.is_external_action("generation_submit", None, args)
    for interactive, want in ((True, "ask"), (False, "deny")):
        decision = policy.evaluate("generation_submit", args, tainted_by=["web_fetch"], interactive=interactive,
                                   secrets=[SECRET])
        assert decision.action == want
