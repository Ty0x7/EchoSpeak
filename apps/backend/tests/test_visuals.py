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


def test_a_refused_visual_still_has_the_lines_it_shows_checked():
    """s12 security review: a refused visual is replaced by its title and text: line (VisualFrame.tsx), so an invented
    number there is on screen. (Until this review, a refused visual got no note at all.)"""
    reply = "```visual\ntitle: x\ntext: 999999\n<script>1</script>\n```"
    assert visuals.notes(reply, [{"role": "user", "content": "hi"}]) == [
        "Visual “x”: 1 figure not found in this conversation's data (999999). Treat it as unverified."]
    assert visuals.notes(reply, [{"role": "user", "content": "it was 999,999"}]) == []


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


# ── s12 security review: the figures check must not stay silent where a browser draws numbers ─────────────────
SPEND = [{"role": "user", "content": "Chart my spending: Jan 1240, Jun 1610."}]
CHART = "<svg viewBox='0 0 640 300' xmlns='http://www.w3.org/2000/svg'>{}</svg>"


def _reply(body, fence="```visual", close="```", title="Spending"):
    return f"{fence}\ntitle: {title}\ntext: Spending rose.\nsource: your message\n{body}\n{close}"


def test_one_fence_grammar_with_the_desktop():
    shown = CHART.format("<text>Total $4,875,000</text>")
    for fence, close in (("~~~visual", "~~~"), ("```Visual", "```"), ("```visual chart", "```"), ("   ```visual", "   ```"),
                         ("````visual", "````")):
        assert len(visuals.find_visuals(_reply(shown, fence, close))) == 1, fence
        assert visuals.notes(_reply(shown, fence, close), SPEND), fence
    for fence in ("    ```visual", "> ```visual", "- ```visual", "```visualise", "```py visual"):
        assert visuals.find_visuals(_reply(shown, fence)) == [], fence
    inside_code = "````markdown\n" + _reply(shown) + "\n````"
    assert visuals.find_visuals(inside_code) == []
    unclosed = "Here:\n```visual\ntitle: t\n" + shown
    assert [v.title for v in visuals.find_visuals(unclosed)] == ["t"]
    assert visuals.has_visual(_reply(shown, "~~~visual", "~~~")) and not visuals.has_visual("no visual here")


def test_numbers_the_old_check_skipped_are_figures_now():
    def missing(body, title="Spending", messages=SPEND):
        return visuals.unfound_figures(visuals.parse_block(f"title: {title}\n{body}"), messages)
    assert missing(CHART.format("<text>Visitors 1,950</text><text>Sales 2,048</text>")) == ["1,950", "2,048"]
    assert missing(CHART.format("<text>A $100</text><text>B $200</text><text>C $300</text>")) == ["$100", "$200", "$300"]
    assert missing(CHART.format("<text>A 25%</text><text>B 50%</text><text>C 75%</text>")) == ["25%", "50%", "75%"]
    assert missing(CHART.format("<text>$<tspan>4</tspan><tspan>8</tspan><tspan>7</tspan><tspan>5</tspan></text>")) == ["$4875"]
    assert missing(CHART.format("<text>Total 48<!-- -->75000</text>")) == ["4875000"]
    assert missing(CHART.format("<text>USD4875000</text>")) == ["4875000"]
    assert missing(CHART.format("<text>Jan</text>"), title="Spending hit $4,875,000") == ["$4,875,000"]
    assert missing("<div><video><p>Total $4,875,000</p></video></div>") == ["$4,875,000"]   # not drawn, still read


def test_axes_years_and_words_are_still_not_figures():
    def missing(body):
        return visuals.unfound_figures(visuals.parse_block(body), SPEND)
    assert missing(CHART.format("<text>0</text><text>500</text><text>1000</text><text>Jan 1240</text>")) == []
    assert missing(CHART.format("<text>100</text><text>75</text><text>50</text><text>25</text>")) == []
    assert missing(CHART.format("<text>0%</text><text>25%</text><text>50%</text><text>Q3 2024 x86</text>")) == []


def test_a_figure_keeps_its_unit():
    def missing(drawn, data):
        return visuals.unfound_figures(visuals.parse_block(CHART.format(f"<text>{drawn}</text>")),
                                       [{"role": "user", "content": data}])
    assert missing("Jan $1,240M", "Jan 1240") == ["$1,240M"]
    assert missing("Jan $1,240M", "Revenue ($M): Jan 1240") == []
    assert missing("Jan $1,240M", "Jan revenue 1240000000") == []
    assert missing("Jan $1.24B", "Jan revenue $1,240M") == []
    assert missing("Share 45%", "share 0.45") == []
    assert missing("A $100 B $250", "A 100, B 250") == []      # "$100 B" is a figure and a label


def test_the_check_reads_the_data_once():
    import time
    data = [{"role": "tool", "content": " ".join(str(n) for n in range(100_000, 300_000))}]   # about 1.4 MB
    drawn = "".join(f"<text>{n * 7 + 3}</text>" for n in range(4_000))
    start = time.monotonic()
    visuals.unfound_figures(visuals.parse_block(f"title: t\n<div>{drawn}</div>"), data)
    assert time.monotonic() - start < 5          # 47 s for 4,000 figures in 1 MB before


def test_unreadable_markup_says_its_figures_were_not_checked(monkeypatch):
    def broken(self, data):
        raise ValueError("parser fault")
    monkeypatch.setattr(visuals._Walker, "feed", broken)
    notes = visuals.notes(_reply(CHART.format("<text>Total $4,875,000</text>")), SPEND)
    assert notes == ["Visual “Spending”: its drawing could not be read here, so its figures were not checked. "
                     "Treat its numbers as unverified."]


def test_the_loop_checks_every_fence_the_desktop_draws():
    import inspect
    from agent.lean import loop
    source = inspect.getsource(loop)
    assert '"```visual" in self._answer_text()' not in source
    assert '"visual" in self._answer_text().lower()' in source
