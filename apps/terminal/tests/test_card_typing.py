"""A card that opens while you type: the sentence is not an answer, and nothing you approve is out of sight."""
from __future__ import annotations


import pytest

pytest.importorskip("prompt_toolkit")
pytest.importorskip("rich")

from prompt_toolkit.keys import Keys  # noqa: E402

from echospeak_cli.tui import app as A  # noqa: E402
from echospeak_cli.tui.dialog import CARD_GUARD_S  # noqa: E402

from test_layout_matrix import make_tui, render_live  # noqa: E402
from test_sessions import press, session, settle  # noqa: E402
from prompt_toolkit.application import create_app_session  # noqa: E402
from prompt_toolkit.application.current import set_app  # noqa: E402
from prompt_toolkit.input import create_pipe_input  # noqa: E402
from prompt_toolkit.key_binding.key_processor import KeyPress  # noqa: E402
from prompt_toolkit.output import DummyOutput  # noqa: E402

CARD = {"id": "apr1", "tool": "terminal", "summary": "Running `rm -rf build`", "args": {"command": "rm -rf build"},
        "grantable": True, "persistable": True, "scope_label": "terminal: rm"}


class Desk:
    """A terminal with a hand-moved clock and the decisions it sent."""

    def __init__(self, tui):
        self.tui, self.clock, self.sent = tui, 100.0, []
        tui.now = lambda: self.clock

        async def decide(aid, decision):
            self.sent.append((aid, decision))

        tui._send_decision = decide

    def card(self, **over):
        self.tui.open_dialog(self.tui._approval_dialog({**CARD, **over}))

    async def type(self, text, gap=0.12):
        for ch in text:
            self.clock += gap
            press(self.tui, Keys.Enter if ch == "\r" else ch)
        await settle(self.tui)

    async def key(self, *keys, after=0.0):
        self.clock += after
        press(self.tui, *keys)
        await settle(self.tui)


@pytest.mark.parametrize("gap", [0.03, 0.12, 0.35, 0.5])
def test_typing_through_a_card_is_not_an_answer_and_stays_in_the_message(gap):
    async def go(tui):
        desk = Desk(tui)
        await desk.type("ple", gap)
        desk.card()
        await desk.type("ase also check yes and c", gap)
        assert desk.sent == [] and tui.dialog is not None
        assert tui.buffer.text == "please also check yes and c"
        await desk.key("y", after=1.0)                      # after a pause it is an answer again
        assert desk.sent == [("apr1", "allow")] and tui.dialog is None
        assert tui.buffer.text == "please also check yes and c"
    session(go)


def test_a_word_the_card_does_not_know_starts_the_wait_again():
    async def go(tui):
        desk = Desk(tui)
        desk.card()
        desk.clock += 5                                     # a pause before the next word
        await desk.type("please\r")
        assert desk.sent == [] and tui.dialog is not None
    session(go)


def test_arrows_and_enter_meant_for_the_message_do_not_approve():
    async def go(tui):
        desk = Desk(tui)
        desk.card()
        await desk.key(Keys.Down, after=0.2)
        await desk.key(Keys.Enter, after=0.5)
        assert desk.sent == [] and tui.dialog.selected == -1
        await desk.key(Keys.Down, after=1.0)                # on purpose: the arrow, then Enter at once
        await desk.key(Keys.Enter, after=0.05)
        assert desk.sent == [("apr1", "allow")]
    session(go)


def test_a_key_held_down_answers_neither_the_card_nor_the_one_behind_it():
    async def go(tui):
        desk = Desk(tui)
        desk.card()
        desk.card(id="apr2")
        await desk.key("y", after=0.66)                     # the longest usual delay before a key repeats
        await desk.type("y" * 60, 0.03)
        assert desk.sent == []
        await desk.key("y", after=1.0)
        await desk.key("y", after=0.66)
        await desk.type("y" * 60, 0.03)
        assert desk.sent == [("apr1", "allow")] and tui.dialog.payload["id"] == "apr2"
    session(go)


@pytest.mark.parametrize("text", ["a", "3", "y", "check\nthis"])
def test_a_paste_goes_to_the_message_and_is_never_an_answer(text):
    async def go(tui):
        desk = Desk(tui)
        desk.card()
        desk.clock += 5
        tui.app.key_processor.feed(KeyPress(Keys.BracketedPaste, text))
        tui.app.key_processor.process_keys()
        await settle(tui)
        assert desk.sent == [] and tui.dialog is not None and tui.buffer.text == text
    session(go)


def test_a_burst_of_keys_from_a_script_or_an_old_terminals_paste_is_not_an_answer():
    async def go(tui):
        desk = Desk(tui)
        desk.card()
        await desk.key(*"also run it", after=5)             # one read: all of it is waiting at once
        assert desk.sent == [] and tui.dialog is not None
    session(go)


def test_backspace_while_typing_corrects_the_message():
    async def go(tui):
        desk = Desk(tui)
        await desk.type("chek")
        desk.card()
        await desk.key(Keys.Backspace, after=0.1)
        await desk.type("ck")
        assert tui.buffer.text == "check" and desk.sent == []
    session(go)


def test_escape_and_stop_work_at_once():
    async def go(tui):
        desk = Desk(tui)
        desk.card()
        await desk.key(Keys.Escape)
        assert tui.dialog.text_mode                         # "tell Echo what to do instead"
        await desk.key(Keys.Escape)
        assert desk.sent == [("apr1", "deny")]
        desk.card(id="apr2")
        await desk.key(Keys.ControlC)
        assert tui.dialog is None and desk.sent == [("apr1", "deny")]      # left waiting, not answered
    session(go)


def test_a_picker_you_opened_yourself_stays_quick():
    async def go(tui):
        desk = Desk(tui)
        fut = tui.ask("Pick", [A.Option("One", 1), A.Option("Two", 2)])
        await desk.key(Keys.Down, after=0.1)
        await desk.key(Keys.Enter, after=0.25)
        assert fut.done() and fut.result().value == 2
    session(go)


def test_the_wait_outlasts_the_usual_key_repeat_delay():
    assert CARD_GUARD_S > 0.66


# ── a long command ──────────────────────────────────────────────────
def _screen(command: str, width: int, height: int, **over) -> tuple[str, str]:
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        tui, out = make_tui()
        with set_app(tui.app):
            tui.dialog = tui._approval_dialog({**CARD, "summary": "Running a script", "args": {"command": command}, **over})
        rows, _want = render_live(tui, out, width, height)
        return "\n".join(rows), tui.dialog.full_text


LONG = "\n".join([f"echo step {i}" for i in range(1, 7)] + ["rm -rf ~/Documents", "echo done"])


def test_lines_left_out_are_counted_and_ctrl_g_shows_them():
    shown, full = _screen(LONG, 100, 40)
    assert "rm -rf ~/Documents" not in shown
    assert "2 more lines" in shown and "ctrl+g" in shown
    assert "\nrm -rf ~/Documents\necho done" in full        # as lines, not inside one JSON string


def test_a_command_that_fits_says_nothing_is_hidden():
    shown, _full = _screen("\n".join(LONG.split("\n")[:6]), 100, 40)
    assert "echo step 6" in shown and "more line" not in shown


@pytest.mark.parametrize("width", [40, 80, 120])
@pytest.mark.parametrize("height", [10, 11, 12, 13, 14, 16, 20])
def test_a_short_terminal_still_says_that_lines_are_missing(width, height):
    shown, _full = _screen(LONG, width, height)
    steps = sum(f"echo step {i}" in shown for i in range(1, 7))
    assert "rm -rf ~/Documents" not in shown
    assert "ctrl+g" in shown and (f"{8 - steps} more line" in shown or f"+{8 - steps} lines" in shown), shown


# ── keys that edit a message ────────────────────────────────────────
EDITING = [Keys.Left, Keys.Right, Keys.Home, Keys.End, Keys.Delete, Keys.Backspace, Keys.Tab, Keys.BackTab, Keys.ControlW,
           Keys.ControlU, Keys.ControlK, Keys.ControlA, Keys.ControlE, Keys.ControlJ, Keys.ControlLeft, Keys.ControlY,
           Keys.F5, Keys.Insert]


@pytest.mark.parametrize("key", EDITING)
@pytest.mark.parametrize("letter", ["a", "y"])
def test_editing_the_message_is_typing_too(key, letter):
    async def go(tui):
        desk = Desk(tui)
        await desk.type("fix it")
        desk.card()
        for _ in range(5):
            await desk.key(key, after=0.2)
        await desk.key(letter, after=0.05)
        assert desk.sent == [] and tui.dialog is not None
        await desk.key(key, after=3)                        # the same after a pause
        await desk.key(letter, after=0.15)
        assert desk.sent == []
        await desk.key("y", after=1)
        assert desk.sent == [("apr1", "allow")]
    session(go)


DIFF = {"op": "edit", "path": "/p/a.py", "display_path": "a.py", "language": "python", "added": 1, "removed": 0,
        "status": "proposed", "change_id": "c1", "hunks": [{"old_start": 1, "old_lines": 90, "new_start": 1, "new_lines": 91,
                                                           "lines": [["+", "new"]] + [[" ", f"line {i}"] for i in range(90)]}]}


@pytest.mark.parametrize("key", [Keys.Enter, Keys.PageUp, Keys.PageDown])
@pytest.mark.parametrize("card", ["command", "diff"])
@pytest.mark.parametrize("letter", ["a", "c", "y"])
def test_a_key_that_did_nothing_on_the_card_is_typing(key, card, letter):
    """A pause, Enter to send the message, and on with the next sentence."""
    async def go(tui):
        desk = Desk(tui)
        await desk.type("fix it")
        desk.card(**({"tool": "file_edit", "file_change": DIFF} if card == "diff" else {}))
        await desk.key(key, after=1.0)
        if card == "diff" and key == Keys.PageDown:
            assert tui.dialog.diff_top > 0                  # this one did something: it is reading
            tui.dialog.diff_top = 10 ** 6
            await desk.key(key, after=1.0)                  # to the end
            await desk.key(key, after=1.0)                  # at the end: nothing left to scroll
        await desk.key(letter, after=0.15)
        assert desk.sent == [] and tui.dialog is not None
        await desk.key("y", after=1.0)
        assert desk.sent == [("apr1", "allow")]
    session(go)


def test_scrolling_a_diff_is_reading_and_an_answer_may_follow_at_once():
    async def go(tui):
        desk = Desk(tui)
        desk.card(tool="file_edit", file_change=DIFF)
        await desk.key(Keys.PageDown, after=1.0)
        await desk.key("y", after=0.05)
        assert desk.sent == [("apr1", "allow")]
    session(go)


def test_backspace_after_a_pause_still_corrects_the_message():
    async def go(tui):
        desk = Desk(tui)
        await desk.type("chez")
        desk.card()
        await desk.key(Keys.Backspace, after=1.0)
        await desk.type("ck")
        assert tui.buffer.text == "check" and desk.sent == []
    session(go)


def test_choosing_and_the_mouse_do_not_start_the_wait_again():
    async def go(tui):
        desk = Desk(tui)
        desk.card()
        await desk.key(Keys.Down, after=1)
        tui.app.key_processor.feed(KeyPress(Keys.Vt100MouseEvent, "\x1b[<35;10;10M"))      # the mouse moved
        tui.app.key_processor.process_keys()
        await desk.key(Keys.Enter, after=0.05)
        assert desk.sent == [("apr1", "allow")]
    session(go)


def _start_up(tui, monkeypatch, count):
    """The question at start-up when the saved model is gone, with this many others to choose from."""
    saved = []
    models = [A.control.ModelInfo(f"model {i}", "ollama") for i in range(1, count + 1)]
    for name, value in {"connected_models": (models, {"provider": "ollama", "model": "gone"}), "gpu_vram_mib": 0,
                        "model_saved": (True, 8192)}.items():
        monkeypatch.setattr(A.control, name, lambda *a, _value=value, **k: _value)

    async def apply(model, only_chat=False):
        saved.append(model.name)
    tui._apply_model = apply
    tui.settings = {"use_local_models": True, "local": {"provider": "ollama", "model_name": "gone"}}
    tui.core.session = None
    return saved


async def _until_asked(tui):
    asking = A.asyncio.ensure_future(tui._model_setup())
    for _ in range(20):
        await A.asyncio.sleep(0)
    assert "isn't connected" in tui.dialog.body[0][1]
    return asking


@pytest.mark.parametrize("count", [2, 12])          # 12: the list has a filter
def test_the_model_question_at_start_up_waits_like_a_card(monkeypatch, count):
    async def go(tui):
        desk = Desk(tui)
        saved = _start_up(tui, monkeypatch, count)
        await desk.type("hello")
        asking = await _until_asked(tui)
        for key in (Keys.Enter, "2", Keys.Down, Keys.Enter):
            press(tui, key)
            desk.clock += 0.35
        assert tui.dialog is not None and saved == [] and tui.buffer.text == "hello2"
        assert tui.dialog.filter_text == ""
        desk.clock += 1
        if count > 9:
            press(tui, "1")                                     # on purpose: the filter, and Enter at once
            press(tui, "2")
            press(tui, Keys.Enter)
        else:
            press(tui, "2")
        await A.asyncio.wait([asking], timeout=2)
        assert saved == ["model 12" if count > 9 else "model 2"]
    session(go)


@pytest.mark.parametrize("count", [2, 12])
def test_typing_on_into_the_model_question_at_start_up_chooses_nothing(monkeypatch, count):
    async def go(tui):
        desk = Desk(tui)
        saved = _start_up(tui, monkeypatch, count)
        await desk.type("I have ")
        await _until_asked(tui)
        await desk.type("2 cats and 1 dog", gap=0.35)
        await desk.key(Keys.Enter, after=0.35)
        assert tui.dialog is not None and saved == [] and tui.buffer.text == "I have 2 cats and 1 dog"
    session(go)


@pytest.mark.parametrize("count", [2, 12])
@pytest.mark.parametrize("keys, chosen", [([Keys.Down, Keys.Enter], "model 1"), ([Keys.Up, Keys.Enter], "last"),
                                          (["2", Keys.Enter], "model 2")])         # a number, or the filter
def test_enter_after_a_pause_does_not_choose_the_model_at_start_up(monkeypatch, count, keys, chosen):
    async def go(tui):
        desk = Desk(tui)
        saved = _start_up(tui, monkeypatch, count)
        await desk.type("hello")
        asking = await _until_asked(tui)
        assert tui.dialog.selected == -1 and "❯" not in "".join(t for _s, t in tui._dialog_text())
        for _ in range(2):
            await desk.key(Keys.Enter, after=2)                 # to send the message
        assert tui.dialog is not None and saved == [] and tui.buffer.text == "hello"
        for key in keys:                                        # on purpose, one key at a time
            if tui.dialog is not None:
                await desk.key(key, after=2)
        await A.asyncio.wait([asking], timeout=2)
        assert saved == [f"model {count}" if chosen == "last" else chosen]
    session(go)


def test_the_model_list_you_open_yourself_starts_on_the_current_model(monkeypatch):
    async def go(tui):
        desk = Desk(tui)
        _start_up(tui, monkeypatch, 3)
        for current, chosen in ((("ollama", "model 2"), "model 2"), (("", ""), "model 1")):
            picking = A.asyncio.ensure_future(tui._pick_model(A.control.connected_models()[0], current))
            for _ in range(20):
                await A.asyncio.sleep(0)
            desk.clock += 0.35
            press(tui, Keys.Enter)
            assert (await A.asyncio.wait_for(picking, 2)).name == chosen
    session(go)


def test_the_model_list_you_open_yourself_keeps_the_short_wait(monkeypatch):
    async def go(tui):
        desk = Desk(tui)
        _start_up(tui, monkeypatch, 2)
        picking = A.asyncio.ensure_future(tui._pick_model(A.control.connected_models()[0], ("ollama", "model 1")))
        for _ in range(20):
            await A.asyncio.sleep(0)
        desk.clock += 0.35
        press(tui, "2")
        assert (await A.asyncio.wait_for(picking, 2)).name == "model 2"
    session(go)


# ── a card in a very small window ───────────────────────────────────
SMALL = [(80, 8), (80, 7), (80, 6), (60, 8), (40, 8), (120, 8)]


@pytest.mark.parametrize("width,height", SMALL)
@pytest.mark.parametrize("args", [{"command": "rm -rf build"}, {"code": "import os\nos.remove('x')"}])
def test_a_card_that_cannot_show_the_action_says_so_and_only_allows_once(width, height, args):
    async def go(tui):
        desk = Desk(tui)
        tui.width, tui.height = (lambda: width), (lambda: height)
        desk.card(args=args, summary="Run a program", tool="terminal" if "command" in args else "python")
        tui._forget_plan()
        footer = "".join(t for _s, t in tui._dialog_footer())
        assert "not shown" in footer and "ctrl+g" in footer
        for key in ("c", "a", "2", "3"):
            await desk.key(key, after=1)
            assert desk.sent == [] and tui.dialog is not None, key
        tui.dialog.selected = -1
        await desk.key(Keys.Down, Keys.Down, after=1)       # to "for this chat", then Enter
        await desk.key(Keys.Enter, after=1)
        assert desk.sent == []
        await desk.key("y", after=1)
        assert desk.sent == [("apr1", "allow")]
    session(go)


@pytest.mark.parametrize("width,height", [(80, 9), (80, 10), (40, 10), (20, 12), (24, 14), (60, 14), (100, 30)])
def test_from_nine_rows_the_command_itself_is_on_the_card(width, height):
    shown, _full = _screen("rm -rf build", width, height, summary="A long summary of what this is about to do " * 4)
    if width > 40:
        assert "$ rm -rf build" in shown, shown
    else:
        assert "$ rm" in shown, shown


def test_with_one_row_a_card_with_plain_arguments_keeps_its_title():
    shown, _full = _screen("", 80, 8, args={"code": "import os"}, grantable=False, persistable=False, summary="Run some code")
    assert "Run some code" in shown and "not shown" in shown


def test_a_card_with_room_accepts_the_wider_answers():
    async def go(tui):
        desk = Desk(tui)
        desk.card()
        await desk.key("c", after=1)
        desk.card(id="apr2")
        await desk.key("a", after=1)
        assert desk.sent == [("apr1", "always"), ("apr2", "persist")]
    session(go)
