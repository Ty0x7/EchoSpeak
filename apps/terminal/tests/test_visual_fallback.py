"""```visual blocks in the TUI: their text, never their markup (the desktop draws them in a sealed frame)."""
import re

from echospeak_cli.tui import blocks
from echospeak_cli.tui.blocks import MarkdownBlock
from echospeak_cli.tui.theme import ASCII_GLYPHS, Caps

ANSI = re.compile(r"\x1b\[[0-9;]*m")
VISUAL = ("```visual\ntitle: Battery by phone\ntext: Phone A lasts 21 hours and Phone B 17.\nsource: your message\n"
          '<svg viewBox="0 0 640 200"><rect width="9" height="4" fill="var(--c1)"/><text>Phone A 21</text></svg>\n```')


def shown(text: str, caps: Caps = Caps(), width: int = 80) -> str:
    return ANSI.sub("", blocks._markdown(MarkdownBlock(text=text, bullet=True), width, caps))


def test_a_visual_shows_its_title_text_and_source_never_its_markup():
    out = shown(f"Here they are.\n\n{VISUAL}\n\nPhone A wins.")
    assert "▣ Visual · Battery by phone" in out
    assert "Phone A lasts 21 hours and Phone B 17." in out
    assert "stated source: your message · open this conversation in the desktop app to see" in out
    assert "<svg" not in out and "rect" not in out and "var(--c1)" not in out
    assert out.index("Here they are.") < out.index("Battery by phone") < out.index("Phone A wins.")


def test_while_it_is_written_only_a_placeholder_shows():
    out = shown('```visual\ntitle: Battery by phone\ntext: Phone A\n<svg viewBox="0 0 640 200"><rect width=')
    assert "Battery by phone · preparing…" in out and "<svg" not in out and "rect" not in out


def test_ascii_terminals_and_missing_headers():
    out = shown("```visual\n<svg><rect/></svg>\n```", Caps(ascii=True, glyphs=ASCII_GLYPHS))
    assert "[visual] Visual - Visual" in out and "open this conversation in the desktop app" in out and out.isascii()


def test_header_text_is_shown_as_text_not_markdown():
    out = shown("```visual\ntitle: **bold** [link](http://x) <b>\ntext: # not a heading\n<svg/>\n```")
    assert "**bold** [link](http://x) <b>" in out and "# not a heading" in out


def test_other_code_blocks_are_untouched_even_when_they_show_a_visual_block():
    example = "````markdown\n" + VISUAL + "\n````"
    assert blocks.visual_fallbacks(example, Caps()) == example
    code = "```python\nvisual = 1\n```"
    assert blocks.visual_fallbacks(code, Caps()) == code
    assert "<svg" in shown(example)


def test_the_same_fences_as_the_desktop_and_the_source_is_stated():
    """s12 security review: one fence grammar everywhere; the model's source: line is what it stated, not a check."""
    body = "title: Battery\ntext: Phone A 21 hours.\nsource: your message\n<svg viewBox='0 0 9 9'></svg>\n"
    for fence, close in (("```visual chart", "```"), ("~~~Visual", "~~~"), ("   ```visual", "   ```")):
        out = blocks.visual_fallbacks(f"{fence}\n{body}{close}", Caps())
        assert "Battery" in out and "<svg" not in out, fence
        assert "stated source: your message" in out, fence
    assert "<svg" in blocks.visual_fallbacks(f"```visualise\n{body}```", Caps())
