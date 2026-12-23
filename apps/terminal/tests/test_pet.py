"""Pixel Echo beside the input (tui/pet.py): he shows what is really happening, keeps to his own column, and holds still
when asked to."""
from __future__ import annotations

import time

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.application.current import set_app
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from echospeak_cli.tui import app as A
from echospeak_cli.tui import avatar, blocks as B
from echospeak_cli.tui import pet as P
from echospeak_cli.tui.motion import STALL_DIM_MS, frag_width
from echospeak_cli.tui.state import Run
from echospeak_cli.tui.theme import ASCII_GLYPHS, Caps, detect, pt_style_dict

from test_layout_matrix import STATES, make_tui, render_live
from test_tui import plain

CAPS = Caps()
ASCII = Caps(ascii=True, glyphs=ASCII_GLYPHS)
MOODS = ["arrive", "idle", "typing", "think", "read", "work", "write", "ask", "stop", "happy", "proud", "sad", "sleep",
         "wait"]
SIZES = [P.LARGE, P.SMALL]


def run_with(*events: dict, now: float = 100.0) -> Run:
    run = Run("r", now, glyphs=CAPS.glyphs)
    run.feed({"type": "agent_start", "message_id": "m", "agent": {"id": "echo", "name": "Echo"}}, now)
    for evt in events:
        run.feed({"message_id": "m", **evt}, now)
    return run


def tool(name: str) -> dict:
    return {"type": "tool_start", "id": "t", "name": name, "label": name}


THINKING = {"type": "reasoning_delta", "text": "hm"}
ANSWER = {"type": "agent_token", "data": "Here it is."}


# ── what is happening ───────────────────────────────────────────────
@pytest.mark.parametrize("events,mood", [
    ([], "wait"),                                    # the model has not said anything yet: nothing to claim
    ([THINKING], "think"),
    ([tool("file_read")], "read"), ([tool("web_search")], "read"), ([tool("memory_search")], "read"),
    ([tool("file_edit")], "work"), ([tool("terminal")], "work"), ([tool("something_new")], "work"),
    ([tool("delegate_to_agent")], "wait"),
    ([ANSWER], "write"),
    ([tool("terminal"), {"type": "approval_request", "id": "a", "tool": "terminal", "summary": "rm"}], "ask"),
    ([{"type": "approval_request", "id": "a", "kind": "question", "question": "Which?"}], "ask"),
])
def test_his_mood_is_what_the_run_is_doing(events, mood):
    assert P.mood_of(run_with(*events), 100.1) == mood


def test_a_silent_model_is_waited_for_and_a_stop_wins():
    run = run_with(THINKING)
    assert P.mood_of(run, 100 + STALL_DIM_MS / 1000 + 1) == "wait", "the status line says waiting on the model"
    run = run_with(tool("terminal"))
    assert P.mood_of(run, 500) == "work", "a long command is still running"
    run.stopping = True
    assert P.mood_of(run, 500) == "stop"


def ended(journal="completed", *, text="Done.", verification="", status="completed", **fields) -> str:
    run = run_with()
    run.final_text = text
    run.work = {"status": status, "verification": verification}
    for key, value in fields.items():
        setattr(run, key, value)
    return P.result_of(run, journal)


def test_only_a_finished_run_gets_a_happy_hop():
    assert ended() == "happy"
    assert ended(verification="Checks pass") == "proud"
    for journal in ("failed", "cancelled", "interrupted"):
        assert ended(journal) == "sad"
    assert ended(success=False) == ended(error="boom") == "sad"
    assert ended(outcome={"status": "stopped"}) == "sad"
    assert ended(verification="not delivered") == ended(verification="not verified: the last check failed") == "sad"
    # Neither a success nor a failure: he says nothing.
    assert ended(unfinished=True) == ended(text="") == ended("detached") == ended(decisions={"t": "deny"}) == ""
    assert ended(decisions={"t": "deny"}, verification="blocked") == "", "you said no; that is not a failure"


def test_after_a_run_he_calms_down_falls_asleep_and_a_key_wakes_him():
    pet, run = P.Pet(0.0), run_with(ANSWER, now=1.0)
    run.final_text = "Here it is."
    pet.look(run, 2.0)
    pet.run_ended(run, "completed", 10.0)
    assert pet.look(None, 10.1)[0] == "happy"
    assert pet.look(None, 14.0)[0] == "idle"
    pet.run_ended(run, "failed", 14.0)
    assert pet.look(None, 14.1)[0] == "sad"
    pet.typed = 14.2
    assert pet.look(None, 14.3)[0] == "typing", "you have moved on, and so has he"
    assert pet.look(None, 14.0 + P.NAP_MS / 1000 + 1)[0] == "sleep"
    pet.touched = 60.0
    assert pet.look(None, 60.1)[0] == "idle"
    pet.typed = 61.0
    assert pet.look(None, 61.1)[0] == "typing"
    assert pet.look(None, 62.0, asking=True)[0] == "ask", "a held approval opened later still needs an answer"


def test_a_step_that_is_over_at_once_does_not_make_him_twitch():
    pet = P.Pet(0.0)
    pet.look(run_with(THINKING, now=1.0), 1.0)
    assert pet.look(run_with(tool("file_read"), now=1.1), 1.1)[0] == "arrive"
    pet.arrived = -10.0
    assert pet.look(run_with(tool("file_read"), now=1.1), 1.1)[0] == "think"
    assert pet.look(run_with(tool("file_read"), now=1.6), 1.6)[0] == "read"


# ── how it looks ─────────────────────────────────────────────────────
@pytest.mark.parametrize("caps", [CAPS, ASCII, Caps(color=False)], ids=["blocks", "ascii", "no-color"])
@pytest.mark.parametrize("size", SIZES, ids=["large", "small"])
def test_every_frame_has_the_same_size_and_only_known_styles(size, caps):
    known = {"", *(f"class:{name}" for name in pt_style_dict(caps))}
    for mood in MOODS:
        for t in range(0, 14_000, 40):
            rows = P.draw(P.pose(mood, t, size), size, caps)
            assert len(rows) == P.ROWS and all(frag_width(row) == size.column for row in rows), (mood, t)
            assert all(row[0][1].startswith(" ") for row in rows), "a blank cell keeps him off the text"
            assert {style for row in rows for style, _t in row} <= known
            if caps.ascii:
                assert all(text.isascii() for row in rows for _s, text in row)


@pytest.mark.parametrize("size", SIZES, ids=["large", "small"])
def test_the_moods_look_different_even_without_motion_colour_or_blocks(size):
    def still(mood, caps):
        return "\n".join("".join(t for _s, t in row) for row in P.draw(P.pose(mood, 0, size, moving=False), size, caps))

    for caps in (CAPS, ASCII):
        looks = {mood: still(mood, caps) for mood in ("idle", "think", "ask", "proud", "sad", "sleep")}
        assert len(set(looks.values())) == len(looks), looks
    assert "!" in still("ask", ASCII) and "z" in still("sleep", ASCII)


@pytest.mark.parametrize("size", SIZES, ids=["large", "small"])
def test_his_eyes_never_disappear_and_never_leave_his_face(size):
    for mood in MOODS[1:]:
        for t in range(0, 7000, 40):
            p = P.pose(mood, t, size)
            eyes = P.SMALL_EYES.get(p.eyes, p.eyes) if size is P.SMALL else p.eyes
            w, h = size.w + 2 * p.wide, max(3, size.h + p.tall)
            face = avatar.sprite(w, h, eyes, max(-size.apart, min(size.apart, p.dx)), p.dy, size.apart)
            assert "." not in face[0] + face[-1] + "".join(r[0] + r[-1] for r in face), (mood, t)
            assert "." in "".join(face), (mood, t)


def test_reduced_motion_never_moves():
    pet, still = P.Pet(0.0), Caps(reduced_motion=True)
    frames = {str(pet.rows(None, t / 10, P.LARGE, still)) for t in range(0, 400)}
    assert len(frames) == 1
    run = run_with(tool("terminal"), now=41.0)
    assert len({str(pet.rows(run, 41 + t / 10, P.LARGE, still)) for t in range(0, 90)}) == 1


def test_asleep_for_long_he_stops_moving_altogether():
    late = {P.pose("sleep", P.STILL_MS + t, P.LARGE) for t in range(0, 60_000, 100)}
    assert len(late) == 1


# ── on screen ────────────────────────────────────────────────────────
def test_he_gets_smaller_and_then_steps_out():
    assert P.size_for(120, 36) is P.size_for(100, P.MIN_HEIGHT) is P.LARGE
    assert P.size_for(99, 24) is P.size_for(72, P.MIN_HEIGHT) is P.SMALL
    assert P.size_for(71, 40) is None and P.size_for(160, P.MIN_HEIGHT - 1) is None


def screen(tui, out, width, height):
    return render_live(tui, out, width, height)[0]


def test_nothing_moves_when_his_mood_changes_and_text_keeps_out_of_his_column():
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        for width, height in ((120, 36), (80, 24), (72, P.MIN_HEIGHT)):
            for state in STATES:
                tui, out = make_tui()
                out.size = Size(rows=height, columns=width)
                with set_app(tui.app):
                    STATES[state](tui)
                size = tui._pet_size()
                if size is None:
                    assert tui.browser is not None
                    continue
                tui.pet.arrived = tui.now() - 60
                edge = width - size.column
                seen, plans = set(), set()
                for mood in MOODS:
                    tui.pet.look = lambda *a, mood=mood, **kw: (mood, 700.0)
                    rows = screen(tui, out, width, height)
                    assert any("█" in row[edge:] for row in rows[-P.ROWS:]), (state, mood, "he is there")
                    assert all(not row[edge:edge + 1].strip() for row in rows[-P.ROWS:]), (state, mood)
                    text = [row.rstrip() for row in rows[:-P.ROWS]] + [row[:edge].rstrip() for row in rows[-P.ROWS:]]
                    seen.add("\n".join(text))
                    plans.add(tuple(sorted(tui._plan().items())))
                assert len(plans) == 1, (state, "every section keeps its rows")
                if tui.run is None:                    # a running step's own clock and glyph may tick meanwhile
                    assert len(seen) == 1, state


def test_he_is_not_there_before_a_conversation_in_the_session_list_or_when_turned_off():
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        tui, out = make_tui()
        out.size = Size(rows=36, columns=120)
        assert tui._pet_size() is P.LARGE and tui._live_w() == 120 - P.LARGE.column
        tui.welcome = tui._banner()
        assert tui._pet_size() is None and tui._live_w() == 120
        tui._commit_welcome()
        tui.core.session = None
        assert tui._pet_size() is None, "a note before the first message is not a conversation"
        off, out = make_tui(Caps(pet=False))
        out.size = Size(rows=36, columns=120)
        assert off._pet_size() is None
    assert detect({"ECHO_TUI_PET": "0"}).pet is False and detect({}).pet is True


def test_without_the_banner_face_he_lives_in_the_corner_from_the_start(monkeypatch):
    monkeypatch.setattr(avatar, "BANNER_FACE", False)
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        tui, out = make_tui()
        out.size = Size(rows=36, columns=120)
        tui.core.session = None
        tui.welcome = tui._banner()
        tui.welcome.last = "Last here"
        rows = plain(B.render(tui.welcome, 100, CAPS)).strip("\n").splitlines()
        assert rows[0].startswith("EchoSpeak") and any(row.startswith("Last here") for row in rows)
        assert tui._pet_size() is P.LARGE


def test_a_key_finishes_the_entrance_and_idle_frames_are_only_drawn_when_they_differ():
    with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
        tui, out = make_tui()
        out.size = Size(rows=36, columns=120)
        tui.welcome, tui.welcome_t0 = tui._banner(), tui.now()
        assert tui._welcome_face() != avatar.FACE_REST
        tui._on_key()
        assert tui._welcome_face() == avatar.FACE_REST
        tui._commit_welcome()

        clock, draws = [time.monotonic()], []
        tui.now = lambda: clock[0]
        tui.app.invalidate = lambda: draws.append(clock[0])
        tui.pet = P.Pet(clock[0])
        for limit, seconds in ((4.0, 30), (1.5, 30)):         # awake, then asleep
            draws.clear()
            end = clock[0] + seconds
            while clock[0] < end:
                clock[0] += tui._animate()
            assert 0 < len(draws) / seconds < limit
            clock[0] += 20
        clock[0] += P.STILL_MS / 1000
        tui._animate()
        draws.clear()
        for _ in range(200):
            clock[0] += tui._animate()
        assert draws == [], "a forgotten terminal draws nothing"
