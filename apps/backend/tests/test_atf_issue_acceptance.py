"""The fix loop works an issue against the issue's own acceptance cases, or it does not start.

Before this, `auto_test_fix.py run --issue N` (and `continue --issues N --start`, which Echo Labs' `labs.assign`
calls) recorded the issue number and then measured the default cases E1,E2,E3 whatever the issue was about. A cycle
could be accepted, and reported against the issue, without any case that exercises the issue.
"""
from __future__ import annotations

import argparse

import pytest

from scripts import auto_test_fix as atf


def _issue(body: str, comments: list[tuple[str, str]] = (), association: str = "OWNER"):
    def fake(*args: str):
        if args[0] == "api" and "/comments" in args[1]:
            return [{"body": text, "author_association": who} for who, text in comments]
        if args[0] == "api":
            return {"body": body, "author_association": association, "state": "open", "title": "t"}
        raise AssertionError(args)
    return fake


def _args(**over):
    base = dict(session="", resume=False, driver="manual", ai_judge="", label="", base="HEAD", model="qwen3.5:9b",
                cases=None, heldout=None, repeat=1, target=9.0, cycles=1, minutes=5, driver_minutes=5, driver_budget=1.0,
                max_cost_usd=1.0, max_eval_tokens=0, ai_consensus=2, context=32768, issue=None)
    return argparse.Namespace(**{**base, **over})


# ── reading the issue ────────────────────────────────────────────────────────────────────────────────────────────
def test_the_issue_names_its_acceptance_cases(monkeypatch):
    monkeypatch.setattr(atf, "github_json", _issue("Echo asks in chat.\n\n**Acceptance cases:** D4, H5\nHeld-out cases: CH1\n"))
    found = atf.issue_acceptance(179, "o/r")
    assert found["cases"] == ["D4", "H5"] and found["heldout"] == ["CH1"] and found["source"] == "issue body"


def test_a_later_owner_comment_replaces_the_body_and_strangers_are_ignored(monkeypatch):
    monkeypatch.setattr(atf, "github_json", _issue("Acceptance cases: D1", [("NONE", "Acceptance cases: E1"),
                                                                           ("OWNER", "Acceptance cases: `D4`, `H5`")]))
    assert atf.issue_acceptance(1, "o/r")["cases"] == ["D4", "H5"]
    monkeypatch.setattr(atf, "github_json", _issue("Acceptance cases: D1", [("NONE", "Acceptance cases: E1")]))
    assert atf.issue_acceptance(1, "o/r")["cases"] == ["D1"]
    monkeypatch.setattr(atf, "github_json", _issue("Acceptance cases: D1", association="NONE"))
    assert atf.issue_acceptance(1, "o/r")["cases"] == []


def test_prose_about_acceptance_is_not_a_declaration(monkeypatch):
    monkeypatch.setattr(atf, "github_json", _issue("## Acceptance\n- A replay of this prompt produces no invented output.\n"))
    assert atf.issue_acceptance(217, "o/r")["cases"] == []


# ── deciding what the session measures ───────────────────────────────────────────────────────────────────────────
def test_the_issues_cases_become_the_sessions_cases():
    cases, heldout, problem = atf.resolve_acceptance(179, {"cases": ["D4"], "heldout": ["H5"]}, None, None)
    assert (cases, heldout, problem) == (["D4"], ["H5"], "")


def test_default_heldout_cases_stay_when_the_issue_names_none():
    cases, heldout, problem = atf.resolve_acceptance(179, {"cases": ["D4"], "heldout": []}, None, None)
    assert cases == ["D4"] and heldout == atf.DEFAULT_HELDOUT.split(",") and not problem


@pytest.mark.parametrize("declared, cases, heldout, expected", [
    ({"cases": [], "heldout": []}, None, None, "names no acceptance case"),
    ({"cases": [], "heldout": []}, "E1,E2", None, "names no acceptance case"),            # --cases can't stand in
    ({"cases": ["NOPE9"], "heldout": []}, None, None, "not registered"),
    ({"cases": ["D4"], "heldout": []}, "E1,E2", None, "leaves out"),                       # can't swap the issue's cases
    ({"cases": ["H5"], "heldout": []}, None, None, "held-out"),                             # held-out is never shown
    ({"cases": ["D4"], "heldout": ["D1"]}, None, None, "not a held-out case"),
])
def test_a_session_without_the_issues_test_does_not_start(declared, cases, heldout, expected):
    _cases, _heldout, problem = atf.resolve_acceptance(179, declared, cases, heldout)
    assert expected in problem


def test_extra_cases_may_be_added_to_the_issues_own():
    cases, _heldout, problem = atf.resolve_acceptance(179, {"cases": ["D4"], "heldout": []}, "D1,D4", None)
    assert cases == ["D1", "D4"] and not problem


# ── through `run` ────────────────────────────────────────────────────────────────────────────────────────────────
def test_run_refuses_an_issue_that_names_no_test_and_leaves_no_session(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(atf, "SESSIONS", tmp_path)
    monkeypatch.setattr(atf, "billing_problems", lambda *_: [])
    monkeypatch.setattr(atf, "github_repo", lambda: "o/r")
    monkeypatch.setattr(atf, "github_json", _issue("Something is wrong.\n\n## Acceptance\n- It works.\n"))
    assert atf.run(_args(issue=217)) == 2
    out = capsys.readouterr().out
    assert "Not starting" in out and "#217" in out and "Acceptance cases:" in out
    assert not list(tmp_path.iterdir())


def test_run_records_the_issues_cases_in_the_session(tmp_path, monkeypatch):
    monkeypatch.setattr(atf, "SESSIONS", tmp_path)
    monkeypatch.setattr(atf, "billing_problems", lambda *_: [])
    monkeypatch.setattr(atf, "github_repo", lambda: "o/r")
    monkeypatch.setattr(atf, "github_json", _issue("Acceptance cases: D4"))
    monkeypatch.setattr(atf, "git", lambda *_a, **_k: "abc123")

    class Stop(Exception):
        pass

    def make_tree(session, base):
        raise Stop(session.state)

    monkeypatch.setattr(atf, "make_tree", make_tree)
    with pytest.raises(Stop) as caught:
        atf.run(_args(issue=179))
    state = caught.value.args[0]
    assert state["cases"] == ["D4"] and state["issue"] == 179
    assert state["acceptance"] == {"issue": 179, "cases": ["D4"], "heldout": [], "source": "issue body"}


def test_a_session_without_an_issue_runs_the_defaults_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(atf, "SESSIONS", tmp_path)
    monkeypatch.setattr(atf, "billing_problems", lambda *_: [])
    monkeypatch.setattr(atf, "git", lambda *_a, **_k: "abc123")
    monkeypatch.setattr(atf, "github_json", lambda *a: (_ for _ in ()).throw(AssertionError("GitHub is not consulted")))

    class Stop(Exception):
        pass

    def make_tree(session, base):
        raise Stop(session.state)

    monkeypatch.setattr(atf, "make_tree", make_tree)
    with pytest.raises(Stop) as caught:
        atf.main(["run", "--driver", "manual"])
    state = caught.value.args[0]
    assert state["cases"] == ["E1", "E2", "E3"] and state["heldout"] == ["EH1", "EH2"] and "acceptance" not in state


def test_cases_that_already_pass_do_not_cover_the_issue():
    message = atf.uncovered_stop({"issue": 179, "cases": ["D4"]}, 9.0, 9.8)
    assert "#179" in message and "D4" in message and "do not reproduce" in message
