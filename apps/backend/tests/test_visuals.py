"""Visuals in chat (agent/lean/visuals.py): the ```visual block, its content policy, and the figures check.

The policy cases live in apps/web/src/widgets/visual-cases.json, shared with the desktop's own implementation
(visualPolicy.ts, checked in a real browser by apps/desktop/scripts/check-visual-frame-browser.cjs), so the two
can't drift apart.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.lean import chat_mode, prompt, visuals

CASES = json.loads((Path(__file__).resolve().parents[2] / "web/src/widgets/visual-cases.json").read_text())["cases"]


def _body(case: dict) -> str:
    """A case's markup; "pad" adds that many spaces inside the root element, before its closing tag."""
    pad = " " * int(case.get("pad", 0))
    return case["body"].replace("</svg>", pad + "</svg>", 1) if pad else case["body"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_policy_gives_the_shared_verdict(case):
    verdict = visuals.review(visuals.parse_block(_body(case)))
    assert (verdict.outcome, verdict.removed) == (case["outcome"], case["removed"])
    if case["outcome"] != "rejected":
        assert verdict.text == case["text"]


def test_a_block_has_headers_then_markup():
    v = visuals.parse_block("title: Spending\ntext: It rose.\nsource: your message\n\n<svg viewBox='0 0 1 1'></svg>")
    assert (v.title, v.text, v.source, v.kind) == ("Spending", "It rose.", "your message", "svg")
    assert v.body.startswith("<svg") and v.headers == {"title", "text", "source"}
    html = visuals.parse_block("title: Plans\n<div>x</div>")
    assert html.kind == "html" and html.text == "" and "text" not in html.headers


def test_visuals_are_found_in_a_reply_in_order():
    reply = ("Here you go.\n\n```visual\ntitle: One\ntext: a\n<svg></svg>\n```\n\nAnd:\n\n"
             "```visual\ntitle: Two\ntext: b\n<div>2</div>\n```\n\n```python\nprint(1)\n```")
    assert [v.title for v in visuals.find_visuals(reply)] == ["One", "Two"]


# ── the figures check ───────────────────────────────────────────────────────
SPENDING = ("```visual\ntitle: Spending\ntext: Spending rose from $1,240 in January to $1,610 in June.\n"
            "source: your message\n<svg viewBox='0 0 640 300'>"
            "<text>0</text><text>500</text><text>1000</text><text>1500</text>"      # axis ticks
            "<text>Jan 2026</text><text>$1,240</text><text>Jun 2026</text><text>$1,610</text>{extra}</svg>\n```")


def test_figures_from_the_users_message_are_found():
    messages = [{"role": "system", "content": "1950"}, {"role": "user", "content": "Jan 1240, Jun 1,610. Chart it."}]
    assert visuals.notes(SPENDING.format(extra=""), messages) == []


def test_an_invented_figure_is_noted_and_its_own_words_never_count_as_data():
    messages = [{"role": "user", "content": "Jan 1240, Jun 1,610. Chart it."},
                {"role": "assistant", "content": "Average was $1,425 and growth 29.8%."}]   # the model's own words
    notes = visuals.notes(SPENDING.format(extra="<text>avg $1,425</text><text>+29.8%</text>"), messages)
    assert len(notes) == 1
    assert "“Spending”: 2 figures not found" in notes[0] and "$1,425 · 29.8%" in notes[0]
    assert notes[0].endswith("Treat them as unverified.")
    one = visuals.notes(SPENDING.format(extra="<text>avg $1,425</text>"), messages[:1])
    assert one == ["Visual “Spending”: 1 figure not found in this conversation's data ($1,425). Treat it as unverified."]


def test_tool_results_count_as_data():
    messages = [{"role": "user", "content": "Chart my spending file."},
                {"role": "tool", "content": "month,total\nJan,1240\nJun,1610\nMar,1425"}]
    assert visuals.notes(SPENDING.format(extra="<text>$1,425</text>"), messages) == []


def test_data_that_steps_evenly_is_not_an_axis():
    """1610 → 1425 → 1240 steps by 185: data, not ticks. Found by the singular-note test: $1,425 was dropped."""
    assert [r for r, _ in visuals.figures("$1,610 avg $1,425 then $1,240")] == ["$1,610", "$1,425", "$1,240"]
    assert [r for r, _ in visuals.figures("100 75 50 25 0 Phone A 21")] == ["21"]
    assert [r for r, _ in visuals.figures("0 0.5 1.0 1.5 rate 0.82")] == ["0.82"]
    assert [r for r, _ in visuals.figures("Weeks 12 15 14 18 20")] == ["12", "15", "14", "18", "20"]


def test_years_single_digits_and_axis_ticks_are_not_figures():
    raw = [r for r, _ in visuals.figures("2026 0 250 500 750 1000 step 3 of 5, total 1,234.5 and 12%")]
    assert raw == ["1,234.5", "12%"]


def test_a_rejected_visual_gets_no_figures_note():
    reply = "```visual\ntitle: x\ntext: 999999\n<script>1</script>\n```"
    assert visuals.notes(reply, [{"role": "user", "content": "hi"}]) == []


# ── the prompt ─────────────────────────────────────────────────────────────
def test_the_guide_is_taught_only_when_the_setting_is_on(monkeypatch):
    persona = type("P", (), {"id": "echo", "name": "Echo", "soul": "", "description": "", "title": ""})()
    monkeypatch.delenv("LEAN_CHAT_VISUALS", raising=False)
    assert visuals.guide() == ""
    monkeypatch.setenv("LEAN_CHAT_VISUALS", "1")
    assert visuals.guide() == visuals.GUIDE
    assert "```visual" in visuals.GUIDE and "Never invent example data" in visuals.GUIDE
    assert "## Visuals" in chat_mode.build_prompt(persona=persona, model="m", clock=False)
    monkeypatch.setenv("LEAN_CHAT_VISUALS", "0")
    assert "## Visuals" not in chat_mode.build_prompt(persona=persona, model="m", clock=False)


def test_the_guides_own_example_passes_the_policy_and_the_figures_check():
    example = visuals.GUIDE.split("```visual\n", 1)[1].split("\n```", 1)[0]
    visual = visuals.parse_block(example)
    assert visuals.review(visual).outcome == "ok"
    assert visuals.unfound_figures(visual, [{"role": "user", "content": "A lasts 21 hours, B 18."}]) == []
