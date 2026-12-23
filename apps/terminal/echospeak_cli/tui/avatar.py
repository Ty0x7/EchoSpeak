"""Echo as big pixels: the sprite, the face in the start banner and its entrance. Pure functions of elapsed time.

Echo is a square with two tall pill eyes (``apps/web/src/components/EchoFace.tsx``). Here it is a solid
14 × 6 bitmap drawn with quadrant block characters (one terminal cell holds 2 × 2 "pixels"). A cell is
about twice as tall as it is wide, so 14 half-cells by 6 half-rows is about 63 × 60 px at JetBrains Mono
13.5 pt: square, with straight sides and no corner notches (the earlier face's notched top and bottom rows
made its middle row stick out at the sides).

The banner face fills a fixed canvas of 7 cells × 3 rows, so every frame is exactly that size and the text
beside it never moves. The entrance drops Echo in from above the banner: it squashes as it lands, bounces
twice, settles and blinks. ``frame(t)`` after the entrance, and always under reduced motion, is the resting
face. ``alive(t)`` is what the start screen shows after that: a blink now and then, and a glance at the text.

Echo beside the input (tui/pet.py) is drawn with the same ``sprite``.
"""
from __future__ import annotations

# The face in the start banner. False takes it out: the banner is then text only, and Echo bounces straight into
# the corner beside the input (tui/pet.py), where he already lives once a conversation has started.
BANNER_FACE = True

CANVAS_W = 14          # half-cells (7 cells)
CANVAS_H = 6           # half-rows (3 rows)
FALL_MS = 240          # in from above, faster and faster
LANDINGS = ((240, 330, 4), (600, 660, 5), (820, 870, 5))   # (from, to, height): squashed, a little less each time
BOUNCES = ((330, 600, 3), (660, 820, 1))                   # (from, to, half-rows up)
BLINK_AT, BLINK_MS = 1000, 110   # one blink once Echo has settled
ENTRANCE_MS = 1200               # nothing waits for it: the banner is printed as soon as output needs it
LIFE_MS = 7400                   # what alive() repeats
LIFE_BLINKS = ((2300, 2430), (2560, 2690), (6100, 6230))
LIFE_GLANCE = (3700, 4900)       # toward the text beside it

# Quadrant characters by (top-left, top-right, bottom-left, bottom-right).
_QUAD = {
    (0, 0, 0, 0): " ", (1, 1, 1, 1): "█", (1, 1, 0, 0): "▀", (0, 0, 1, 1): "▄", (1, 0, 1, 0): "▌", (0, 1, 0, 1): "▐",
    (0, 0, 1, 0): "▖", (0, 0, 0, 1): "▗", (1, 0, 0, 0): "▘", (0, 1, 0, 0): "▝", (1, 0, 1, 1): "▙", (1, 1, 1, 0): "▛",
    (1, 1, 0, 1): "▜", (0, 1, 1, 1): "▟", (1, 0, 0, 1): "▚", (0, 1, 1, 0): "▞",
}

# The left eye's pixels in a 2 × 2 box, (column, row); the right eye is its mirror image.
EYES = {
    "open": ((0, 0), (1, 0), (0, 1), (1, 1)),
    "blink": ((0, 1), (1, 1)),                                     # a lid closing: the lower half stays
    "shut": ((-1, 1), (0, 1), (1, 1)),                             # asleep: a flat line
    "wide": ((0, -1), (1, -1), (0, 0), (1, 0), (0, 1), (1, 1)),    # it wants your attention
    "happy": ((0, 0), (1, 0), (-1, 1), (2, 1)),                    # ^ ^
    "smile": ((0, 0), (1, 0)),                                     # the same where there is no room for ^
    "sad": ((1, 0), (-1, 1), (0, 1), (1, 1)),                      # the outer corners hang down
}


def sprite(w: int, h: int, eyes: str = "open", dx: int = 0, dy: int = 0, apart: int = 2) -> list[str]:
    """Echo as ``h`` rows of ``w`` half-cells, '#' and '.'; the eyes sit ``apart`` half-cells from the middle and look
    ``dx`` half-cells and ``dy`` half-rows away from straight ahead, and never touch his top or bottom edge."""
    rows = [["#"] * w for _ in range(h)]
    room = h - 2 - max(y for _x, y in EYES[eyes])      # pressed flat, the upper half of the eyes goes first
    top = max(min(1, room), min((h - 1) // 2 + dy, room))
    for x, y in EYES[eyes]:
        for col in (w // 2 - apart - 2 + x, w // 2 + apart + 1 - x):
            if 0 < col + dx < w - 1 and 0 < top + y < h - 1:
                rows[top + y][col + dx] = "."
    return ["".join(r) for r in rows]


def place(rows: list[str], width: int, height: int, x: int, up: int) -> list[str]:
    """The sprite on a ``width`` × ``height`` canvas, ``up`` half-rows off its floor. What sticks out is cut off."""
    out = [["."] * width for _ in range(height)]
    for i, row in enumerate(rows):
        y = height - len(rows) - up + i
        if 0 <= y < height:
            for j, ch in enumerate(row):
                if ch == "#" and 0 <= x + j < width:
                    out[y][x + j] = "#"
    return ["".join(r) for r in out]


def arc(t: float, start: float, end: float, peak: int) -> int:
    """How many half-rows up a jump from ``start`` to ``end`` is at ``t``: whole ones, so every frame is a real position."""
    s = (t - start) / (end - start)
    return max(0, round(4 * peak * s * (1 - s)))


REST = sprite(CANVAS_W, CANVAS_H)


def bitmap(t_ms: float, reduced_motion: bool = False) -> list[str]:
    if reduced_motion or t_ms >= ENTRANCE_MS or t_ms < 0:
        return REST
    if t_ms < FALL_MS:
        # Longer and narrower while it falls, as in the website's pixel Echo.
        up = round(CANVAS_H * (1 - (t_ms / FALL_MS) ** 2))
        return place(sprite(CANVAS_W - 2, CANVAS_H + 1), CANVAS_W, CANVAS_H, 1, up)
    for start, end, height in LANDINGS:
        if start <= t_ms < end:
            return place(sprite(CANVAS_W, height), CANVAS_W, CANVAS_H, 0, 0)
    for start, end, peak in BOUNCES:
        if start <= t_ms < end:
            return place(REST, CANVAS_W, CANVAS_H, 0, arc(t_ms, start, end, peak))
    if BLINK_AT <= t_ms < BLINK_AT + BLINK_MS:
        return sprite(CANVAS_W, CANVAS_H, "blink")
    return REST


def alive(t_ms: float, reduced_motion: bool = False) -> list[str]:
    """The entrance, and after it the signs of life on the start screen."""
    if reduced_motion or t_ms < ENTRANCE_MS:
        return bitmap(t_ms, reduced_motion)
    t = (t_ms - ENTRANCE_MS) % LIFE_MS
    if any(a <= t < b for a, b in LIFE_BLINKS):
        return sprite(CANVAS_W, CANVAS_H, "blink")
    if LIFE_GLANCE[0] <= t < LIFE_GLANCE[1]:
        return sprite(CANVAS_W, CANVAS_H, dx=1)
    return REST


def cells(bm: list[str]) -> list[str]:
    """A bitmap (rows of '#'/'.', even width and height) as rows of quadrant characters."""
    out = []
    for y in range(0, len(bm), 2):
        top, bottom = bm[y], bm[y + 1] if y + 1 < len(bm) else "." * len(bm[y])
        row = []
        for x in range(0, len(top), 2):
            key = tuple(int(s[i] == "#") for s, i in ((top, x), (top, x + 1), (bottom, x), (bottom, x + 1)))
            row.append(_QUAD[key])   # type: ignore[index]
        out.append("".join(row))
    return out


def _three(bm: list[str]) -> tuple[str, str, str]:
    rows = cells(bm)
    return rows[0], rows[1], rows[2]


def frame(t_ms: float, reduced_motion: bool = False) -> tuple[str, str, str]:
    """The three rows of the face at ``t_ms`` into the entrance (7 cells each)."""
    return _three(bitmap(t_ms, reduced_motion))


def done(t_ms: float, reduced_motion: bool = False) -> bool:
    return reduced_motion or t_ms >= ENTRANCE_MS


FACE_REST = frame(ENTRANCE_MS)


def ascii_frame(face: tuple[str, str, str], t_ms: float) -> tuple[str, str, str]:
    """The same drop in whole rows, for terminals without block characters."""
    up = 0
    if t_ms < FALL_MS:
        up = round(3 * (1 - (t_ms / FALL_MS) ** 2))
    elif BOUNCES[0][0] <= t_ms < BOUNCES[0][1]:
        up = arc(t_ms, *BOUNCES[0][:2], 1)
    rows = (*face, *([" " * len(face[0])] * up))[up:]
    return rows[0], rows[1], rows[2]


def terminal_face(caps, elapsed: float = ENTRANCE_MS, *, live: bool = False) -> tuple[str, str, str]:
    """The banner's face. ``live`` (the start screen) also blinks and looks around after the entrance."""
    if caps.ascii:
        return caps.glyphs.face if done(elapsed, caps.reduced_motion) else ascii_frame(caps.glyphs.face, elapsed)
    return _three(alive(elapsed, caps.reduced_motion)) if live else frame(elapsed, caps.reduced_motion)
