"""Pixel Echo beside the input: a small square that acts out what is really going on. Pure, no I/O, no clock reads.

Two questions, kept apart:

- *What is happening?* ``mood_of`` (a run in progress) and ``result_of`` (one that just ended) read the same run state
  the status line and the outcome line read (tui/state.py). They invent nothing: a run nobody can judge gets no
  happy hop, and a model that has gone quiet is waited for, not "thinking".
- *What does that look like now?* ``pose`` turns a mood and the milliseconds it has lasted into a pose, ``draw`` turns
  the pose into rows of exactly the same size every time, so nothing around Echo ever moves.

Echo has a column of his own at the right of the input and the footer (``size_for``). Nothing is drawn over text, and
on a terminal too small to spare the columns he steps out.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from . import avatar as A
from .motion import STALL_DIM_MS, Fragments
from .state import VERIFIED, Run, bucket_of
from .theme import Caps

# ── room ─────────────────────────────────────────────────────────────
ROWS = 4               # the least the input and the footer take: rule, input, rule, footer
MIN_HEIGHT = 16        # under this every row of text counts more than he does


@dataclass(frozen=True)
class Size:
    min_width: int     # terminal columns from which this size is used
    column: int        # cells he takes at the right edge, a blank one first
    w: int             # his body, in half-cells and half-rows
    h: int
    apart: int         # half-cells between the middle and each eye
    jump: int          # the highest jump that stays inside his rows


LARGE = Size(min_width=100, column=11, w=14, h=6, apart=2, jump=2)
SMALL = Size(min_width=72, column=9, w=10, h=4, apart=1, jump=4)


def size_for(width: int, height: int) -> Optional[Size]:
    if height < MIN_HEIGHT:
        return None
    return next((s for s in (LARGE, SMALL) if width >= s.min_width), None)


# ── what is happening ────────────────────────────────────────────────
READING = {"search", "pages", "prices", "images", "videos", "read", "look", "memory"}
FAILED_ENDS = {"failed", "error", "cancelled", "canceled", "interrupted", "stopped"}
NOT_DONE = {"not delivered", "not verified: the last check failed", "blocked"}
LASTS_MS = {"happy": 2600, "proud": 3000, "sad": 8000}   # how long the end of a run stays on his face
NAP_MS = 45_000          # nothing pressed and nothing running for this long: asleep
STILL_MS = 180_000       # and after this long asleep he stops moving, so a forgotten terminal draws nothing
TYPING_MS = 1500


def mood_of(run: Run, now: float) -> str:
    """What the run is doing, in the order the status line decides it (state.Run.activity)."""
    if run.stopping:
        return "stop"
    working = run.working()
    if run.needs_ok() or any(m.last in {"approval", "question"} for m in working):
        return "ask"
    tools = run.running_tools()
    if tools:
        kind = bucket_of(tools[-1].name)
        return "read" if kind in READING else "wait" if kind == "team" else "work"
    if (now - run.last_event) * 1000 >= STALL_DIM_MS:
        return "wait"    # the status line says "waiting on the model"
    last = working[-1].last if working else ""
    if last == "text":
        return "write"
    return "think" if last else "wait"    # "": the model has not said anything yet


def result_of(run: Run, journal: str) -> str:
    """How a run that just ended leaves him: "proud" (checked), "happy" (finished), "sad", or "" when it is neither."""
    work = run.work or {}
    verification = str(work.get("verification") or "").strip().lower()
    denied = "deny" in run.decisions.values()     # your choice, not his failure
    if (journal in FAILED_ENDS or run.error or run.success is False or (verification in NOT_DONE and not denied)
            or (run.outcome or {}).get("status") == "stopped" or work.get("status") in {"failed", "interrupted"}):
        return "sad"
    if journal != "completed" or run.unfinished or denied or not (run.final_text or run.finished_tools):
        return ""
    return "proud" if verification in VERIFIED else "happy"


# ── how it looks ─────────────────────────────────────────────────────
@dataclass(frozen=True)
class Pose:
    up: int = 0             # half-rows off the floor
    wide: int = 0           # half-cells added on each side
    tall: int = 0           # half-rows added
    eyes: str = "open"
    dx: int = 0             # where he looks
    dy: int = 0
    mark: str = ""          # what is beside him: "!", "z", "think", "dust", "spark"
    step: int = 0           # how far that mark is


def _bounce(t: float, period: float, peak: int, **kw) -> Pose:
    """One bounce every ``period`` ms: pressed flat, up and down again, and a moment on the floor."""
    s = (t % period) / period
    if s < 0.16:
        return Pose(wide=1, tall=-1, **kw)
    return Pose(up=A.arc(s, 0.16, 0.84, peak) if s < 0.84 else 0, **kw)


def _blinks(t: float, *at: int) -> str:
    return "blink" if any(a <= t < a + 130 for a in at) else "open"


def pose(mood: str, t: float, size: Size, moving: bool = True) -> Pose:
    """``mood`` after ``t`` ms. Not ``moving``: one still pose per mood, the same information without the motion."""
    if not moving:
        return STILL.get(mood, Pose())
    j = size.jump
    if mood == "arrive":
        if t < 200:
            return Pose(up=round(2 * ROWS * (1 - (t / 200) ** 2)), wide=-1, tall=1)
        if t < 290:
            return Pose(wide=1, tall=-2)
        if t < 560:
            return Pose(up=A.arc(t, 290, 560, j))
        return Pose(wide=1, tall=-1) if t < 620 else Pose()
    if mood == "idle":
        turn, t = divmod(t, 6400)
        if turn % 3 == 2 and t < 700:
            return _bounce(t, 700, j)                       # now and then a proper hop
        if t < 1840:
            return _bounce(t, 920, 1)
        return Pose(eyes=_blinks(t, 2700, 5200, 5450 if turn % 2 else 5200),
                    dx=(-1 if turn % 2 else 1) if 3500 <= t < 4500 else 0)
    if mood == "typing":
        return Pose(dx=-2)                                  # he watches you write
    if mood == "think":
        lean = 1 if int(t // 1600) % 2 == 0 else -1
        p = _bounce(t, 1600, 1)
        return Pose(p.up, p.wide, p.tall, _blinks(t % 4800, 3000), lean, -1, "think", int(t // 400) % 4)
    if mood == "read":
        line, along = divmod(t, 900)
        return Pose(dx=min(2, int(along // 180) - 2), dy=int(line) % 2, tall=-1 if along < 90 else 0,
                    wide=1 if along < 90 else 0)
    if mood == "work":
        p = _bounce(t, 520, j, dx=(0, 1, 0, -1)[int(t // 520) % 4])
        s = (t % 520) / 520
        return p if s >= 0.4 else Pose(p.up, p.wide, p.tall, p.eyes, p.dx, 0, "dust", 0 if s < 0.2 else 1)
    if mood == "write":
        return _bounce(t, 920, 1, dx=(-1, 0, 1)[int(t // 300) % 3])
    if mood == "ask":
        t %= 2200
        p = _bounce(t, 400, j) if t < 800 else Pose()
        return Pose(p.up, p.wide, p.tall, "wide" if t < 1500 or t >= 1630 else "blink", -1, 0, "!")
    if mood == "stop":
        return Pose(wide=1, tall=-1, eyes="blink")
    if mood in {"happy", "proud"}:
        hops = 2 if mood == "proud" else 1
        if t < 620 * hops:
            p = _bounce(t, 620, j, eyes="happy")
        else:
            p = _bounce(t - 620 * hops, 500, 1, eyes="happy") if t < 620 * hops + 500 else Pose(eyes="happy")
        return p if mood == "happy" or t >= 2400 else Pose(p.up, p.wide, p.tall, p.eyes, mark="spark", step=int(t // 200) % 3)
    if mood == "sad":
        if t < 400:
            return Pose(eyes="sad")
        sigh = 1200 <= t % 2600 < 1800
        return Pose(wide=1, tall=-2 if sigh else -1, eyes="sad", dy=0 if sigh else 1)
    if mood == "sleep":
        if t < 900:
            return Pose(eyes="blink")                       # his eyes fall shut first
        if t >= STILL_MS:
            return STILL["sleep"]
        return Pose(wide=1, tall=-1 - int(t // 1600) % 2 * (size.h > 4), eyes="shut", mark="z", step=int(t // 800) % 4)
    if mood == "wait":
        t %= 5200
        return Pose(eyes=_blinks(t, 1150, 3800), dx=-1 if t < 1200 else 1 if 1900 <= t < 3300 else 0)
    return Pose()


STILL = {"think": Pose(dx=1, dy=-1, mark="think", step=3), "read": Pose(dy=1), "work": Pose(wide=1, tall=-1),
         "write": Pose(dx=-1), "ask": Pose(eyes="wide", mark="!"), "stop": Pose(wide=1, tall=-1, eyes="blink"),
         "happy": Pose(eyes="happy"), "proud": Pose(eyes="happy", mark="spark"),
         "sad": Pose(wide=1, tall=-1, eyes="sad", dy=1),
         "sleep": Pose(wide=1, tall=-1, eyes="shut", mark="z", step=3), "wait": Pose(dx=-1), "typing": Pose(dx=-2)}

# What the small one has no room for, said more simply.
SMALL_EYES = {"happy": "smile", "wide": "open", "sad": "blink"}
_ASCII_EYES = {"open": "oo", "blink": "--", "shut": "--", "wide": "OO", "happy": "^^", "sad": ".."}


def _marks(p: Pose, size: Size, caps: Caps) -> list[tuple[int, int, str, str]]:
    """(cell, row, character, style) of what is beside him; ``draw`` leaves out any that would land on him."""
    right = size.w // 2 + 1            # the first free cell at his right
    if p.mark == "!":
        spots = ((0, "!"),) if caps.ascii else ((0, "█"), (1, "▄"))     # a "!" in his own big pixels
        return [(right + 1, y, ch, "class:pet.ask") for y, ch in spots]
    if p.mark == "z":
        spots = ((right, 2, "z"), (right + 1, 1, "z"), (right, 0, "Z"))
        return [(x, y, ch, "class:pet.dim") for x, y, ch in spots[:p.step]]
    if p.mark == "think":
        g = caps.glyphs.ping
        spots = ((right, 2, g[0]), (right + 1, 1, g[1]), (right + 1, 0, g[5]))
        return [(x, y, ch, "class:pet.mark") for x, y, ch in spots[:p.step]]
    if p.mark == "dust":
        puff = (".", ".") if caps.ascii else (("▖", "▗") if p.step else ("▗", "▖"))
        return [(0, ROWS - 1, puff[0], "class:pet.dim"), (right, ROWS - 1, puff[1], "class:pet.dim")]
    if p.mark == "spark":
        # Each on the side of its cell that is away from him, so none of them sticks to him.
        spots = ((right + 1, 1, "▖", 0), (0, 0, "▖", 1), (right + 1, 0, "▘", 2), (0, 2, "▘", 0), (right, 2, "▗", 1))
        return [(x, y, "*" if caps.ascii else ch, "class:pet.mark") for x, y, ch, at in spots if at != p.step]
    return []


def _ascii_body(p: Pose, size: Size) -> list[str]:
    """Three rows of box and eyes, lifted by whole rows."""
    left, right = _ASCII_EYES.get(p.eyes, "oo")
    inner = size.w // 2 - 2
    pad = (inner - 3) // 2
    look = max(-pad, min(pad, p.dx))
    face = " " * (pad + look) + f"{left} {right}"
    box = [f"+{'-' * inner}+", f"|{face.ljust(inner)}|", f"+{'-' * inner}+"]
    canvas = [" " * len(box[0])] * ROWS + box + [" " * len(box[0])] * (p.up // 2)
    return [f" {row} " for row in canvas[-ROWS:]]


def draw(p: Pose, size: Size, caps: Caps) -> list[Fragments]:
    """``ROWS`` rows of exactly ``size.column`` cells, whatever the pose."""
    cells = size.column - 1
    if caps.ascii:
        body = _ascii_body(p, size)
    else:
        w, h = size.w + 2 * p.wide, max(3, size.h + p.tall)
        eyes = SMALL_EYES.get(p.eyes, p.eyes) if size is SMALL else p.eyes
        look = max(-size.apart, min(size.apart, p.dx))
        body = A.cells(A.place(A.sprite(w, h, eyes, look, p.dy, size.apart), size.w + 4, 2 * ROWS, 2 - p.wide, p.up))
    grid = [[("class:pet", ch) for ch in row.ljust(cells)[:cells]] for row in body]
    if p.eyes == "shut":
        grid = [[("class:pet.dim", ch) for _s, ch in row] for row in grid]
    for x, y, ch, style in _marks(p, size, caps):
        if caps.ascii and p.mark != "dust":
            x = cells - 1                      # a letter right against the box would read as part of it
        if 0 <= x < cells and grid[y][x][1] == " ":
            grid[y][x] = (style, ch)
    out: list[Fragments] = []
    for row in grid:
        line: Fragments = [("", " ")]
        for style, ch in row:
            style = style if ch != " " else ""
            if line[-1][0] == style:
                line[-1] = (style, line[-1][1] + ch)
            else:
                line.append((style, ch))
        out.append(line)
    return out


# ── the one with a memory ────────────────────────────────────────────
class Pet:
    """What has to be remembered between two frames: which mood, since when, and when a key was last pressed."""

    ARRIVE_MS = 700
    HOLD_MS = 350            # a step shorter than this doesn't make him twitch

    def __init__(self, now: float) -> None:
        self.mood = "idle"
        self.since = now
        self.arrived: Optional[float] = None    # when he came to the corner
        self.result = ""
        self.ended = 0.0
        self.touched = now
        self.typed = float("-inf")

    def leave(self) -> None:
        """A cleared screen starts with the banner again; the next time he is needed he bounces in once more."""
        self.arrived = None
        self.result = ""

    def run_ended(self, run: Run, journal: str, now: float) -> None:
        self.result, self.ended, self.touched = result_of(run, journal), now, now

    def _wanted(self, run: Optional[Run], now: float, asking: bool) -> str:
        if run is not None:
            self.result = ""
            self.touched = now
            return "ask" if asking and not run.stopping else mood_of(run, now)
        if asking:
            return "ask"
        if self.result and self.typed < self.ended and (now - self.ended) * 1000 < LASTS_MS[self.result]:
            return self.result
        if (now - self.typed) * 1000 < TYPING_MS:
            return "typing"
        return "sleep" if (now - self.touched) * 1000 >= NAP_MS else "idle"

    def look(self, run: Optional[Run], now: float, asking: bool = False, moving: bool = True) -> tuple[str, float]:
        """(mood, for how many ms) at this moment. ``asking``: an approval or a question is open on screen."""
        if self.arrived is None:
            self.arrived = now
        wanted = self._wanted(run, now, asking)
        settled = (now - self.since) * 1000 >= self.HOLD_MS or run is None or wanted in {"ask", "stop"}
        if wanted != self.mood and settled:
            self.mood, self.since = wanted, now
        if moving and (now - self.arrived) * 1000 < self.ARRIVE_MS:
            return "arrive", (now - self.arrived) * 1000
        return self.mood, (now - self.since) * 1000

    def rows(self, run: Optional[Run], now: float, size: Size, caps: Caps, asking: bool = False) -> list[Fragments]:
        moving = not caps.reduced_motion
        mood, t = self.look(run, now, asking, moving)
        return draw(pose(mood, t, size, moving), size, caps)

    def interval(self) -> float:
        """Seconds until it is worth looking whether he moved, while nothing runs (a run redraws at its own pace)."""
        return 0.25 if self.mood == "sleep" else 0.04 if self.mood in {"happy", "proud"} else 0.08
