"""Echo's full-screen interactive terminal. The transcript belongs to the application viewport."""
from __future__ import annotations

import asyncio
import base64
import copy
import io
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from prompt_toolkit.application import Application
from prompt_toolkit.application.run_in_terminal import in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.history import FileHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
from prompt_toolkit.key_binding.defaults import load_key_bindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.layout import (ConditionalContainer, D, FormattedTextControl, HSplit, Layout, VSplit, Window)
from prompt_toolkit.layout.controls import BufferControl
from prompt_toolkit.layout.processors import Processor, Transformation, TransformationInput
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import SearchToolbar

from .. import control, discovery
from ..client import ApiError, Client, ConnectError, follow, new_request_id, submit
from ..render import Renderer, one_line, sanitize
from ..repl import App as Core, Out
from . import avatar as A
from . import blocks as B
from . import diffview as DV
from . import layout as L
from . import motion as M
from . import pet as PET
from . import sessionpage
from . import tasks as TK
from .commands import COMMANDS, KEYS_HELP, SHORTCUTS, filter_commands, lookup, visible
from .dialog import CARD_GUARD_S, GUARD_S, Action, Dialog, Option, approval_options, question_options
from .sessions import SessionBrowser, from_thread, plain_recap  # noqa: F401 (plain_recap: re-exported)
from .state import Run
from .theme import Caps

VERSION_FALLBACK = ""
PASTE_CHARS = 1000
PROMPT_W = 3            # "›  ": the composer's prompt column (the transcript user line uses the same)
PASTE_LINES = 12
CHIP_RE = re.compile(r"\[Pasted [\d,]+ chars · \d+ lines #(\d+)\]")
# Approval with a diff (edit-preview.md §3.3): two columns from this width (and height), else stacked.
TWO_COL_MIN_W = 120
TWO_COL_MIN_H = 20
TWO_COL_LEFT = 44
STACKED_DIFF_ROWS = 10
DIFF_MARK = "__diff__"
# Messages shown when a conversation is resumed: the last exchanges, so you see where it stood.



class _Abandon(Exception):
    pass


@dataclass
class PendingInput:
    kind: str          # steer | queue
    text: str
    ref: str = ""      # client_request_id for queued items


@dataclass(eq=False)
class Outgoing:
    """A message on its way: until it has left, /stop can take it back."""
    text: str
    display: str
    chat: Any = None        # the chat on screen when it was sent (EchoTUI._chat)
    leaving: bool = False
    stopped: bool = False


class Placeholder(Processor):
    """Dim placeholder text while the buffer is empty."""

    def __init__(self, text: Callable[[], str]) -> None:
        self.text = text

    def apply_transformation(self, ti: TransformationInput) -> Transformation:
        if ti.document.text == "" and ti.lineno == 0:
            return Transformation(list(ti.fragments) + [("class:placeholder", self.text())])
        return Transformation(ti.fragments)


class ChipHighlighter(Processor):
    """Paste chips read as one token."""

    def apply_transformation(self, ti: TransformationInput) -> Transformation:
        text = "".join(t for _s, t, *_ in ti.fragments)
        if "[Pasted " not in text:
            return Transformation(ti.fragments)
        out: StyleAndTextTuples = []
        pos = 0
        for m in CHIP_RE.finditer(text):
            if m.start() > pos:
                out.append(("", text[pos:m.start()]))
            out.append(("class:chip", m.group(0)))
            pos = m.end()
        if pos < len(text):
            out.append(("", text[pos:]))
        return Transformation(out)


def _home(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def _more_lines(n: int) -> str:
    return f"… {n} more line{'s' * (n != 1)} · ctrl+g"


_MOUSE = {Keys.Vt100MouseEvent, Keys.WindowsMouseEvent, Keys.ScrollUp, Keys.ScrollDown}
_WORDS = re.compile(r"(\s+)")


def _wrap(text: str, width: int) -> list[str]:
    """Word-wrap plain text by display width; words longer than a line are broken."""
    width = max(1, width)
    out: list[str] = []
    for raw in text.split("\n"):
        line, used = "", 0
        for word in _WORDS.split(raw):
            if not word:
                continue
            ww = M.width_of(word)
            if used + ww <= width:
                line, used = line + word, used + ww
                continue
            if word.isspace():
                out.append(line.rstrip())
                line, used = "", 0
                continue
            if ww <= width:
                out.append(line.rstrip())
                line, used = word, ww
                continue
            for ch in word:
                cw = max(0, M.width_of(ch))
                if used + cw > width and line:
                    out.append(line.rstrip())
                    line, used = "", 0
                line, used = line + ch, used + cw
        out.append(line.rstrip())
    return out


_INLINE = re.compile(r"(\*\*[^*\n]+\*\*|`[^`\n]+`|(?<![\w*])\*[^*\s][^*\n]*\*(?![\w*]))")
_HEADING = re.compile(r"^(#{1,6})\s+")


def _inline_md(line: str, base: str = "class:tail") -> StyleAndTextTuples:
    """Light inline markdown for the streaming tail: **bold**, `code`, *italic*, # headings.

    Only closed pairs are styled; a half-streamed `**bo` stays literal until its closing marker arrives.
    """
    m = _HEADING.match(line)
    if m:
        return [(base + " bold", line[m.end():])]
    out: StyleAndTextTuples = []
    pos = 0
    for hit in _INLINE.finditer(line):
        if hit.start() > pos:
            out.append((base, line[pos:hit.start()]))
        tok = hit.group(0)
        if tok.startswith("**"):
            out.append((base + " bold", tok[2:-2]))
        elif tok.startswith("`"):
            out.append((base + " class:tail.code", tok[1:-1]))
        else:
            out.append((base + " italic", tok[1:-1]))
        pos = hit.end()
    if pos < len(line):
        out.append((base, line[pos:]))
    return out


def _wrap_frags(frags: StyleAndTextTuples, width: int) -> list[StyleAndTextTuples]:
    """Word-wrap one line of styled fragments by display width (as _wrap, keeping styles)."""
    width = max(1, width)
    lines: list[StyleAndTextTuples] = []
    cur: StyleAndTextTuples = []
    used = 0

    def push() -> None:
        nonlocal cur, used
        while cur and cur[-1][1].isspace():
            cur.pop()
        if cur:
            st, text = cur[-1][0], cur[-1][1].rstrip()
            cur[-1] = (st, text)
        lines.append(cur)
        cur, used = [], 0

    for st, text, *_ in frags:
        for word in _WORDS.split(text):
            if not word:
                continue
            ww = M.width_of(word)
            if used + ww <= width:
                cur.append((st, word))
                used += ww
            elif word.isspace():
                push()
            elif ww <= width:
                push()
                cur.append((st, word))
                used = ww
            else:
                for ch in word:
                    cw = max(0, M.width_of(ch))
                    if used + cw > width and cur:
                        push()
                    cur.append((st, ch))
                    used += cw
    push()
    return lines


def _crop(frags: StyleAndTextTuples, width: int) -> StyleAndTextTuples:
    """Cut a row of fragments to ``width`` display cells (diff rows at very small widths)."""
    out: StyleAndTextTuples = []
    used = 0
    for st, text, *rest in frags:
        room = width - used
        if room <= 0:
            break
        w = M.width_of(text)
        if w <= room:
            out.append((st, text, *rest))
            used += w
            continue
        cut, cw = "", 0
        for ch in text:
            chw = max(0, M.width_of(ch))
            if cw + chw > room:
                break
            cut += ch
            cw += chw
        out.append((st, cut, *rest))
        break
    return out


class EchoTUI:
    def __init__(self, client: Client, endpoint: discovery.Endpoint, caps: Caps, *, env=os.environ,
                 verbose: bool = False, agent: str = "", resume: str = "", new: bool = False, project: str = "",
                 continue_last: bool = False) -> None:
        self.client = client
        self.endpoint = endpoint
        self.caps = caps
        self.env = env
        self.core = Core(client, Renderer(color=False), Out(io.StringIO()), interactive=False,
                         source_hint=endpoint.source)
        self.verbose = verbose
        self.start_agent = agent
        self.start_resume = resume
        self.start_new = new
        self.start_project = project
        # A plain start is a clean one (like `claude`): no conversation is reopened or replayed until you
        # choose one. --continue (or `echospeak resume`) picks up where you left off.
        self.start_continue = continue_last
        self.last_here: Optional[dict] = None   # the latest conversation in this folder's project, offered on ←
        self.welcome: Optional[B.Banner] = None
        self.welcome_t0: Optional[float] = None
        self._welcome_cache: Optional[tuple] = None
        self._screen_blocks: list[tuple[B.Block, bool]] = []
        self._screen_rows: list[StyleAndTextTuples] = []
        self._screen_width = 0
        self._screen_rendered = 0
        self._history_top = None
        self._resetting = False
        self._sessions_refreshed_at = 0.0
        self.version = endpoint.version or VERSION_FALLBACK
        self.data_dir = ""
        # backend-derived state
        self.settings: dict = {}
        self.model = ""
        self.provider = ""
        self.approval_mode = "smart"
        self._schema_fetched = False
        self._settings_notice = ""
        self._settings_revision = 0
        self._settings_polled_at = 0.0
        self.agents: list[dict] = []
        self.agent_name = "Echo"
        self.agent_title = "Personal agent"
        self.project_name = ""
        self.features: set[str] = set()
        self.commands = COMMANDS
        self.last_tasks: Optional[dict] = None   # the newest checklist this app saw (for /tasks after the run)
        self.tasks_collapsed = False     # ctrl+t: the Tasks section as one row
        # live state
        self.run: Optional[Run] = None
        self.run_gen = 0
        self._sending = asyncio.Lock()          # held while a message starts a run (send)
        self._unsent: list[Outgoing] = []       # typed and not sent yet, in order
        self._chat = copy.copy(self.core)       # the chat on screen; another object once another chat is opened
        self.follow_abandon: Optional[threading.Event] = None
        self.pending: list[PendingInput] = []
        self.dialogs: list[Dialog] = []
        self.dialog: Optional[Dialog] = None
        # The session manager (tui/sessions.py): open in the composer's place, or None.
        self.browser: Optional[SessionBrowser] = None
        self.deferred: list[str] = []
        self.last_answer = ""
        self.session_tokens = {"prompt": 0, "completion": 0, "runs": 0}
        self.context: Optional[tuple[int, int]] = None
        self.held = 0
        self.transcript: list[B.Block] = []
        self.changes: list[DV.Change] = []     # file changes seen in this terminal (fallback for /diff)
        self.preview_pane = ""                  # tmux pane id of the /preview companion
        self.project_root = ""
        # The project this terminal works in (its start folder, /project, or the folder question): a new
        # conversation (/new, /clear) belongs to it even after switching to a session that has none, so it
        # keeps file and terminal tools (unified mode gives a conversation without a project only Chat).
        # None: not worked out yet; "": none (the folder isn't a trusted project, or /project - detached it).
        self.home_project_id: Optional[str] = None
        self._diff_cache: dict = {}
        self.notice = ("", 0.0)
        self.ctrl_c_at = 0.0
        self._ctrl_c_mode = ""
        self.esc_at = 0.0
        self.menu_index = 0
        self.menu_dismissed = None
        self.show_shortcuts = False
        self.typed = False
        self.chips: dict[str, str] = {}
        self.start_ms = time.monotonic() * 1000
        self.prompted: set[str] = set()
        self.exit_note = ""
        self._held_base = 0
        self._events: Optional[asyncio.Queue] = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._plan_cache: Optional[tuple[tuple[int, int], dict[str, int]]] = None
        self._tail_cache: Optional[tuple[tuple[str, int], list]] = None   # the tail redraws ~20×/s
        self.pet = PET.Pet(self.now())   # pixel Echo beside the input (tui/pet.py)
        self._started = False            # a conversation has begun in this terminal
        self._moving_shown: Any = None   # what _moving() returned at the last redraw it asked for
        self.app = self._build_app()

    # ── small helpers ────────────────────────────────────────────────
    @property
    def sid(self) -> str:
        return self.core.sid

    @property
    def running(self) -> bool:
        return self.run is not None

    def width(self) -> int:
        """The terminal's real width. Every renderer copes with any width; nothing assumes a minimum."""
        try:
            return max(1, self.app.output.get_size().columns)
        except Exception:  # noqa: BLE001
            return max(1, shutil.get_terminal_size((100, 30)).columns)

    def height(self) -> int:
        try:
            return max(1, self.app.output.get_size().rows)
        except Exception:  # noqa: BLE001
            return 30

    def now(self) -> float:
        return time.monotonic()

    def say_notice(self, text: str, seconds: float = 2.5) -> None:
        self.notice = (text, self.now() + seconds)
        self.app.invalidate()

    # Prose wraps at a readable measure on very wide terminals; code, diffs, tables and tool lines
    # use the full width (layout.measure, ECHO_TUI_MEASURE).
    _PROSE = (B.MarkdownBlock, B.Note, B.ThinkingLine, B.UserLine, B.Outcome, B.AgentHeader, B.TaskBoard)

    def emit(self, *blocks: B.Block, transcript: bool = True) -> None:
        self._commit_welcome()
        for block in blocks:
            if block is None:
                continue
            self._screen_blocks.append((block, self.verbose))
            if transcript and not isinstance(block, B.ToolLine):
                self.transcript.append(block)
        self.app.invalidate()

    def rerender(self) -> None:
        """Render the screen's blocks again: one of them changed in place."""
        self._screen_rendered = 0
        self._screen_rows = []
        self.app.invalidate()

    @staticmethod
    def _ansi_lines(text: str) -> list[StyleAndTextTuples]:
        lines: list[StyleAndTextTuples] = [[]]
        for style, chunk, *_ in to_formatted_text(ANSI(text)):
            for i, part in enumerate(chunk.split("\n")):
                if i:
                    lines.append([])
                if part:
                    lines[-1].append((style, part))
        return lines

    def _transcript_rows(self) -> list[StyleAndTextTuples]:
        width = self.width()
        if width != self._screen_width:
            self._screen_width = width
            self._screen_rendered = 0
            self._screen_rows = []
        prose = L.measure(width, self.env)
        for index in range(self._screen_rendered, len(self._screen_blocks)):
            block, verbose = self._screen_blocks[index]
            previous = self._screen_blocks[index - 1][0] if index else None
            text = B.render(block, prose if isinstance(block, self._PROSE) else width, self.caps, verbose=verbose)
            if not text:
                continue
            separate = isinstance(block, (B.UserLine, B.Outcome, B.AgentHeader)) or (
                isinstance(block, B.MarkdownBlock) and isinstance(previous, (B.ToolLine, B.FileDiff, B.Note, B.ThinkingLine))
            )
            if separate:
                text = text.lstrip("\n")
                if self._screen_rows and self._screen_rows[-1]:
                    self._screen_rows.append([])
            self._screen_rows.extend(self._ansi_lines(text.removesuffix("\n")))
        self._screen_rendered = len(self._screen_blocks)
        return self._screen_rows

    def _conversation_height(self) -> int:
        return max(0, self.height() - sum(self._plan().values()))

    def _conversation_text(self) -> StyleAndTextTuples:
        room = self._conversation_height()
        if self.welcome is not None:
            if self.welcome_t0 is None:
                self.welcome_t0 = self.now()
            return self._join(self._welcome_lines()[:room])
        rows = self._transcript_rows()
        latest = max(0, len(rows) - room)
        top = latest if self._history_top is None else min(self._history_top, latest)
        return self._join(rows[top:top + room])

    def _scroll_history(self, lines: int) -> None:
        latest = max(0, len(self._transcript_rows()) - self._conversation_height())
        top = latest if self._history_top is None else min(self._history_top, latest)
        next_top = max(0, min(latest, top + lines))
        self._history_top = next_top if next_top < latest else None
        self.app.invalidate()

    def _history_mouse(self, event: MouseEvent):
        if event.event_type == MouseEventType.SCROLL_UP:
            self._scroll_history(-3)
        elif event.event_type == MouseEventType.SCROLL_DOWN:
            self._scroll_history(3)
        else:
            return NotImplemented

    def note(self, text: str, style: str = "dim", glyph: str = "") -> None:
        self.emit(B.Note(glyph, text, style, 2))

    async def call(self, fn: Callable, *args, **kwargs) -> Any:
        return await asyncio.to_thread(fn, *args, **kwargs)

    # ── layout ───────────────────────────────────────────────────────
    def _build_app(self) -> Application:
        state_dir = control.state_dir(self.env)
        try:
            state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            history = FileHistory(str(state_dir / "history"))
        except OSError:
            history = InMemoryHistory()
        self.search = SearchToolbar(text_if_not_searching="", ignore_case=True)
        self.buffer = Buffer(multiline=True, history=history, tempfile_suffix=".md",
                             on_text_changed=lambda _b: self._on_text_changed(), name="composer")
        self.dialog_buffer = Buffer(multiline=False, name="dialog-text")
        composer_control = BufferControl(self.buffer, input_processors=[Placeholder(self._placeholder), ChipHighlighter()],
                                         search_buffer_control=self.search.control, focus_on_click=True,
                                         preview_search=True)
        # Every live-region section takes exactly the rows the plan gives it (layout.allocate), so the
        # region always fits the terminal. Text is cut or wrapped by us, never by prompt_toolkit.
        self.composer_window = Window(composer_control, height=lambda: D(min=1, max=max(1, self._rows("input"))),
                                      wrap_lines=True, get_line_prefix=self._line_prefix, dont_extend_height=True)
        self.dialog_window = Window(FormattedTextControl(self._dialog_text, focusable=True, show_cursor=False),
                                    dont_extend_height=True, wrap_lines=False,
                                    width=lambda: D.exact(self._left_w()) if self._two_col() else D())
        self.diff_window = Window(FormattedTextControl(self._diff_pane_text), dont_extend_height=True, wrap_lines=False)
        self.session_page_window = Window(FormattedTextControl(self._session_page_text, focusable=True, show_cursor=False),
                                          wrap_lines=False)
        self.dialog_text_window = Window(BufferControl(self.dialog_buffer), height=1,
                                         get_line_prefix=lambda _l, _w: [("class:attention", f" {self._dialog_prompt()} ")])

        def shown(name: str) -> Condition:
            return Condition(lambda: self._rows(name) > 0)

        is_running = Condition(lambda: self.running)
        dialog_open = Condition(lambda: self.dialog is not None)
        text_mode = Condition(lambda: self.dialog is not None and self.dialog.text_mode)
        # A dialog (an approval, a question) always wins: it takes the place the manager had.
        browser_open = Condition(lambda: self.browser is not None and self.dialog is None)

        composer = HSplit([
            ConditionalContainer(Window(FormattedTextControl(self._top_rule), height=1), filter=shown("top_rule")),
            self.composer_window,
            ConditionalContainer(self.search, filter=Condition(self._searching)),
            ConditionalContainer(Window(FormattedTextControl(self._bottom_rule), height=1), filter=shown("bottom_rule")),
        ])
        dialog = HSplit([
            VSplit([self.dialog_window,
                    ConditionalContainer(self.diff_window, filter=Condition(self._two_col))]),
            ConditionalContainer(self.dialog_text_window, filter=text_mode),
            Window(FormattedTextControl(self._dialog_footer), dont_extend_height=True),
        ])
        class ConversationControl(FormattedTextControl):
            def mouse_handler(control, mouse_event: MouseEvent):
                return self._history_mouse(mouse_event)

        root = HSplit([
            ConditionalContainer(Window(ConversationControl(self._conversation_text), wrap_lines=False,
                                        height=lambda: D.exact(self._conversation_height())),
                                 Condition(lambda: self._conversation_height() > 0)),
            ConditionalContainer(Window(FormattedTextControl(self._tail_text), dont_extend_height=True),
                                 filter=shown("tail")),
            ConditionalContainer(Window(FormattedTextControl(self._steps_text), dont_extend_height=True),
                                 filter=shown("steps")),
            ConditionalContainer(Window(FormattedTextControl(self._tasks_text), dont_extend_height=True),
                                 filter=shown("tasks")),
            ConditionalContainer(Window(FormattedTextControl(self._status_text), height=1), filter=shown("status")),
            ConditionalContainer(Window(FormattedTextControl(self._pending_text), dont_extend_height=True),
                                 filter=shown("pending")),
            ConditionalContainer(Window(height=1), filter=shown("spacer")),
            ConditionalContainer(Window(FormattedTextControl(self._menu_text), dont_extend_height=True),
                                 filter=shown("menu")),
            ConditionalContainer(Window(FormattedTextControl(self._shortcuts_text), dont_extend_height=True),
                                 filter=shown("shortcuts")),
            # Echo has a column of his own beside the input and the footer: he can't cover anything, and the block is
            # exactly as high as its text, whatever he is doing (tui/pet.py).
            VSplit([
                HSplit([
                    ConditionalContainer(dialog, filter=dialog_open),
                    ConditionalContainer(composer, filter=~dialog_open & ~browser_open),
                    ConditionalContainer(Window(FormattedTextControl(self._ctxbar_text), height=1), filter=shown("ctxbar")),
                    ConditionalContainer(Window(FormattedTextControl(self._footer_text), dont_extend_height=True),
                                         filter=shown("footer")),
                ]),
                ConditionalContainer(HSplit([Window(), Window(FormattedTextControl(self._pet_text), height=PET.ROWS)],
                                            width=lambda: D.exact(self.width() - self._live_w())),
                                     filter=Condition(lambda: self._pet_size() is not None)),
            ], height=lambda: D.exact(self._block_rows())),
        ])
        root = HSplit([ConditionalContainer(root, ~browser_open),
                       ConditionalContainer(self.session_page_window, browser_open)])
        kb = self._key_bindings(dialog_open, text_mode, is_running, browser_open)
        color_depth = None if self.caps.color else ColorDepth.DEPTH_1_BIT
        app = Application(layout=Layout(root, focused_element=self.composer_window),
                          key_bindings=merge_key_bindings([load_key_bindings(), kb]),
                          style=Style.from_dict(self._style()), full_screen=True, mouse_support=True,
                          erase_when_done=True, color_depth=color_depth, include_default_pygments_style=False)
        app.ttimeoutlen = 0.05
        app.timeoutlen = 0.08
        app.key_processor.before_key_press += self._before_key
        app.key_processor.after_key_press += self._after_key
        app.before_render += lambda _a: self._forget_plan()
        app.after_render += lambda _a: self._forget_plan()
        app.key_processor.before_key_press += lambda _k: self._on_key()
        return app

    def _style(self) -> dict:
        from .theme import pt_style_dict

        return pt_style_dict(self.caps)

    # ── the height plan ──────────────────────────────────────────────
    def _forget_plan(self) -> None:
        self._plan_cache = None

    def _rows(self, name: str) -> int:
        return self._plan().get(name, 0)

    # ── pixel Echo beside the input (tui/pet.py) ─────────────────────
    def _pet_size(self) -> Optional[PET.Size]:
        """The size that fits here, or None: no conversation yet, no room, or ECHO_TUI_PET=0. Never depends on his
        mood, so nothing beside him moves when that changes."""
        started = self.welcome is None and (self._started or bool(self.sid))
        if not self.caps.pet or not (started or not A.BANNER_FACE) or self.browser is not None:
            return None
        return PET.size_for(self.width(), self.height())

    def _live_w(self) -> int:
        """The width of the input, a dialog and the footer: all of it, less Echo's column when he is there."""
        size = self._pet_size()
        return self.width() - (size.column if size is not None else 0)

    def _block_rows(self) -> int:
        plan = self._plan()
        return sum(plan.get(name, 0) for name in ("dialog", "top_rule", "input", "search", "bottom_rule", "ctxbar",
                                                  "footer", "mode_line"))

    def _asking(self) -> bool:
        return self.dialog is not None and self.dialog.kind in {"approval", "question"}

    def _pet_rows(self) -> list[StyleAndTextTuples]:
        size = self._pet_size()
        return [] if size is None else self.pet.rows(self.run, self.now(), size, self.caps, self._asking())

    def _pet_text(self) -> StyleAndTextTuples:
        return self._join(self._pet_rows())

    def _on_key(self) -> None:
        """Any key: Echo wakes up, and an entrance still going is finished at once."""
        now = self.now()
        self.pet.touched = now
        if self.welcome is not None and self.welcome_t0 is not None:
            self.welcome_t0 = min(self.welcome_t0, now - A.ENTRANCE_MS / 1000)

    def _searching(self) -> bool:
        try:
            return self.search.control.buffer.text != "" or self.app.layout.has_focus(self.search.control)
        except Exception:  # noqa: BLE001
            return False

    def _plan(self) -> dict[str, int]:
        """Rows for each live-region section at this size (layout.allocate), computed once per frame.

        Priorities: the input (or a dialog) first, then the status and footer, the menu, what you
        sent while it runs, running steps, the rules, the stream tail, then the decorations.
        """
        w, h = self.width(), self.height()
        if self._plan_cache is not None and self._plan_cache[0] == (w, h):
            return self._plan_cache[1]
        wants: list[L.Want] = []
        run = self.run
        if run is not None:
            tail = len(self._tail_all())
            wants.append(L.Want("tail", min(8, tail), 1, 6))
            running = self._running_tools()
            tools = len(running)
            if tools:
                # One line per running step, plus a running command's newest output lines under it.
                tail = sum(min(self._tail_cap(), len(t.tail)) for t in running[:3])
                wants.append(L.Want("steps", min(3, tools) + (1 if tools > 3 else 0) + tail, 1, 4))
            if self._tasks_live():
                wants.append(L.Want("tasks", self._tasks_natural(), 1, 4))
            # A single running step already names the activity and shows its elapsed time. An open approval
            # or question says what it waits for in its own title, so the status line doesn't repeat it.
            if run.stopping or (not self._asking() and (not tools or run.needs_ok() or len(run.working()) > 1)):
                wants.append(L.Want("status", 1, 1, 1))
        if self.pending:
            wants.append(L.Want("pending", len(self._pending_lines()), 1, 3))
        if run is not None or self.pending:
            wants.append(L.Want("spacer", 1, 0, 9))     # only from leftover rows
        if self.dialog is None and self.browser is not None:
            wants.append(L.Want("sessions", self.browser.natural_rows(h), self.browser.minimum_rows(), 0))
        elif self.dialog is None:
            items = self._menu_items()
            if items:
                wants.append(L.Want("menu", len(items), min(3, len(items)), 2))
            if self.show_shortcuts:
                wants.append(L.Want("shortcuts", len(self._shortcut_rows()), 1, 2))
            wants.append(L.Want("top_rule", 1, 1, 5))
            wants.append(L.Want("input", self._input_rows(), 1, 0))
            if self._searching():
                wants.append(L.Want("search", 1, 1, 1))
            wants.append(L.Want("bottom_rule", 1, 1, 5))
            if self._ctxbar_wanted():
                # Under the input, live during a run. On a short terminal it goes before the rules do (the footer
                # then shows "context N%" again), so small sizes keep main's layout.
                wants.append(L.Want("ctxbar", 1, 1, 6))
        else:
            natural = self._dialog_natural()
            wants.append(L.Want("dialog", natural, min(natural, self._dialog_minimum()), 0))
        lines = M.footer_lines(self._footer_input(bar=self._ctxbar_wanted()), self._live_w(), self.caps)
        wants.append(L.Want("footer", 1, 1, 1))
        if len(lines) > 1:
            wants.append(L.Want("mode_line", 1, 0, 7))  # the footer already says the mode
        plan = L.allocate(wants, L.budget(h))
        self._plan_cache = ((w, h), plan)
        return plan

    def _input_rows(self) -> int:
        """Rows the draft needs at this width (the prompt takes PROMPT_W cells), at most 8."""
        w = max(1, self._live_w() - PROMPT_W)
        text = self.buffer.text
        if not text:
            return 1
        rows = sum(max(1, -(-M.width_of(line) // w)) for line in text.split("\n"))
        return max(1, min(8, rows))

    # ── live region renderers ───────────────────────────────────────
    @staticmethod
    def _join(lines: list[StyleAndTextTuples]) -> StyleAndTextTuples:
        out: StyleAndTextTuples = []
        for i, line in enumerate(lines):
            if i:
                out.append(("", "\n"))
            out += line
        return out

    def _line_prefix(self, lineno: int, wrap_count: int) -> StyleAndTextTuples:
        # `›` and two spaces: the text (and the block cursor on it) sits clear of the prompt glyph.
        # Wrapped and continuation lines hang at the same column.
        if lineno == 0 and wrap_count == 0:
            return [("class:prompt", self.caps.glyphs.prompt), ("", " " * (PROMPT_W - 1))]
        return [("", " " * PROMPT_W)]

    def _placeholder(self) -> str:
        room = max(0, self._live_w() - PROMPT_W - 1)   # never wraps: a wrapped placeholder would grow the composer
        if self.running:
            text = "Steer Echo, or tab to queue a follow-up" if self.agent_name == "Echo" else \
                f"Steer {self.agent_name}, or tab to queue a follow-up"
            return M.truncate(text, room) or " "
        phrases = self._phrases()
        if self.typed or self.caps.reduced_motion:
            return M.truncate(phrases[0], room) or " "
        return M.truncate(M.typewriter(time.monotonic() * 1000 - self.start_ms, phrases), room) or " "

    def _phrases(self) -> tuple[str, ...]:
        if self.core.agent_id or ((self.core.session or {}).get("environment") == "agents"):
            return M.AGENT_PHRASES
        if self.core.project_id:
            return M.CODE_PHRASES
        return M.PHRASES

    def _title(self) -> str:
        title = one_line((self.core.session or {}).get("title") or "", 60)
        if self.core.agent_id and not title:
            return f"new session with {self.agent_name}"
        return title or ("new session" if not self.sid else "untitled")

    def _top_rule(self) -> StyleAndTextTuples:
        return M.rule(self._live_w(), self._title(), self.caps)

    def _bottom_rule(self) -> StyleAndTextTuples:
        return M.rule(self._live_w(), "", self.caps)

    def _tail_indent(self) -> int:
        return 2 if self.width() >= L.MICRO else 0

    def _tail_all(self) -> list[StyleAndTextTuples]:
        """The answer still streaming, wrapped at the prose measure, with light inline markdown so
        it already looks like the block it will be committed as (code fences stay literal)."""
        if not self.run:
            return []
        tail = self.run.tail()
        if not tail.strip():
            return []
        width = max(1, min(self.width(), L.measure(self.width(), self.env)) - 2 - self._tail_indent())
        key = (tail, width)
        if self._tail_cache is not None and self._tail_cache[0] == key:
            return self._tail_cache[1]
        out: list[StyleAndTextTuples] = []
        fence = False
        for line in tail.rstrip("\n").split("\n"):
            if line.lstrip().startswith(("```", "~~~")):
                fence = not fence
                out += [[("class:tail class:dim", part)] for part in _wrap(line, width)]
                continue
            frags = [("class:tail", line)] if fence else _inline_md(line)
            out += _wrap_frags(frags, width)
        self._tail_cache = (key, out)
        return out

    def _tail_lines(self) -> list[StyleAndTextTuples]:
        rows = self._rows("tail")
        return self._tail_all()[-rows:] if rows > 0 else []

    def _tail_text(self) -> StyleAndTextTuples:
        pad = " " * self._tail_indent()
        return self._join([[("", pad)] + line for line in self._tail_lines()])

    def _running_tools(self) -> list:
        """Running steps worth a line: not the one an open approval or question is already asking about."""
        if self.run is None:
            return []
        tools = self.run.running_tools()
        if self.dialog is None or self.dialog.kind not in {"approval", "question"}:
            return tools
        asked = {str((d.payload or {}).get("tool_call_id") or "") for d in [self.dialog, *self.dialogs]} - {""}
        return [t for t in tools if t.id not in asked and t.name != "ask_user"]

    def _steps_text(self) -> StyleAndTextTuples:
        if not self.run:
            return []
        tools = self._running_tools()
        rows = self._rows("steps")
        if not tools or rows <= 0:
            return []
        now = self.now()
        w = self.width()
        g = self.caps.glyphs
        indent = "  " if w >= L.MICRO else ""
        if rows == 1 and len(tools) > 1:
            return [("class:dim", M.truncate(f"{indent}{len(tools)} steps running", w))]
        # Step lines exactly as before: up to three (four when exactly four run), else "+N more" on the last row.
        # Only rows beyond those go to a running command's output.
        n = len(tools)
        base = min(rows, min(3, n) + (1 if n > 3 else 0))
        show = tools[:base] if n <= base else tools[:base - 1]
        more = n - len(show)
        # Rows left after one line per step (and the "+N more" line) go to running commands' output, in order.
        spare = max(0, rows - len(show) - (1 if more else 0))
        tails: list[list[str]] = []
        for t in show:
            take = min(self._tail_cap(), len(t.tail), spare)
            tails.append(t.tail[-take:] if take else [])
            spare -= take
        lines: list[StyleAndTextTuples] = []
        for i, (t, tail) in enumerate(zip(show, tails)):
            style, glyph = M.ping((now * 1000) + i * 240, self.caps)
            dur = M.fmt_elapsed(now - t.started)
            # The output lines below say what the command is printing; the step line keeps the command.
            label = t.label + (f" {g.sep} {t.detail}" if t.detail and not tail else "")
            fixed = len(indent) + 2
            if w - fixed - M.width_of(dur) - 2 >= 8:
                lines.append([("", indent), (f"class:{style}", glyph + " "),
                              ("", M.truncate(label, w - fixed - M.width_of(dur) - 2)), ("class:dim", f"  {dur}")])
            else:
                lines.append([("", indent), (f"class:{style}", glyph + " "), ("", M.truncate(label, max(1, w - fixed)))])
            first, rest = (f"{indent}  {g.elbow}  ", f"{indent}     ") if w >= L.MICRO else (f"{g.elbow} ", "  ")
            for j, row in enumerate(tail):
                lead = first if j == 0 else rest
                lines.append([("class:dim", lead + M.truncate(row, max(1, w - M.width_of(lead) - 1)))])
        if more:
            lines.append([("class:dim", M.truncate(f"{indent}  +{more} more", w))])
        return self._join(lines)

    # ── the Tasks section (SPEC 3.9; wording shared with the app, tui/tasks.py) ────────────
    def _tasks_live(self) -> bool:
        """The agent's checklist is on screen while the run goes and the list is still open."""
        snap = self.run.tasks if self.run is not None else None
        return bool(snap) and snap.get("state") == "active"

    def _tasks_one_row(self) -> bool:
        return self.tasks_collapsed or self.width() < L.MICRO

    def _tasks_natural(self) -> int:
        if self._tasks_one_row():
            return 1
        return 1 + TK.SLOTS

    def _tasks_text(self) -> StyleAndTextTuples:
        run = self.run
        rows = self._rows("tasks")
        snap = run.tasks if run is not None else None
        if not snap or rows <= 0:
            return []
        w, g = self.width(), self.caps.glyphs
        now = self.now()
        item = TK.current(snap)
        waiting = run.needs_ok()
        if self._tasks_one_row() or rows == 1:
            glyph = g.task_doing if item else g.task_open
            return [("", " "), ("class:accent", glyph + " "),
                    ("", M.truncate(TK.one_row(snap), max(1, w - 3)))]
        spent = M.fmt_elapsed(now - run.tasks_since)
        lines: list[StyleAndTextTuples] = [[("class:bold", M.truncate(" " + TK.header(snap), max(1, w - M.width_of(spent) - 3))),
                                            ("class:dim", f" {g.sep} {spent}")]]
        shown, more = TK.window(snap, rows - 1)
        for entry in shown:
            current = entry is item
            clock = ""
            if current:
                clock = TK.NEEDS_OK if waiting else M.fmt_elapsed(now - run.task_step[1])
            left = f" {TK.mark(entry, g)} {TK.row_text(entry)}"
            narrow = w < L.NARROW or not clock
            if narrow:
                lines.append([("class:accent" if current else "class:dim" if entry.get("status") == "done" else "",
                               M.truncate(left, max(1, w - 1)))])
            else:
                room = max(1, w - M.width_of(clock) - 3)
                text = M.truncate(left, room)
                pad = " " * max(1, w - M.width_of(text) - M.width_of(clock) - 1)
                lines.append([("class:accent" if current else "", text), ("", pad), ("class:dim", clock)])
        if more:
            lines.append([("class:dim", M.truncate("   " + TK.more_text(more), w))])
        return self._join(lines[:rows])

    def _tail_cap(self) -> int:
        """Output lines a running command may show under its step: more on a tall terminal, none on a tiny one."""
        h = self.height()
        return 4 if h >= 28 else 2 if h >= 18 else 0

    def _status_text(self) -> StyleAndTextTuples:
        run = self.run
        if not run:
            return []
        now = self.now()
        stalled = (now - run.last_event) * 1000
        if run.running_tools() or self.dialog is not None or run.needs_ok():
            stalled = 0  # a long tool or a waiting approval is not a stall
        activity = run.activity(now)
        quiet = (now - run.last_specific) * 1000
        flav = M.flavour(now * 1000, quiet, self.caps) if activity.endswith(("is working", "is starting")) else ""
        if flav:
            activity = flav
        si = M.StatusInput(activity=activity, elapsed_s=now - run.started, tokens=run.tokens, stalled_ms=stalled,
                           needs_ok=run.needs_ok() and not run.stopping, stopping=run.stopping)
        return M.status_line(si, now * 1000, self.width(), self.caps)

    def _pending_lines(self, rows: Optional[int] = None) -> list[StyleAndTextTuples]:
        """What you sent while it runs. Cut to ``rows``: newest items first, then a one-line summary."""
        steers = [p for p in self.pending if p.kind == "steer"]
        queued = [p for p in self.pending if p.kind == "queue"]
        w = self.width()
        g = self.caps.glyphs
        ind = "  " if w >= L.MICRO else ""

        def head(text: str) -> StyleAndTextTuples:
            return [("class:dim", M.truncate(ind + text, w))]

        def item(p: PendingInput) -> StyleAndTextTuples:
            lead = f"{ind}{g.steer} "
            return [("class:dim", lead), ("", M.truncate(one_line(p.text, 400), max(1, w - M.width_of(lead))))]

        lines: list[StyleAndTextTuples] = []
        if steers:
            lines.append(head("Sent at the next checkpoint"))
            lines += [item(p) for p in steers[-3:]]
        if queued:
            edit = f" {g.sep} ↑ to edit the last one" if self.running and w >= 56 else ""
            lines.append(head("Queued for after this turn" + edit))
            lines += [item(p) for p in queued[-3:]]
        if rows is None or len(lines) <= rows:
            return lines
        parts = []
        if steers:
            parts.append(f"{len(steers)} to steer")
        if queued:
            parts.append(f"{len(queued)} queued")
        summary = head(f"{g.steer} " + f" {g.sep} ".join(parts))
        newest = [item(p) for p in (steers + queued)[-(rows - 1):]] if rows > 1 else []
        return [summary] + newest

    def _pending_text(self) -> StyleAndTextTuples:
        rows = self._rows("pending")
        return self._join(self._pending_lines(rows)) if rows > 0 else []

    def _menu_token(self) -> Optional[str]:
        text = self.buffer.text
        if not text.startswith("/") or "\n" in text or " " in text:
            return None
        return text

    def _menu_items(self) -> list:
        token = self._menu_token()
        if token is None or token == self.menu_dismissed:
            return []
        return filter_commands(token, self.commands)[:8]

    def _menu_text(self) -> StyleAndTextTuples:
        items = self._menu_items()
        rows = self._rows("menu")
        if not items or rows <= 0:
            return []
        w = self.width()
        sel = self.menu_index % len(items)
        top = max(0, min(sel - rows + 1, len(items) - rows)) if sel >= rows else 0
        indent = "  " if w >= L.MICRO else ""
        name_w = max(M.width_of(c.name) for c in items) + 3
        lines: list[StyleAndTextTuples] = []
        for i, c in enumerate(items[top:top + rows], start=top):
            chosen = i == sel
            mark = f"{self.caps.glyphs.select} " if chosen else "  "
            room = w - len(indent) - M.width_of(mark) - name_w
            name = c.name.ljust(name_w) if room >= 8 else c.name
            desc = M.truncate(c.desc, room) if room >= 8 else ""
            head = M.truncate(indent + mark + name, w)
            style = "class:menu.sel" if chosen else "class:menu.name"
            lines.append([(style, head)] + ([("class:menu.sel" if chosen else "class:menu.desc", desc)] if desc else []))
        return self._join(lines)

    def _shortcut_rows(self) -> list[str]:
        w = self.width()
        cols = 3 if w >= L.WIDE else 2 if w >= L.NARROW else 1
        indent = 2 if w >= L.MICRO else 0
        col_w = max(1, (w - indent) // cols)
        cells = [c for row in SHORTCUTS for c in row]
        rows = [cells[i:i + cols] for i in range(0, len(cells), cols)]
        out = []
        for row in rows:
            text = "".join(M.truncate(c, max(1, col_w - 2)).ljust(col_w) for c in row).rstrip()
            out.append(M.truncate(" " * indent + text, w))
        return out

    def _shortcuts_text(self) -> StyleAndTextTuples:
        rows = self._rows("shortcuts")
        lines = self._shortcut_rows()
        if rows <= 0:
            return []
        if len(lines) > rows:
            ind = "  " if self.width() >= L.MICRO else ""
            hidden = len(lines) - max(0, rows - 1)
            lines = lines[:max(0, rows - 1)] + [M.truncate(f"{ind}… {hidden} more rows (a taller terminal shows all)",
                                                           self.width())]
        return self._join([[("class:dim", line)] for line in lines])

    def _ctxbar_wanted(self) -> bool:
        """The context bar has something to show: a model call reported the prompt against its window."""
        return bool(self.context and self.context[1]) and self.dialog is None and self.browser is None

    def _ctxbar_text(self) -> StyleAndTextTuples:
        if not self._ctxbar_wanted():
            return []
        prompt, limit = self.context
        return M.context_bar(prompt, limit, self._live_w(), self.caps)

    def _footer_input(self, bar: Optional[bool] = None) -> M.FooterInput:
        notice = self.notice[0] if self.notice[1] > self.now() else ""
        ctx = None
        if self.context and self.context[1] and not bar:   # the bar under the input says it already
            ctx = round(100 * self.context[0] / self.context[1])
        agent = self.agent_name if self.core.agent_id else ""
        return M.FooterInput(model=self.model, agent=agent, project=self.project_name, approval_mode=self.approval_mode,
                             context_pct=ctx, held=self.held, running=self.running and self.dialog is None,
                             notice=notice, quiet=self.dialog is not None or self.browser is not None)

    def _footer_text(self) -> StyleAndTextTuples:
        lines = M.footer_lines(self._footer_input(bar=self._rows("ctxbar") > 0), self._live_w(), self.caps)
        rows = self._rows("footer") + self._rows("mode_line")
        return self._join(lines[:max(1, rows)])

    def _dialog_prompt(self) -> str:
        d = self.dialog
        return (d.text_prompt if d and d.text_prompt else "›") + ""

    # ── dialogs: fitted to the rows the plan gives them ─────────────
    def _dialog_chrome(self, rows: Optional[int]) -> int:
        """Rows under the options: the text field (when open) and the footer (a blank line + hint, or
        just the hint when space is short)."""
        d = self.dialog
        field = 1 if d is not None and d.text_mode else 0
        if rows is None:
            return field + 2
        # The blank line above the hint is the first thing to go when the dialog doesn't fit.
        return field + (2 if rows >= self._dialog_natural() else 1)

    def _dialog_minimum(self) -> int:
        d = self.dialog
        if d is None:
            return 0
        # What you need to decide without scrolling: the title rule, the first line of the body (the
        # question, or what the action is), every option up to 6, and the hint.
        first = 1 if d.body and d.body[0][0] != DIFF_MARK else 0
        return 1 + first + min(6, max(1, len(d.visible_options()))) + self._dialog_chrome(0)

    def _dialog_natural(self) -> int:
        left = len(self._dialog_lines(None))
        if self._two_col():
            left = max(left, 1 + min(len(self._diff_rows(self.dialog.change, self._diff_w(), 1)), self._diff_page()))
        return left + self._dialog_chrome(None)

    def _dialog_rows(self) -> int:
        """Rows for the dialog's own text (rule, body, options) at this frame."""
        total = self._rows("dialog")
        return max(1, total - self._dialog_chrome(total))

    def _dialog_text(self) -> StyleAndTextTuples:
        if self.dialog is None:
            return []
        return self._join(self._dialog_lines(self._dialog_rows()))

    def _option_line(self, d: Dialog, i: int, opt: Option, w: int) -> StyleAndTextTuples:
        g = self.caps.glyphs
        selected = i == d.selected
        mark = f"{g.select} " if selected else "  "
        num = "" if d.filterable else f"{i + 1}. "
        key = f"({opt.key})" if opt.key else ""
        left = " " + mark + num + opt.label
        if key and M.width_of(left) + 1 + M.width_of(key) > w - 1:
            key = ""   # keys go first when space runs out; the numbers still work
        avail = w - 1 - (M.width_of(key) + 1 if key else 0)
        hint = opt.hint
        if M.width_of(left) > avail:
            left, hint = M.truncate(left, max(1, avail)), ""
        elif hint and M.width_of(left) + 2 + M.width_of(hint) > avail:
            room = avail - M.width_of(left) - 2
            hint = M.truncate(hint, room) if room > 6 else ""
        body_style = "class:sel" if selected else ("class:dim" if opt.style == "dim" else "")
        out: StyleAndTextTuples = [(body_style, left)]
        used = M.width_of(left)
        if hint:
            out.append(("class:dim", "  " + hint))
            used += 2 + M.width_of(hint)
        if key:
            out += [("", " " * max(1, avail - used + 1)), ("class:key", key)]
        return out

    def _dialog_lines(self, rows: Optional[int]) -> list[StyleAndTextTuples]:
        """Rule, body, options. With ``rows``, fitted: options first (scrolled to the selection), then
        the rule, then the body (the diff gives way before the text, the title line is kept)."""
        d = self.dialog
        if d is None:
            return []
        two = self._two_col()
        w = self._left_w() if two else self._live_w()
        g = self.caps.glyphs
        style = "class:attention.rule" if d.attention else "class:rule"
        rule = M.rule(w, d.title, self.caps, style=style,
                      title_style="class:attention" if d.attention else "class:title")
        if w < 24 and d.title:
            rule = [("class:attention" if d.attention else "class:title", M.truncate(d.title, w))]
        vis = d.visible_options()
        pos = [i for i, _ in vis].index(d.selected) if d.selected in [i for i, _ in vis] else 0
        limit = 12 if rows is None else max(1, rows - (1 if rows >= 3 else 0))
        shown = min(len(vis), 12, limit)
        more = len(vis) - shown
        if more > 0 and shown >= 3:
            shown -= 1          # room for the "… N more" line
        top = max(0, min(pos - shown + 1, len(vis) - shown)) if pos >= shown else 0
        options = [self._option_line(d, i, opt, w) for i, opt in vis[top:top + shown]]
        if len(vis) > shown and shown >= 2:
            how = "↑↓ or type to filter" if d.filterable else "↑↓ to see them"
            options.append([("class:dim", M.truncate(f"   … {len(vis) - shown} more · {how}", w))])
        if d.filterable and d.filter_text:
            options.append([("class:dim", M.truncate(f"   filter: {d.filter_text}", w))])

        def body(diff_rows: Optional[int]) -> list[StyleAndTextTuples]:
            out: list[StyleAndTextTuples] = []
            for st, text in d.body:
                if st == DIFF_MARK:
                    if not two and diff_rows != 0:
                        out += self._stacked_diff(d, w, diff_rows)
                    continue
                for line in _wrap(text, max(1, w - 2)):
                    out.append([(st, " " + line)])
            return out + [[]] if out else out

        if rows is None:
            return [rule] + body(None) + options
        self._body_shown = 0
        left = rows - len(options)
        out = [rule] if left >= 1 and rows >= 3 else []
        left -= len(out)
        if left > 0 and d.body:
            full = body(None)
            whole = len(full) - 1 <= left
            if len(full) > left:
                text_only = len(body(0))
                diff_room = left - text_only
                full = body(diff_room if diff_room >= 3 else 0)
                if len(full) > left:
                    if d.kind == "approval" and d.change is None and len(d.body) > 1:
                        full = self._cut_card(d, full, left, w)
                    elif left == 1:
                        # The title line (the question, "Edit a file") whole on one line beats a hint.
                        st, text = d.body[0]
                        full = [[(st, M.truncate(" " + one_line(text, 400), w))]] if st != DIFF_MARK else full[:1]
                    elif left == 2:
                        full = full[:2]     # the title and the command ("$ pytest …") you are approving
                    else:
                        full = full[:left - 1] + [[("class:dim", M.truncate(" … ctrl+g for everything", w))]]
            out += full
            self._body_shown = 99 if whole else len(full)
        return out + options[:max(0, rows - len(out))] if len(out) + len(options) > rows else out + options

    def _cut_card(self, d: Dialog, full: list[StyleAndTextTuples], left: int, w: int) -> list[StyleAndTextTuples]:
        """A command (or arguments) card in ``left`` rows, fewer than it needs: its title on one line, then what
        it would run, then how much is missing. With one row left, a command goes before the title."""
        st, title = d.body[0]
        rows = full[len(_wrap(title, max(1, w - 2))):-1]
        head = [[(st, M.truncate(" " + title, w))]]
        if left == 1:
            # Plain arguments start with "{", which says less than the title.
            rows, head = rows if d.body[1][1].startswith("$ ") else head + rows, []
        room = left - len(head)
        counted = d.hidden and any(row and row[0][0] == "class:attention" for row in rows[:max(1, room - 1)])
        missing = d.hidden - 1 if d.hidden and not counted else 0
        if len(rows) <= room:
            return head + rows
        if room > 1:
            return head + rows[:room - 1] + [[("class:attention", M.truncate(" " + _more_lines(len(rows) - room + 1 + missing), w))]]
        missing += len(rows) - 1
        more = f" … +{missing} line{'s' * (missing != 1)} · ctrl+g" if w >= 40 else f" +{missing} ctrl+g"
        more = M.truncate(more, max(1, w // 2))
        st, text = rows[0][0]
        return head + [[(st, M.truncate(text, max(1, w - M.width_of(more)))), ("class:attention", more)]]

    def _action_unseen(self) -> bool:
        """The window is too small to show what an approval would allow (its command, arguments or file)."""
        d = self.dialog
        if d is None or d.kind != "approval" or self._two_col():
            return False
        self._dialog_lines(self._dialog_rows())        # fits the card to the window, and counts what is on it
        command = len(d.body) > 1 and d.body[1][1].startswith("$ ")
        # A command is on the card from one row; a file change needs its title and the file; the first line of
        # plain arguments is only "{".
        return self._body_shown < (1 if command else 2 if d.change is not None else 3)

    # ── approval diff (two columns or stacked) ─────────────────────
    def _two_col(self) -> bool:
        d = self.dialog
        return bool(d is not None and d.change is not None and d.change.hunks and not d.text_mode
                    and self.width() >= TWO_COL_MIN_W and self.height() >= TWO_COL_MIN_H)

    def _left_w(self) -> int:
        """The left column fits the longest option (labels are never cut), 44 by default, at most 64."""
        d = self.dialog
        longest = max((M.width_of(o.label) + 7 + (M.width_of(o.key) + 4 if o.key else 0) for o in (d.options if d else [])),
                      default=0)
        return max(TWO_COL_LEFT, min(64, longest + 2, self._live_w() - 60))

    def _diff_w(self) -> int:
        return max(20, self._live_w() - self._left_w()) - 2

    def _ansi_rows(self, lines, width: int) -> list[StyleAndTextTuples]:
        return [_crop(list(to_formatted_text(ANSI(row))), width) for row in DV.to_ansi(lines, width, self.caps)]

    def _diff_rows(self, change: DV.Change, width: int, indent: int) -> list[StyleAndTextTuples]:
        """Every diff row as fragments, cached: the live region redraws up to 20 times a second."""
        width = max(1, width)
        key = (id(change), width, indent)
        hit = self._diff_cache.get(key)
        if hit is None:
            rows, _ = DV.unified(change, width, self.caps, max_rows=None, indent=min(indent, max(0, width // 4)),
                                 hint="")
            hit = self._ansi_rows(rows, width)
            if len(self._diff_cache) > 8:
                self._diff_cache.clear()
            self._diff_cache[key] = hit
        return hit

    def _stacked_page(self, width: int) -> int:
        return 6 if width < L.NARROW else STACKED_DIFF_ROWS

    def _stacked_diff(self, d: Dialog, width: int, rows: Optional[int] = None) -> list[StyleAndTextTuples]:
        """Below 120 columns: at most 10 rows of the diff (6 under 60, fewer when the terminal is
        short), scrolled with pgup/pgdn, plus one line saying where you are."""
        page = self._stacked_page(width) if rows is None else max(1, min(self._stacked_page(width), rows - 1))
        rows_all = self._diff_rows(d.change, width, 4 if width >= L.NARROW else 1)
        top = max(0, min(d.diff_top, max(0, len(rows_all) - page)))
        shown = rows_all[top:top + page]
        rest = len(rows_all) - top - len(shown)
        g = self.caps.glyphs
        if rest > 0 or top:
            where = f"rows {top + 1}–{top + len(shown)} of {len(rows_all)}"
            text = (f"    {g.ellipsis} +{rest} lines {g.sep} {where} {g.sep} pgup/pgdn {g.sep} ctrl+g"
                    if rest > 0 else f"    {where} {g.sep} ctrl+g full diff")
            shown.append([("class:dim", M.truncate(text if width >= L.NARROW else text.strip(), width))])
        return shown

    def _diff_page(self) -> int:
        """Diff rows the right column would like (the plan may give it fewer)."""
        return max(4, self.height() - 8)

    def _scroll_page(self) -> tuple[int, int, int]:
        """(page, width, indent) of the diff on screen now, for PgUp/PgDn."""
        if self._two_col():
            return max(1, self._dialog_rows() - 1), self._diff_w(), 1
        w = self._live_w()
        return self._stacked_page(w), w, 4 if w >= L.NARROW else 1

    def _diff_pane_text(self) -> StyleAndTextTuples:
        """The right column: '┬─ src/dates.py · +3 −1 ───── rows 1–9 of 14 ─' over '│ ' + diff rows."""
        d = self.dialog
        if d is None or d.change is None or not self._two_col():
            return []
        g = self.caps.glyphs
        width = max(20, self._live_w() - self._left_w())
        rows = self._diff_rows(d.change, width - 2, 1)
        page = max(1, self._dialog_rows() - 1)
        top = max(0, min(d.diff_top, max(0, len(rows) - page)))
        d.diff_top = top
        shown = rows[top:top + page]
        where = f"rows {top + 1}–{top + len(shown)} of {len(rows)}"
        title = M.truncate(DV.summary_text(d.change, self.caps), max(10, width - M.width_of(where) - 10))
        fill = max(1, width - 3 - M.width_of(title) - 2 - M.width_of(where) - 2)
        top_rule = "┬" if not self.caps.ascii else "+"
        bar = "class:attention.rule" if d.attention else "class:rule"
        out: StyleAndTextTuples = [(bar, top_rule + g.rule + " "), ("class:title", title), (bar, " " + g.rule * fill + " "),
                                   ("class:dim", where), (bar, " " + g.rule)]
        left_lines = len(self._dialog_lines(self._dialog_rows()))
        for i in range(min(page, max(len(shown), left_lines - 1))):
            out += [("", "\n"), (bar, g.vbar + " ")]
            if i < len(shown):
                out += shown[i]
        return out

    def _dialog_footer(self) -> StyleAndTextTuples:
        d = self.dialog
        if d is None:
            return []
        if d.text_mode:
            text = "enter to send · esc " + ("to deny without a note" if d.kind == "approval" else "to go back")
        elif self._action_unseen():
            what = "change" if d.change is not None else "command" if d.body[1:] and d.body[1][1].startswith("$ ") else "action"
            text = f"{what} not shown · ctrl+g shows it · only once or no in a window this small"
        elif d.footer:
            text = d.footer
        else:
            text = f"{self.caps.glyphs.arrow_up_down} choose · enter confirm · esc cancel"
        line = [("class:dim", M.truncate(" " + text, self._live_w()))]
        total = self._rows("dialog")
        blank = self._dialog_chrome(total) - (1 if d.text_mode else 0) > 1
        return ([("", "\n")] if blank else []) + line

    # ── key bindings ─────────────────────────────────────────────────
    def _key_bindings(self, dialog_open, text_mode, is_running, browser_open=None) -> KeyBindings:
        kb = KeyBindings()
        composer = has_focus(self.buffer)
        nav = dialog_open & ~text_mode
        empty = Condition(lambda: self.buffer.text == "")
        browsing = browser_open if browser_open is not None else Condition(lambda: False)

        # ── the session manager (tui/sessions.py) ──
        # Left on an empty input has nothing to move over, so it opens the list of conversations.
        # With any text in the input it is the ordinary cursor key.
        @kb.add("left", filter=composer & empty & ~dialog_open)
        def _sessions_open(event) -> None:
            self.open_sessions()

        @kb.add("up", filter=browsing)
        @kb.add("down", filter=browsing)
        @kb.add("pageup", filter=browsing)
        @kb.add("pagedown", filter=browsing)
        @kb.add("home", filter=browsing)
        @kb.add("end", filter=browsing)
        @kb.add("tab", filter=browsing)
        @kb.add("s-tab", filter=browsing)
        @kb.add("enter", filter=browsing)
        @kb.add("right", filter=browsing)
        @kb.add("left", filter=browsing)
        @kb.add("backspace", filter=browsing)
        @kb.add("delete", filter=browsing)
        @kb.add("c-d", filter=browsing)
        @kb.add("c-n", filter=browsing)
        @kb.add("escape", filter=browsing, eager=True)
        def _sessions_keys(event) -> None:
            self._browser_key(event.key_sequence[0].key)

        @kb.add(Keys.Any, filter=browsing)
        def _sessions_char(event) -> None:
            if self.browser is not None and event.data and event.data.isprintable():
                if not self.browser.confirm_delete and not self.browser.deleting:
                    self.browser.type(event.data)
                self.app.invalidate()

        @kb.add("pageup", filter=composer)
        @kb.add("pagedown", filter=composer)
        def _scroll_conversation(event) -> None:
            room = max(1, self._conversation_height() - 1)
            self._scroll_history(-room if event.key_sequence[0].key == Keys.PageUp else room)

        @kb.add("c-home", filter=composer)
        @kb.add("c-end", filter=composer)
        def _history_edge(event) -> None:
            if event.key_sequence[0].key == Keys.ControlEnd:
                self._history_top = None
            else:
                self._scroll_history(-len(self._transcript_rows()))

        @kb.add("enter", filter=composer)
        def _enter(event) -> None:
            items = self._menu_items()
            text = self.buffer.text
            if items and text.startswith("/"):
                # An exact command name wins over the highlighted row.
                typed = lookup(text.strip(), self.commands)
                cmd = typed or items[self.menu_index % len(items)]
                self.buffer.set_document(Document(cmd.name), bypass_readonly=True)
                self.buffer.append_to_history()
                self.buffer.reset()
                self._dispatch(cmd.name, record=text)
                return
            if text.endswith("\\") and not text.endswith("\\\\"):
                self.buffer.delete_before_cursor(1)
                self.buffer.insert_text("\n")
                return
            self._submit()

        @kb.add("c-j", filter=composer)
        @kb.add("escape", "enter", filter=composer)
        def _newline(event) -> None:
            self.buffer.insert_text("\n")

        @kb.add("tab", filter=composer)
        def _tab(event) -> None:
            items = self._menu_items()
            if items:
                cmd = items[self.menu_index % len(items)]
                self.buffer.set_document(Document(cmd.name + " "), bypass_readonly=True)
                return
            if self.running and self.buffer.text.strip():
                text = self._take_input()
                self._spawn(self._queue(text))

        @kb.add("s-tab", filter=~browsing)
        def _cycle(event) -> None:
            if self.dialog is not None:
                return
            self._spawn(self._cycle_mode())

        @kb.add("escape", filter=composer)
        def _escape(event) -> None:
            now = self.now()
            if self._menu_items():
                self.menu_dismissed = self.buffer.text
                return
            if self.show_shortcuts:
                self.show_shortcuts = False
                return
            if self.running:
                self._spawn(self._stop())
                return
            if now - self.esc_at < 0.6 and self.buffer.text:
                self.buffer.append_to_history()
                self.buffer.reset()
                self.say_notice("draft cleared (saved to history)")
            self.esc_at = now

        @kb.add("c-c")
        def _ctrl_c(event) -> None:
            now = self.now()
            # "Twice" only counts presses with the same meaning: a press that stopped a run does not
            # arm "exit", so stop-then-quick-second-press never quits the app by surprise.
            mode = "run" if self.running else "idle"
            twice = now - self.ctrl_c_at < 2.0 and self._ctrl_c_mode == mode
            self.ctrl_c_at = now
            self._ctrl_c_mode = mode
            if self.dialog is not None:
                self._close_dialog(Action("cancel", self.dialog.escape_value if self.dialog.kind != "approval" else None))
                return
            if self.browser is not None:
                if self.browser.confirm_delete:
                    self.browser.confirm_delete = None
                else:
                    self.close_sessions()
                return
            if self.running:
                if twice:
                    self._detach()
                else:
                    self._spawn(self._stop())
                    self.say_notice("stopping · ctrl+c again to detach", 2.0)
                return
            if self.buffer.text:
                self.buffer.reset()
                return
            if twice:
                event.app.exit()
            else:
                self.say_notice("press ctrl+c again to exit", 2.0)

        @kb.add("c-d", filter=composer & empty)
        def _ctrl_d(event) -> None:
            if self.running:
                self._detach()
            else:
                event.app.exit()

        @kb.add("up", filter=composer)
        def _up(event) -> None:
            items = self._menu_items()
            if items:
                self.menu_index = (self.menu_index - 1) % len(items)
                return
            if self.running and not self.buffer.text and any(p.kind == "queue" for p in self.pending):
                self._spawn(self._pull_back())
                return
            self.buffer.auto_up(count=event.arg)

        @kb.add("down", filter=composer)
        def _down(event) -> None:
            items = self._menu_items()
            if items:
                self.menu_index = (self.menu_index + 1) % len(items)
                return
            self.buffer.auto_down(count=event.arg)

        @kb.add("?", filter=composer & empty)
        def _question(event) -> None:
            self.show_shortcuts = not self.show_shortcuts

        @kb.add("c-t")
        def _ctrl_t(event) -> None:
            self.tasks_collapsed = not self.tasks_collapsed
            self._forget_plan()
            event.app.invalidate()

        @kb.add("c-o")
        def _ctrl_o(event) -> None:
            self._spawn(self._pager())

        @kb.add("c-g", filter=composer)
        def _editor(event) -> None:
            self.buffer.open_in_editor(validate_and_handle=False)

        @kb.add("c-g", filter=dialog_open)
        def _full_args(event) -> None:
            if self.dialog and self.dialog.full_text:
                self._spawn(self._page_text(self.dialog.full_text, end=self.dialog.change is None))

        @kb.add("c-l")
        def _redraw(event) -> None:
            event.app.renderer.erase()
            event.app.invalidate()

        @kb.add("c-z")
        def _suspend(event) -> None:
            event.app.suspend_to_background()

        card_open = Condition(lambda: self.dialog is not None and self.dialog.is_card and not self.dialog.text_mode)

        @kb.add(Keys.BracketedPaste, filter=composer | card_open)
        def _paste(event) -> None:
            data = event.data.replace("\r\n", "\n").replace("\r", "\n")
            lines = data.rstrip("\n").count("\n") + 1
            if len(data) > PASTE_CHARS or lines > PASTE_LINES:
                n = str(len(self.chips) + 1)
                self.chips[n] = data
                self.buffer.insert_text(f"[Pasted {len(data):,} chars · {lines} lines #{n}]")
            else:
                self.buffer.insert_text(data)

        # dialog navigation
        @kb.add("up", filter=nav)
        @kb.add("down", filter=nav)
        @kb.add("enter", filter=nav)
        @kb.add("escape", filter=nav, eager=True)
        def _dialog_keys(event) -> None:
            d = self.dialog
            before = None if d is None or d.guarded(self.now()) else (d.selected, d.text_mode)
            key = {"up": "up", "down": "down", "c-m": "enter", "escape": "escape"}.get(event.key_sequence[0].key,
                                                                                      event.key_sequence[0].key)
            self._dialog_key(key)
            if before is not None:    # a key that changed nothing on the card was typing
                self._card_key = self.dialog is not d or (d.selected, d.text_mode) != before

        @kb.add("pageup", filter=nav)
        @kb.add("pagedown", filter=nav)
        def _dialog_scroll(event) -> None:
            d = self.dialog
            if d is None or d.change is None:
                return
            page, width, indent = self._scroll_page()
            total = len(self._diff_rows(d.change, width, indent))
            step = max(1, page - 2)
            top = d.diff_top
            d.scroll_diff(step if event.key_sequence[0].key == Keys.PageDown else -step, total, page)
            self._card_key = d.diff_top != top and not d.guarded(self.now())
            self.app.invalidate()

        @kb.add("backspace", filter=nav)
        def _dialog_backspace(event) -> None:
            if self.dialog and self.dialog.filterable and self.dialog.filter_text:
                self._card_key = not self.dialog.guarded(self.now())
                self.dialog.filter_text = self.dialog.filter_text[:-1]
                self._refilter()
            elif self.dialog and self.dialog.is_card:
                self.buffer.delete_before_cursor()   # a card has no use for it: it corrects the message

        @kb.add(Keys.Any, filter=nav)
        def _dialog_char(event) -> None:
            data = event.data
            d = self.dialog
            if d is None or not data or not data.isprintable():
                return
            if d.is_card and any(k.key != Keys.CPRResponse for k in event.key_processor.input_queue):
                # More keys came in the same read: a script, or a paste in a terminal that doesn't mark one.
                self._not_an_answer(d.ignore(data, self.now()))
                return
            if d.filterable and not (d.is_card and d.guarded(self.now())):
                d.filter_text += data
                self._refilter()
                self._card_key = True
                return
            self._dialog_key(data)

        @kb.add("enter", filter=text_mode)
        def _dialog_text_enter(event) -> None:
            if self.dialog:
                text = self.dialog_buffer.text
                self.dialog_buffer.reset()
                self._close_dialog(self.dialog.submit_text(text))

        @kb.add("escape", filter=text_mode, eager=True)
        def _dialog_text_escape(event) -> None:
            if self.dialog:
                self.dialog_buffer.reset()
                self._close_dialog(self.dialog.cancel_text())

        return kb

    def _before_key(self, keys) -> None:
        self._card_key = False
        self._keyed = (self.dialog, getattr(keys, "_previous_key_sequence", None))

    def _after_key(self, keys) -> None:
        """Any key that did not move over or answer the open card is typing: its quiet moment starts again.

        A rule over every key, so a new shortcut or an editing key can't be forgotten. The mouse is not typing.
        """
        d, before = self._keyed
        if self._card_key or d is None or d is not self.dialog or not d.is_card or d.text_mode:
            return
        last = getattr(keys, "_previous_key_sequence", None)
        if last and last is not before and last[-1].key in _MOUSE:
            return
        d.ignore("", self.now())

    def _refilter(self) -> None:
        d = self.dialog
        if d is None:
            return
        vis = [i for i, _ in d.visible_options()]
        if vis and d.selected not in vis:
            d.selected = vis[0]

    def _dialog_key(self, key: str) -> None:
        d = self.dialog
        if d is None:
            return
        action = d.key(key, self.now())
        if action.kind == "choose" and action.value in ("always", "persist") and self._action_unseen():
            self.say_notice("only once: the card can't show what it would allow here")
            return
        if d.text_mode:
            self.dialog_buffer.reset()
            self.app.layout.focus(self.dialog_text_window)
            return
        if d.is_card and action.kind == "none" and action.text:
            self._not_an_answer(action)
        self._close_dialog(action)

    def _not_an_answer(self, action: Action) -> None:
        """A character the card ignored: the rest of a message being typed, so it stays in that message."""
        if self.buffer.text:
            self.buffer.insert_text(action.text)
        self.say_notice("the card takes an answer after a short pause")

    def _on_text_changed(self) -> None:
        if self.buffer.text:
            self.typed = True
            self.pet.typed = self.now()
            self.show_shortcuts = False
        token = self._menu_token()
        if token != self.menu_dismissed:
            self.menu_dismissed = None
        self.menu_index = 0 if token is None else self.menu_index

    # ── the session manager ──────────────────────────────────────────
    def open_sessions(self) -> None:
        """Open the full session manager (← on an empty input, /sessions)."""
        if self.dialog is not None:
            return
        self.browser = SessionBrowser(current_id=self.sid or "", project_id=self.core.project_id or "",
                                      prefer_id=str((self.last_here or {}).get("thread_id") or ""), mode="page")
        self.show_shortcuts = False
        try:
            self.app.layout.focus(self.session_page_window)
        except ValueError:
            pass
        self.app.invalidate()
        self._spawn(self._load_sessions())

    def close_sessions(self) -> None:
        """Back to the conversation you were in, untouched."""
        if self.browser is None:
            return
        self.browser = None
        if self.dialog is None:
            try:
                self.app.layout.focus(self.composer_window)
            except ValueError:
                pass
        self.app.invalidate()

    async def _load_sessions(self) -> None:
        browser = self.browser
        if browser is None:
            return
        self._sessions_refreshed_at = self.now()
        try:
            try:
                rows = (await self.call(self.client.get, "/sessions/overview", limit=200) or {}).get("items") or []
            except ApiError as exc:
                if exc.status not in {404, 405}:
                    raise
                # An older backend: the plain thread list, without agents, projects or status.
                rows = [from_thread(t) for t in await self.call(self.client.threads, 200) if not t.get("archived")]
        except (ApiError, ConnectError) as exc:
            if self.browser is browser:
                browser.loading, browser.error = False, f"could not load conversations: {one_line(str(exc), 120)}"
                self.app.invalidate()
            return
        if self.browser is browser and not browser.deleting and browser.confirm_delete is None:
            browser.load(rows)
            self._forget_plan()
            self.app.invalidate()

    def _browser_text(self) -> StyleAndTextTuples:
        if self.browser is None:
            return []
        return self._join(self.browser.lines(self.width(), max(1, self._rows("sessions")), self.caps))

    def _session_page_text(self) -> StyleAndTextTuples:
        if self.browser is None:
            return []
        elapsed = (self.now() - self.browser.opened_at) * 1000
        return self._join(sessionpage.render(self.browser, self.width(), self.height(), self.caps, elapsed=elapsed))

    def _browser_key(self, key) -> None:
        browser = self.browser
        if browser is None or browser.deleting:
            return
        if browser.confirm_delete is not None:
            if key == Keys.Escape:
                browser.confirm_delete = None
            elif key in {Keys.Enter, Keys.ControlM}:
                browser.deleting = True
                self._spawn(self._delete_session(browser))
            self.app.invalidate()
            return
        page = max(1, self.height() - sessionpage.HEAD - sessionpage.FOOT - 2)
        move = browser.move_page
        if key in {Keys.Up, Keys.Down, Keys.PageUp, Keys.PageDown, Keys.Home, Keys.End, Keys.Tab, Keys.BackTab}:
            browser.editing = False
        if key == Keys.Up:
            move(-1)
        elif key == Keys.Down:
            move(1)
        elif key == Keys.PageUp:
            move(-page)
        elif key == Keys.PageDown:
            move(page)
        elif key == Keys.Home:
            browser.jump_page(False)
        elif key == Keys.End:
            browser.jump_page(True)
        elif key == Keys.Tab:
            browser.cycle_scope(1)
        elif key == Keys.BackTab:
            browser.cycle_scope(-1)
        elif key in {Keys.Backspace, Keys.Delete}:
            if browser.editing and browser.query:
                if key == Keys.Backspace:
                    browser.backspace()
            else:
                browser.error = ""
                browser.confirm_delete = browser.chosen()
        elif key in {Keys.Escape, Keys.Right}:
            if key != Keys.Escape or not browser.clear_query():
                self.close_sessions()
        elif key == Keys.ControlD:
            self.close_sessions()
        elif key == Keys.ControlN:
            self.close_sessions()
            self._spawn(self._leave_for(self.cmd_new([])))
        elif key in {Keys.Enter, Keys.ControlM}:
            row = browser.chosen()
            if row is not None:
                self.close_sessions()
                if row.get("thread_id") == self.sid:
                    self.say_notice("you are already in this conversation")
                else:
                    self._spawn(self._resume_row(row))
        self._forget_plan()
        self.app.invalidate()

    async def _delete_session(self, browser: SessionBrowser) -> None:
        thread_id = str((browser.confirm_delete or {}).get("thread_id") or "")
        try:
            await self.call(self.client.delete_thread, thread_id)
        except (ApiError, ConnectError) as exc:
            if not isinstance(exc, ApiError) or exc.status != 404:
                browser.error = one_line(str(exc), 160)
                return
        finally:
            browser.deleting = False
            browser.confirm_delete = None
            self.app.invalidate()
        browser.remove(thread_id)
        if str((self.last_here or {}).get("thread_id") or "") == thread_id:
            self.last_here = None
        if self.sid == thread_id:
            # A completed stream can still be attached in this client for a moment.
            if self.run is not None:
                self._detach()
            await self._fresh_view(None)
        self._forget_plan()
        self.app.invalidate()

    async def _resume_row(self, row: dict) -> None:
        # The thread record is what the rest of the client holds; the overview row only chose it.
        try:
            session = await self.call(self.client.thread, str(row.get("thread_id")))
        except ApiError:
            session = row
        await self._leave_for(self._switch(session))

    async def _leave_for(self, opening) -> None:
        """Open another chat from the session list. Commands still waiting were typed for the chat being left."""
        waited, self.deferred = self.deferred, []
        await opening
        if waited:
            self.note(f"{', '.join(one_line(t, 40) for t in waited)} did not run: you opened another chat")

    # ── dialogs ──────────────────────────────────────────────────────
    def open_dialog(self, d: Dialog) -> None:
        self.dialogs.append(d)
        if self.dialog is None:
            self._show_next_dialog()

    def _show_next_dialog(self) -> None:
        if self.dialog is not None or not self.dialogs:
            return
        self.dialog = self.dialogs.pop(0)
        self.dialog.opened_at = self.now()
        self.show_shortcuts = False
        self.browser = None   # something needs a decision: the list gives way
        try:
            self.app.layout.focus(self.dialog_window)
        except ValueError:
            pass
        self.app.invalidate()

    def _close_dialog(self, action: Action) -> None:
        d = self.dialog
        if d is None or action.kind == "none":
            return
        self.dialog = None
        try:
            self.app.layout.focus(self.composer_window)
        except ValueError:
            pass
        if d.on_result is not None:
            result = d.on_result(action)
            if asyncio.iscoroutine(result):
                self._spawn(result)
        self._show_next_dialog()
        self.app.invalidate()

    def drop_dialogs(self, pred: Callable[[Dialog], bool]) -> None:
        self.dialogs = [d for d in self.dialogs if not pred(d)]
        if self.dialog is not None and pred(self.dialog):
            self.dialog = None
            try:
                self.app.layout.focus(self.composer_window)
            except ValueError:
                pass
            self._show_next_dialog()

    def ask(self, title: str, options: list[Option], *, body: Optional[list[tuple[str, str]]] = None,
            attention: bool = False, footer: str = "", selected: int = 0, filterable: bool = False,
            kind: str = "picker", text_prompt: str = "") -> "asyncio.Future":
        """Open a dialog and await the Action."""
        fut = asyncio.get_running_loop().create_future()

        def done(action: Action) -> None:
            if not fut.done():
                fut.set_result(action)

        self.open_dialog(Dialog(title=title, options=options, body=body or [], attention=attention, footer=footer,
                                guard=GUARD_S if kind == "picker" else CARD_GUARD_S,
                                selected=selected, filterable=filterable, kind=kind, on_result=done,
                                text_prompt=text_prompt))
        return fut

    # ── input ────────────────────────────────────────────────────────
    def _take_input(self) -> str:
        text = self.buffer.text
        self.buffer.append_to_history()
        self.buffer.reset()
        return self._expand_chips(text)

    def _expand_chips(self, text: str) -> str:
        def sub(m: re.Match) -> str:
            return self.chips.get(m.group(1), m.group(0))
        return CHIP_RE.sub(sub, text)

    def _submit(self) -> None:
        raw = self.buffer.text
        if self._resetting or not raw.strip():
            return
        if raw.startswith("/") and not raw.startswith("//"):
            self.buffer.append_to_history()
            self.buffer.reset()
            self._dispatch(raw.strip(), record=raw)
            return
        self._history_top = None
        text = self._take_input()
        display = raw[1:] if raw.startswith("//") else raw
        if raw.startswith("//"):
            text = text[1:]
        self._spawn(self.send(text, display=display))

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)

        def done(t: asyncio.Task) -> None:
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                self._report(exc)

        task.add_done_callback(done)

    def _rediscover(self) -> bool:
        """After a lost connection: is the backend back on another port? If so, use it. True when switched.

        A restarted backend publishes a new endpoint file (port and key). The terminal used to keep the old
        address until it was restarted too. Only an address found in that file is followed: one given with
        --url or ECHOSPEAK_URL is the owner's choice.
        """
        if self.endpoint.source in {"flag", "env"}:
            return False
        try:
            found = discovery.discover(env=self.env)
        except Exception:  # noqa: BLE001
            return False
        if found.source != "endpoint-file" or (found.url == self.client.base_url and found.key == self.client.key):
            return False
        try:
            self.client.retarget(found.url, found.key)
        except ValueError:
            return False
        self.endpoint = found
        return True

    def _report(self, exc: BaseException) -> None:
        if isinstance(exc, ConnectError) and self._rediscover():
            self.emit(B.Note(self.caps.glyphs.ok, "the backend restarted; reconnected to it. Send that again.", "dim", 2))
            return
        if isinstance(exc, ApiError):
            self.emit(B.Note(self.caps.glyphs.fail, one_line(exc.detail, 300), "error", 2))
        elif isinstance(exc, ConnectError):
            self.emit(B.Note(self.caps.glyphs.fail, f"cannot reach the backend: {one_line(exc, 200)}", "error", 2))
        elif isinstance(exc, LookupError):
            self.emit(B.Note(self.caps.glyphs.fail, one_line(exc, 300), "error", 2))
        else:
            self.emit(B.Note(self.caps.glyphs.fail, f"{type(exc).__name__}: {one_line(exc, 300)}", "error", 2))

    # ── runs ─────────────────────────────────────────────────────────
    def _open_chat(self, session: Optional[dict]) -> None:
        """Another chat (None: a new one) is on screen now. A message still on its way stays with the one it was typed in."""
        self.core.session = session
        self._chat = copy.copy(self.core)

    def _chat_here(self) -> Core:
        """The chat on screen, for a message sent now. It is a copy, so creating it can't replace a chat opened since."""
        chat = self._chat
        chat.agent_id, chat.project_id = self.core.agent_id, self.core.project_id
        if self.core.session is not None or not self._sending.locked():     # locked: it may be being created
            chat.session = self.core.session
        return chat

    def send(self, text: str, request_id: str = "", queued: bool = False, display: str = "", chat: Any = None):
        """Send a message: await or spawn the result. It counts as on its way from this call on."""
        out = Outgoing(text, display or text, chat)
        self._unsent.append(out)
        return self._send(out, request_id, queued)

    async def _send(self, out: Outgoing, request_id: str, queued: bool) -> None:
        # One at a time and in the order typed: until the first message has its conversation and its run, a
        # second one would start its own. It waits, and then joins the run like any message sent during one.
        started = False
        out.chat = out.chat or self._chat_here()
        async with self._sending:
            try:
                if out.stopped:
                    pass
                elif out.chat is not self._chat:
                    await self._send_elsewhere(out, request_id)
                elif self.running:
                    out.leaving = True
                    await self._steer(out.text, out.chat)
                else:
                    started = await self._start(out, request_id, queued)
            finally:
                self._unsent.remove(out)
                if not self.running:
                    await self._run_deferred()      # a command that waited for a run that never started
        if started:
            await self._refresh_title()

    async def _start(self, out: Outgoing, request_id: str, queued: bool) -> bool:
        chat = out.chat
        # Paste chips stay chips in the transcript; the backend gets the full text.
        self.emit(B.UserLine(out.display, queued=queued))
        try:
            await self.call(chat.ensure_session, CHIP_RE.sub("(pasted text)", out.display))
        except (ApiError, ConnectError) as exc:
            if chat is not self._chat:
                self._not_sent(out, exc)
            elif not out.stopped:
                self._report(exc)
            return False
        if chat is self._chat:
            self.core.session = chat.session
        if out.stopped:
            return False
        if chat is not self._chat:
            await self._send_elsewhere(out, request_id)
            return False
        rid = request_id or new_request_id()
        # Mark busy before the network round trip so a second Enter steers instead of racing a 409.
        out.leaving = True
        self._begin_run(rid)
        run = self.run
        try:
            first = await self.call(submit, self.client, chat.sid, out.text, rid, chat.agent_id)
        except (ApiError, ConnectError) as exc:
            if self.run is run:
                self.run = None
            if chat is self._chat:
                self._report(exc)
            else:
                self._not_sent(out, exc)
            return False
        if self.run is not run:                 # left or detached meanwhile: it runs on without being followed here
            return False
        self._follow(rid, first)
        return True

    async def _send_elsewhere(self, out: Outgoing, request_id: str = "") -> None:
        """Another chat was opened before this message left: it goes to the chat it was typed in, not the one on screen."""
        chat = out.chat
        try:
            await self.call(chat.ensure_session, CHIP_RE.sub("(pasted text)", out.display))
            try:
                await self.call(self.client.steer, chat.sid, out.text)
            except ApiError:                    # nothing runs there
                await self.call(submit, self.client, chat.sid, out.text, request_id or new_request_id(), chat.agent_id)
        except (ApiError, ConnectError) as exc:
            self._not_sent(out, exc)
            return
        self.note(f"“{one_line(out.display, 60)}” went to the chat you left · /resume {chat.sid[:8]}")

    def _not_sent(self, out: Outgoing, exc: BaseException) -> None:
        detail = one_line(exc.detail if isinstance(exc, ApiError) else exc, 200)
        self.emit(B.Note(self.caps.glyphs.fail, f"not sent to the chat you left ({detail}): {out.display}", "error", 2))

    def _take_back(self) -> bool:
        """Messages that have not left this chat yet go back into the message box. True when there were any."""
        mine = [o for o in self._unsent if o.chat is self._chat and not o.leaving and not o.stopped]
        if not mine:
            return False
        for out in mine:
            out.stopped = True
        text = "\n".join(o.display for o in mine)
        text = ("/" if text.startswith("/") else "") + text + ("\n" + self.buffer.text if self.buffer.text else "")
        self.buffer.set_document(Document(text, len(text)))
        self.note("stopped before it was sent · the text is back in the message box")
        return True

    def _begin_run(self, rid: str) -> None:
        self.run_gen += 1
        session_agent = self.core.agent_id or ""
        self._started = True
        self.run = Run(rid, self.now(), glyphs=self.caps.glyphs, session_agent=session_agent, verbose=self.verbose)
        self._held_base = self.held
        self.app.invalidate()

    def _follow(self, rid: str, first=None, after: int = 0) -> None:
        gen = self.run_gen
        abandon = threading.Event()
        self.follow_abandon = abandon
        loop = self.loop
        sid = self.sid
        events = self._events

        def put(item) -> None:
            loop.call_soon_threadsafe(events.put_nowait, (gen, item))

        cursor = [after]

        def on_event(evt: dict) -> None:
            if abandon.is_set():
                raise _Abandon()
            try:
                cursor[0] = max(cursor[0], int(evt.get("_replay_seq") or 0))
            except (TypeError, ValueError):
                pass
            put(("event", evt))

        def worker() -> None:
            stream = first
            dead = 0
            while not abandon.is_set():
                try:
                    status, _cursor = follow(self.client, sid, rid, after=cursor[0], first=stream, on_event=on_event,
                                             sleep=lambda s: abandon.wait(s))
                    put(("done", status))
                    return
                except _Abandon:
                    return
                except ConnectError as exc:
                    # A long tool or a waiting approval can leave the stream idle; that is not a lost run.
                    stream = None
                    try:
                        self.client.health()
                        dead = 0
                    except (ConnectError, ApiError):
                        if self._rediscover():
                            # The backend restarted on another port; the run's journal is in the same data folder.
                            put(("notice", "the backend restarted; reconnected"))
                            dead = 0
                            continue
                        dead += 1
                        put(("notice", f"connection lost ({one_line(exc, 80)}); retrying"))
                        if dead >= 5:
                            put(("fail", exc))
                            return
                        abandon.wait(3.0)
                except Exception as exc:  # noqa: BLE001
                    put(("fail", exc))
                    return

        threading.Thread(target=worker, name="echo-follow", daemon=True).start()

    async def _consume(self) -> None:
        assert self._events is not None
        while True:
            gen, (kind, payload) = await self._events.get()
            if gen != self.run_gen or self.run is None:
                continue
            run = self.run
            now = self.now()
            if kind == "event":
                etype = str(payload.get("type") or "")
                blocks = run.feed(payload, now)
                if etype == "task_list" and run.tasks:
                    self.last_tasks = run.tasks
                    self._forget_plan()
                # The run keeps its own full-detail transcript; it joins the session's when the run ends.
                self.emit(*blocks, transcript=False)
                if run.redraw:              # a line already on screen changed (the turn's trim line, card H3)
                    run.redraw = False
                    self.rerender()
                if etype == "token_usage" and run.context:
                    self.context = run.context
                    try:
                        self.session_tokens["prompt"] += int(payload.get("prompt") or 0)
                        self.session_tokens["completion"] += int(payload.get("completion") or 0)
                    except (TypeError, ValueError):
                        pass
                elif etype in {"approval_request", "approval_pending"}:
                    await self._on_approval(payload, verified=not payload.get("_recovered"))
                elif etype == "approval_resolved":
                    aid = str(payload.get("id") or "")
                    self.drop_dialogs(lambda d, aid=aid: d.kind in {"approval", "question"}
                                      and str((d.payload or {}).get("id")) == aid)
                elif etype == "approval_held":
                    self.held = getattr(self, "_held_base", 0) + run.held
                elif etype == "steer_applied":
                    text = str(payload.get("text") or "")
                    for i, p in enumerate(self.pending):
                        if p.kind == "steer" and (p.text.strip() == text.strip() or i == 0):
                            self.pending.pop(i)
                            break
                elif etype == "agent_start":
                    self.app.invalidate()
            elif kind == "notice":
                self.emit(B.Note("·", one_line(payload, 200), "dim", 2))
            elif kind in {"done", "fail"}:
                status = payload if kind == "done" else "failed"
                if kind == "fail":
                    self.emit(B.Note(self.caps.glyphs.fail, f"lost the run: {one_line(payload, 300)}", "error", 0))
                await self._end_run(status)
            self.app.invalidate()

    async def _end_run(self, status: str) -> None:
        run = self.run
        if run is None:
            return
        self.emit(*run.finish(status, self.now()), transcript=False)
        self.transcript.extend(run.transcript)
        self.changes.extend(run.changes)
        if run.final_text:
            self.last_answer = run.final_text
            if status not in {"failed", "cancelled", "canceled", "interrupted", "stopped", "error"} and await self._read_aloud_on():
                asyncio.ensure_future(self._speak(run.final_text))
        self.session_tokens["runs"] += 1
        self.run = None
        self.pet.run_ended(run, status, self.now())
        self.follow_abandon = None
        self.drop_dialogs(lambda d: d.kind in {"approval", "question"})
        steers = [p for p in self.pending if p.kind == "steer"]
        self.pending = [p for p in self.pending if p.kind != "steer"]
        if steers:
            # The backend moves unread steers to the durable queue when the turn ends.
            self.note("Your note arrived after the task finished; it runs next as a follow-up.")
        await self._settings_hint(run)
        await self._refresh_title()
        await self._sync_queue()
        await self._sync_held()
        if status == "completed":
            await self._run_queued()
        elif self.pending:
            self.note("Queued follow-ups are paused after a stop; they run after your next message.")
        await self._run_deferred()

    async def _sync_queue(self) -> None:
        if not self.sid:
            return
        try:
            res = await self.call(self.client.get, "/query/queue", thread_id=self.sid)
        except (ApiError, ConnectError):
            return
        items = (res or {}).get("queue") or []
        self.pending = [p for p in self.pending if p.kind == "steer"] + [
            PendingInput("queue", str(i.get("message") or ""), str(i.get("client_request_id") or "")) for i in items]

    async def _sync_held(self) -> None:
        """Approvals waiting from earlier work (held in autonomous mode, or from a restart)."""
        if not self.sid:
            return
        try:
            items = await self.call(self.client.approvals, self.sid)
        except (ApiError, ConnectError):
            return
        self.held = sum(1 for a in items if a.get("recovered"))

    async def _run_queued(self) -> None:
        if self.running or not self.sid:
            return
        chat = self._chat_here()
        try:
            claimed = await self.call(self.client.request, "POST", "/query/queue/claim", None, {"thread_id": self.sid})
        except (ApiError, ConnectError):
            return
        item = (claimed or {}).get("item")
        if not (claimed or {}).get("claimed") or not item:
            return
        ref = str(item.get("client_request_id") or "")
        self.pending = [p for p in self.pending if p.ref != ref]
        await self.send(str(item.get("message") or ""), request_id=ref if re.match(r"^[A-Za-z0-9._:-]{8,128}$", ref) else "",
                        queued=True, chat=chat)

    async def _run_deferred(self) -> None:
        while self.deferred and not self.running:
            text = self.deferred.pop(0)
            before = self._chat
            await self._run_command(text)
            if self._chat is not before:        # /new: what was typed after it is for the new chat
                for out in self._unsent:
                    if out.chat is before:
                        out.chat = self._chat

    async def _steer(self, text: str, chat: Any) -> None:
        if not self.running or not chat.sid:
            self._spawn(self.send(text, chat=chat))     # not awaited: send is the caller, and it is one at a time
            return
        try:
            await self.call(self.client.steer, chat.sid, text, self.run.request_id if self.run else "")
            if chat is self._chat:
                self.pending.append(PendingInput("steer", text))
        except ApiError as exc:
            if exc.status not in {400, 409}:
                raise
            if chat is self._chat:
                await self._queue(text)
            else:
                await self._send_elsewhere(Outgoing(text, text, chat))
        self.app.invalidate()

    async def _queue(self, text: str) -> None:
        chat = self._chat_here()
        if not chat.sid:
            self._spawn(self.send(text))
            return
        res = await self.call(self.client.queue, chat.sid, text)
        if chat is self._chat:
            self.pending.append(PendingInput("queue", text, str((res or {}).get("client_request_id") or "")))
        self.app.invalidate()

    async def _pull_back(self) -> None:
        queued = [p for p in self.pending if p.kind == "queue"]
        if not queued:
            return
        last = queued[-1]
        try:
            await self.call(self.client.request, "DELETE", "/query/queue/" + last.ref, None, {"thread_id": self.sid})
        except ApiError as exc:
            self.say_notice(one_line(exc.detail, 80))
            return
        self.pending.remove(last)
        self.buffer.set_document(Document(last.text, len(last.text)))

    async def _stop(self) -> None:
        run = self.run
        if run is None:
            return
        run.stopping = True
        self.app.invalidate()
        try:
            res = await self.call(self.client.cancel, run.request_id, self.sid)
            if not res.get("cancelled"):
                self.note(f"not running anymore ({one_line(res.get('reason', ''), 80)})")
        except (ApiError, ConnectError) as exc:
            run.stopping = False
            self._report(exc)

    def _detach(self) -> None:
        run = self.run
        if run is None:
            return
        if self.follow_abandon:
            self.follow_abandon.set()
        self.run_gen += 1
        self.emit(*[b for b in run.finish("detached", self.now()) if isinstance(b, (B.MarkdownBlock, B.ThinkingLine))],
                  transcript=False)
        self.transcript.extend(b for b in run.transcript if not isinstance(b, (B.Outcome, B.RuleLine)))
        self.changes.extend(run.changes)
        self.emit(B.Note(self.caps.glyphs.handoff, f"Detached. The task keeps running on the backend · "
                                                   f"echospeak attach {self.sid[:8]} or /resume", "dim", 0))
        self.run = None
        self.drop_dialogs(lambda d: d.kind in {"approval", "question"})
        self.app.invalidate()

    # ── approvals ────────────────────────────────────────────────────
    async def _on_approval(self, evt: dict, verified: bool) -> None:
        aid = str(evt.get("id") or "")
        if not aid or aid in self.prompted:
            return
        if not verified:
            try:
                live = {str(a.get("id")): a for a in await self.call(self.client.approvals, self.sid)}
            except (ApiError, ConnectError):
                live = {}
            if aid not in live:
                return
            evt = {**evt, **live[aid]}
        self.prompted.add(aid)
        self.open_dialog(self._approval_dialog(evt))

    def _agent_label(self, evt: dict) -> str:
        if self.run:
            m = self.run.msgs.get(str(evt.get("message_id") or ""))
            if m:
                return m.name
        return self.agent_name or "Echo"

    def _approval_dialog(self, evt: dict) -> Dialog:
        g = self.caps.glyphs
        agent = self._agent_label(evt)
        is_q = evt.get("kind") == "question" or bool(evt.get("question"))
        body: list[tuple[str, str]] = []
        waiting = 1 + sum(1 for d in self.dialogs if d.kind in {"approval", "question"})
        count = f"  ·  1 of {waiting}" if waiting > 1 else ""
        full = "\n".join(B.args_text(evt.get("args"))) if evt.get("args") else ""
        if is_q:
            body.append(("class:title", one_line(evt.get("question") or evt.get("summary"), 600) + count))
            opts = question_options(evt)
            d = Dialog(title=f"{agent} is asking", options=opts, body=body, kind="question", payload=evt,
                       selected=-1, footer=f"{g.arrow_up_down} choose · enter confirm · esc to leave it for later",
                       guard=CARD_GUARD_S, full_text=full)
        else:
            args = evt.get("args") if isinstance(evt.get("args"), dict) else {}
            change = DV.parse(evt.get("file_change"))
            command = args.get("command") or args.get("cmd")
            hidden = 0
            if change is not None:
                # A file tool: the proposed change itself instead of its JSON arguments (edit-preview.md §3.3).
                body.append(("class:title", DV.ask_title(change) + count))
                body.append(("bold", DV.where(change, self.caps)))
                tail = "".join(t for t, _s in DV.counts(change, self.caps))
                note = DV.withheld_note(change)
                if note and not change.hunks:
                    body.append(("class:dim", f"Diff not shown: {note}. Approve once only if you expected it."))
                elif tail:
                    body.append(("class:dim", tail + (f" {g.sep} preview cut at {DV.FULL_ROWS} lines" if change.truncated else "")))
                if change.hunks:
                    body.append((DIFF_MARK, ""))
                full = self._change_text(change, "Proposed change") + ("\n\nArguments\n" + full if full else "")
            else:
                summary = one_line(evt.get("summary") or evt.get("tool"), 300)
                if command and one_line(command, 300)[:40] in summary:
                    # "Running `rm -rf build`" above "$ rm -rf build" says the command twice.
                    summary = "Run this command"
                body.append(("class:title", summary + count))
            if change is not None:
                pass   # the diff replaces the arguments (ctrl+g still shows them)
            elif command:
                lines = sanitize(command).splitlines()
                for line in lines[:6] or [""]:
                    body.append(("", f"$ {line}"))
                hidden = max(0, len(lines) - 6)
                if hidden:
                    body.append(("class:attention", _more_lines(hidden)))
                    full += "\n\nThe whole command\n" + "\n".join(lines)
                where = args.get("cwd") or args.get("workdir")
                if where:
                    body.append(("class:dim", f"in {_home(one_line(where, 200))}"))
            elif args:
                lines = B.args_text(args)
                for line in lines[:12]:
                    body.append(("class:dim", line))
                hidden = max(0, len(lines) - 12)
                if hidden:
                    body.append(("class:attention", _more_lines(hidden)))
            if len(str(evt.get("reason") or "").split()) > 2:   # "action tool" says nothing
                body.append(("class:dim", "Why: " + one_line(evt.get("reason"), 400)))
            if evt.get("recovered"):
                body.append(("class:dim", "Waiting from earlier work: only this exact action can be allowed, and the "
                                          "work can resume once you answer."))
            footer = f"y/n or {g.arrow_up_down} then enter · esc: tell {agent} what to do instead"
            if change is not None and change.hunks:
                footer = (f"y/n or {g.arrow_up_down} then enter {g.sep} pgup/pgdn diff {g.sep} ctrl+g full diff "
                          f"{g.sep} esc: tell {agent} instead")
            elif hidden:
                footer = f"ctrl+g to read all of it {g.sep} " + footer
            elif full:
                footer += " · ctrl+g full arguments"
            d = Dialog(title=f"{agent} needs your OK", options=approval_options(evt, agent), body=body, kind="approval",
                       payload=evt, selected=-1, escape_value="__steer__", full_text=full, footer=footer,
                       change=change, guard=CARD_GUARD_S, hidden=hidden)
        d.text_prompt = f"Tell {agent} what to do instead:" if not is_q else "Your answer:"

        async def decided(action: Action) -> None:
            await self._decide(evt, action, is_q)

        d.on_result = decided
        return d

    def _change_text(self, change: DV.Change, title: str = "") -> str:
        """A whole change as ANSI text for the pager: header, then every row the backend sent."""
        width = self.width()
        out = B.render(B.FileDiff(change, "ok", 0, full=True), width, self.caps, verbose=True)
        if title:
            out = B.render(B.Note("", title, "bold", 0), width, self.caps) + out
        return out

    async def _decide(self, evt: dict, action: Action, is_q: bool) -> None:
        aid = str(evt.get("id") or "")
        if action.kind == "cancel":
            self.note(("Left the question" if is_q else "Left the approval") + " waiting · /approvals answers it")
            self.prompted.discard(aid)
            return
        if is_q:
            answer = action.text if action.kind == "text" else action.value
            if not answer:
                return
            await self._send_decision(aid, str(answer))
            return
        value = action.value
        if value == "steer_deny":
            try:
                # Shown when the run reads it ("↳ You added: …"), from the backend's steer_applied event.
                await self.call(self.client.steer, self.sid, action.text)
            except (ApiError, ConnectError) as exc:
                self._report(exc)
            value = "deny"
        if value not in {"allow", "always", "persist", "deny"}:
            return
        await self._send_decision(aid, value)

    async def _send_decision(self, aid: str, decision: str) -> None:
        try:
            res = await self.call(self.client.decide, aid, decision)
        except ApiError as exc:
            if exc.status == 404:
                self.note("That approval was already answered elsewhere.")
                return
            self._report(exc)
            self.prompted.discard(aid)
            return
        if res.get("resume_work_id"):
            if decision == "allow":
                self._spawn(self._offer_resume(str(res["resume_work_id"])))
            else:
                self.note("Recorded. The paused work stays paused.")
        if not self.running:
            # Answered outside a followed run (e.g. /approvals): say so, the run's own stream won't.
            word = {"allow": "Allowed once", "always": "Allowed for this chat", "persist": "Always allowed",
                    "deny": "Denied"}.get(decision, f"Answered: {one_line(decision, 100)}")
            self.emit(B.Note(self.caps.glyphs.ok if decision != "deny" else self.caps.glyphs.denied, word,
                             "dim" if decision != "deny" else "bold", 2))
            await self._sync_held()

    async def _offer_resume(self, work_id: str) -> None:
        """A held or recovered approval was allowed: the paused work can continue now (POST /lean/work/{id})."""
        act = await self.ask("Resume the paused work now?", [Option("Yes, resume it now", True, "y"),
                                                             Option("Later (it stays paused)", False, "n")],
                             body=[("", f"Work {one_line(work_id, 60)} was waiting for this approval.")],
                             selected=-1, kind="confirm", footer="y/n or ↑↓ then enter · esc later")
        if not (act.kind == "choose" and act.value is True):
            self.note("The work stays paused; it resumes from the app's Activity view or the next time you allow it.")
            return
        works = (await self.call(self.client.get, "/lean/work", session_id=self.sid) or {}).get("works") or []
        row = next((w for w in works if w.get("id") == work_id), None)
        if row is None:
            self.note("That work is no longer waiting.")
            return
        self.note("Resuming the paused work… (it runs on the backend; the answer appears here when it is done)")
        slow = Client(self.client.base_url, self.client.key, timeout=1800)
        try:
            res = await self.call(slow.post, f"/lean/work/{work_id}", {"action": "resume", "revision": int(row.get("revision") or 0),
                                                                     "session_id": str(row.get("session_id") or self.sid)})
        except (ApiError, ConnectError) as exc:
            self._report(exc)
            return
        text = sanitize((res or {}).get("response") or "")
        if text.strip():
            self.emit(B.MarkdownBlock(text, bullet=True))
        ok = bool((res or {}).get("success"))
        self.note("The resumed work ended" + ("" if ok else " with an error") + "; the reply above is what it reported.",
                  "bold", self.caps.glyphs.ok if ok else self.caps.glyphs.fail)
        await self._sync_held()

    # ── slash commands ───────────────────────────────────────────────
    def _dispatch(self, text: str, record: str = "") -> None:
        name = text.split()[0].lower() if text.split() else ""
        cmd = lookup(name, self.commands)
        if cmd is None:
            self.note(f"unknown command {one_line(name, 40)} · /help lists them")
            return
        if (self.running or self._unsent or self._sending.locked()) and not cmd.live:
            self.deferred.append(text)
            self.say_notice(f"{cmd.name} runs after this turn", 3)
            return
        self._spawn(self._run_command(text))

    async def _run_command(self, text: str) -> None:
        try:
            parts = shlex.split(text)
        except ValueError:
            parts = text.split()
        name, args = parts[0].lower(), parts[1:]
        cmd = lookup(name, self.commands)
        handler = getattr(self, "cmd_" + (cmd.name[1:] if cmd else ""), None)
        if handler is None:
            self.note(f"unknown command {one_line(name, 40)}")
            return
        # A command's results should have the command beside them in the transcript.
        if cmd is None or cmd.name != "/clear":
            self.emit(B.UserLine(text))
        try:
            await handler(args)
        except (ApiError, ConnectError, LookupError) as exc:
            self._report(exc)

    async def cmd_help(self, args) -> None:
        rows = [[c.name + (" " + c.args if c.args else ""), c.desc + ("" if c.live else "")] for c in self.commands]
        self.emit(B.Table(rows, title="Commands"))
        self.emit(B.Table([[k, v] for k, v in KEYS_HELP], title="Keys"))
        self.emit(B.Note("", "During a task, /stop /status /usage /tasks /approvals /transcript /diff /preview /verbose /copy /help /detach /quit "
                             "run at once; other commands wait for the turn to end. Start a message with // to send a "
                             "literal slash.", "dim", 2))

    async def cmd_quit(self, args) -> None:
        self.app.exit()

    async def _home_project(self) -> str:
        """The trusted project this terminal works in, or "" (worked out once from the start folder)."""
        if self.home_project_id is None:
            pid = ""
            try:
                if self.start_project:
                    project = self.start_project
                    pid = await self.call(self.core.project_for_path, project, False) \
                        if (os.sep in project or Path(project).is_dir()) else project
                else:
                    found = await self.call(self.core.project_for_path, os.getcwd(), False)
                    if found:
                        body = await self.call(self.client.get, "/projects/" + found)
                        pid = found if str(body.get("trust_state") or "") == "trusted" else ""
            except (ApiError, ConnectError, LookupError):
                return ""   # unknown for now; try again next time
            self.home_project_id = str(pid or "")
        return self.home_project_id

    async def _back_to_home_project(self) -> None:
        """A new conversation starts in the terminal's own project, not the one last switched to."""
        home = await self._home_project()
        if home and home != self.core.project_id:
            self.core.project_id = home
            self.project_name = await self._project_name(home)
            self.note(f"project {self.project_name} · this folder's project, for the new session")

    def _reset_session_context(self) -> None:
        self.context = None
        self.session_tokens = {"prompt": 0, "completion": 0, "runs": 0}
        self.changes.clear()
        self._diff_cache.clear()
        self.last_answer = ""
        self.pending.clear()
        self.held = 0
        self.prompted.clear()

    async def _fresh_view(self, session: Optional[dict]) -> None:
        self._open_chat(session)
        self._reset_session_context()
        self.transcript.clear()
        self._screen_blocks.clear()
        self._screen_rows.clear()
        self._screen_rendered = 0
        self._history_top = None
        self.chips.clear()
        self.notice = ("", 0.0)
        self.buffer.reset()
        self.typed = False
        self.start_ms = self.now() * 1000
        await self._refresh_model()
        self.welcome, self.welcome_t0 = self._banner(), None
        self.pet.leave()
        self._forget_plan()
        self.app.invalidate()

    async def cmd_clear(self, args) -> None:
        if self._resetting:
            return
        self._resetting = True
        try:
            home = await self._home_project()
            session = await self.call(self.core.create_session, "New Session", project_id=home)
            self.core.project_id = home
            self.project_name = await self._project_name(home)
            await self._fresh_view(session)
        finally:
            self._resetting = False

    async def cmd_new(self, args) -> None:
        if "--agent" in args and args.index("--agent") + 1 < len(args):
            await self._set_agent(args[args.index("--agent") + 1], announce=False)
        if self.running:                        # from the session list: the run goes on in the chat you leave
            self._detach()
            self.pending.clear()
        self._open_chat(None)
        self.context = None
        await self._back_to_home_project()
        who = self.agent_name
        self.emit(B.RuleLine(f"New session with {who}" if self.core.agent_id else "New session"))
        self.app.invalidate()

    async def cmd_verbose(self, args) -> None:
        self.verbose = not self.verbose
        if self.run:
            self.run.verbose = self.verbose
        self.note(f"verbose {'on: full tool output and thinking' if self.verbose else 'off'}")

    async def _read_aloud_on(self) -> bool:
        if getattr(self, "_read_aloud", None) is None:
            try:
                settings = (await self.call(self.client.get, "/settings") or {}).get("settings") or {}
                self._read_aloud = bool(settings.get("voice_read_aloud"))
            except Exception:
                self._read_aloud = False
        return bool(self._read_aloud)

    async def _speak(self, text: str) -> None:
        """Echo's reply, spoken through the backend's shared speaker (it never talks over Echo Companion)."""
        try:
            result = await self.call(self.client.post, "/media-runtime/voice/speak",
                                     {"text": text[:6000], "channel": "echo", "source": "echo"})
            if (result or {}).get("status") not in {"queued", "skipped"}:
                self.note("couldn't read that aloud · check /voice and Settings › Voice (the app's Voice page has the same switch)")
        except Exception as exc:
            self.note(f"couldn't read that aloud: {one_line(str(exc), 120)}")

    def _effort_line(self) -> str:
        effort = control.option_label("chat_reasoning_effort", control.chat_effort(self.settings))
        return effort if self.settings.get("chat_thinking_enabled", True) else f"{effort} · thinking off"

    async def cmd_effort(self, args) -> None:
        """How hard the model thinks: the same saved setting the app's composer uses, for every chat."""
        values = [o["value"] for o in control.schema_options("chat_reasoning_effort")]
        word = (" ".join(args) if isinstance(args, (list, tuple)) else str(args or "")).strip().lower()
        if word.startswith("thinking") and isinstance(args, (list, tuple)) and len(args) > 1 and args[1].lower() in {"on", "off"}:
            await self.call(control.put_setting, self.client, "chat_thinking_enabled", args[1].lower() == "on")
            await self._load_settings()
            self.note(f"thinking {args[1].lower()}")
            return
        if not word:
            await self._load_settings()
            current = control.chat_effort(self.settings)
            opts = [Option(o["label"], o["value"], hint=(o.get("hint") or "") + (" · current" if o["value"] == current else ""))
                    for o in control.schema_options("chat_reasoning_effort")]
            action = await self.ask(control.setting_label("chat_reasoning_effort"), opts,
                                    body=[("class:dim", control._row("chat_reasoning_effort").get("help", ""))],
                                    selected=values.index(current) if current in values else 0)
            if action.kind != "choose":
                return
            word = action.value
        word = word.replace(" ", "_").replace("-", "_")
        if word == "xhigh":
            word = "extra_high"
        if word not in values:
            raise LookupError("effort: " + ", ".join(values) + " · /effort thinking on|off")
        await self.call(control.put_setting, self.client, "chat_reasoning_effort", word)
        await self._load_settings()
        self.note(f"reasoning effort: {control.option_label('chat_reasoning_effort', word)} · every chat, the app too",
                  "bold", self.caps.glyphs.ok)

    async def cmd_voice(self, args) -> None:
        word = (args[0] if isinstance(args, (list, tuple)) and args else args if isinstance(args, str) else "").strip().lower()
        if word in {"on", "off"}:
            self._read_aloud = word == "on"
            try:
                await self.call(self.client.request, "PUT", "/settings", {"voice_read_aloud": self._read_aloud})
            except Exception as exc:
                self.note(f"couldn't save that: {one_line(str(exc), 120)}")
                return
            self.note("Echo reads replies aloud" if self._read_aloud else "replies stay silent")
        elif word == "say":
            if not self.last_answer:
                self.note("nothing to read yet")
                return
            await self._speak(self.last_answer)
        elif word == "stop":
            try:
                await self.call(self.client.post, "/media-runtime/voice/speak/cancel", {"channel": "echo"})
            except Exception:
                pass
            self.note("stopped speaking")
        else:
            on = await self._read_aloud_on()
            self.note(f"read aloud is {'on' if on else 'off'} · /voice on|off · /voice say (last reply) · /voice stop")

    async def cmd_copy(self, args) -> None:
        text = self.last_answer
        if not text:
            self.note("nothing to copy yet")
            return
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        self.app.output.write_raw(f"\x1b]52;c;{payload}\x07")
        self.app.output.flush()
        self.note(f"copied the last answer ({len(text):,} chars) · in tmux this needs `set -g set-clipboard on`")

    async def cmd_transcript(self, args) -> None:
        await self._pager()

    # ── /diff and /preview (edit-preview.md §3.4, §3.5) ──────────────
    def _session_changes(self) -> list[DV.Change]:
        return list(self.changes) + (list(self.run.changes) if self.run else [])

    async def cmd_diff(self, args) -> None:
        want = (args[0].lower() if args else "")
        root = await self.call(self._git_root) if want != "session" else ""
        if want == "git" and not root:
            self.note("not a git repository here · /diff session shows this session's edits")
            return
        if root:
            text = await self.call(git_diff_text, root, self.width())
            if text.strip():
                await self._page_text(text, end=False)
                return
            if want == "git":
                self.note(f"no uncommitted changes in {_home(root)}")
                return
        text = await self._session_diff_text()
        if not text:
            self.note("no file changes in this session yet" + (f" (and none uncommitted in {_home(root)})" if root else ""))
            return
        await self._page_text(text, end=False)

    def _git_root(self) -> str:
        for base in (self.project_root, os.getcwd()):
            if base and Path(base).is_dir():
                root = git_toplevel(base)
                if root:
                    return root
        return ""

    async def _session_diff_text(self) -> str:
        """This session's recorded changes: from the run journal when it answers, else what this terminal saw."""
        from .preview import Model, collect

        model: Optional[Model] = None
        if self.sid:
            try:
                model = await self.call(collect, self.client, self.sid)
            except (ApiError, ConnectError):
                model = None
        changes = [e.change for e in sorted(model.entries, key=lambda e: e.order) if e.status == "applied"] if model else []
        if self.run:
            have = {x.change_id for x in changes}
            changes += [c for c in self.run.changes if c.change_id not in have]
        if not changes:
            changes = self._session_changes()
        if not changes:
            return ""
        return session_diff_text(changes, self.width(), self.caps)

    async def cmd_preview(self, args) -> None:
        if not self.env.get("TMUX") or not shutil.which("tmux"):
            self.note("/preview opens a live diff pane beside this one inside tmux; showing /diff in the pager instead")
            await self.cmd_diff([])
            return
        if self.preview_pane and await self.call(tmux_pane_alive, self.preview_pane):
            await self.call(tmux, "kill-pane", "-t", self.preview_pane)
            self.preview_pane = ""
            self.note("preview pane closed")
            return
        if not self.sid:
            # Opening the preview first is natural; start the session now so the pane has one to follow.
            await self.call(self.core.ensure_session, "New session")
            await self._refresh_title()
        here = self.env.get("TMUX_PANE", "")
        width = await self.call(tmux_pane_width, here)
        if width and width < PREVIEW_MIN_COLS:
            self.note(f"Widen to {PREVIEW_MIN_COLS} columns for the preview pane (this one has {width}), or use /diff")
            return
        command, env = preview_command(self.sid, self.endpoint, self.client, self.env)
        try:
            pane = await self.call(tmux_split, here, command, env)
        except (OSError, subprocess.SubprocessError) as exc:
            self.note(f"tmux could not open the pane ({one_line(exc, 120)}) · /diff shows the changes in the pager")
            return
        self.preview_pane = pane
        self.note("preview pane open on the right · it follows this session's edits · /preview again closes it")

    async def cmd_stop(self, args) -> None:
        if self.running:
            await self._stop()
            return
        if self._take_back():
            return
        if self.sid:
            runs = [r for r in await self.call(self.client.runs, self.sid) if r.get("status") == "running"]
            if runs:
                res = await self.call(self.client.cancel, runs[0]["id"], self.sid)
                self.note("stopping…" if res.get("cancelled") else "nothing to stop")
                return
        self.note("nothing is running in this session")

    async def cmd_detach(self, args) -> None:
        if self.running:
            self._detach()
        else:
            self.note("nothing to detach from")

    async def cmd_status(self, args) -> None:
        c = self.client
        health = await self.call(c.health)
        rows = [["backend", f"{c.base_url} · v{one_line(health.get('version'), 20)} · found via {self.endpoint.source}"]]
        if self.data_dir:
            rows.append(["data", _home(self.data_dir)])
        rows.append(["model", self._model_line()])
        rows.append(["agent", f"{self.agent_name} · {self.agent_title}" if self.agent_title else self.agent_name])
        rows.append(["session", f"{self.sid[:8]} · {self._title()}" if self.sid else "new (starts with your next message)"])
        rows.append(["project", self.project_name or "none"])
        persona = next((a for a in self.agents if a.get("id") == (self.core.agent_id or "echo")), {})
        toolsets = persona.get("toolsets")
        if isinstance(toolsets, list) and toolsets:
            rows.append(["configured toolsets", ", ".join(one_line(t, 32) for t in toolsets)])
        rows.append(["approvals", control.APPROVAL_MODES.get(self.approval_mode, self.approval_mode)])
        try:
            terminal = await self.call(c.get, "/lean/terminal") or {}
            if terminal.get("resolved") in {"host", "docker", "bwrap"}:
                rows.append(["where commands run", control.where_commands_run(terminal)])
        except (ApiError, ConnectError):
            pass
        mode = str(self.settings.get("assistant_mode") or "")
        if mode:
            rows.append(["assistant", mode])
        try:
            stop = await self.call(c.get, "/lean/stop-status") or {}
            if stop.get("paused"):
                rows.append(["STOPPED", one_line(stop.get("reason"), 80)])
        except ApiError:
            pass
        waiting = await self.call(c.approvals)
        rows.append(["waiting", f"{len(waiting)} approval(s)" + (" · /approvals" if waiting else "")])
        if self.running:
            rows.append(["running", f"this session · {self.run.request_id}"])
        self.emit(B.Table(rows, title="Status"))

    async def cmd_tasks(self, args) -> None:
        """The agent's whole checklist, with notes and what was dropped (SPEC 3.9)."""
        snap = self.run.tasks if self.run is not None and self.run.tasks else self.last_tasks
        if snap is None and self.sid:
            snap = TK.accept(None, await self.call(self.client.get, "/lean/task-list", thread_id=self.sid))
        if not snap:
            self.note("No checklist in this session.")
            return
        for line in TK.full_lines(snap, self.caps.glyphs):
            self.note(line)

    async def cmd_usage(self, args) -> None:
        t = self.session_tokens
        rows = [["this terminal", f"{t['runs']} run(s) · {M.fmt_tokens(t['prompt'])} prompt · "
                                  f"{M.fmt_tokens(t['completion'])} completion tokens"]]
        if self.context:
            prompt, limit = self.context
            rows.append(["context", f"{round(100 * prompt / limit)}% used ({M.fmt_tokens(prompt)} of {M.fmt_tokens(limit)}) · "
                                    f"{100 - round(100 * prompt / limit)}% left"])
        else:
            rows.append(["context", "not measured yet in this session"])
        self.emit(B.Table(rows, title="Usage"))

    async def cmd_companion(self, args) -> None:
        action = args[0].lower() if args else "status"
        if len(args) > 1 or action not in {"status", "show", "hide", "on", "off"}:
            self.note("Use /companion show, hide, on, off or status.")
            return
        if action == "status":
            status = await self.call(self.client.get, "/companion/presentation")
            self.note(f"Companion: {status['visibility']}")
        else:
            await self.call(self.client.post, f"/companion/presentation/{action}", {})
            self.note(f"Companion {action} requested · /companion status checks the window")

    async def cmd_sessions(self, args) -> None:
        self.open_sessions()

    async def cmd_resume(self, args) -> None:
        if args:
            session = await self.call(self.core.find_session, args[0])
            await self._switch(session)
            return
        self.open_sessions()

    async def cmd_agents(self, args) -> None:
        await self._load_agents()
        opts = [Option("Echo", "-", hint="Personal agent · the default")]
        for a in self.agents:
            if a.get("id") in {"echo"}:
                continue
            model = a.get("model") or {}
            m = "/".join(x for x in (model.get("provider"), model.get("model_id")) if x) or "session model"
            opts.append(Option(one_line(a.get("name"), 30), str(a.get("id")), hint=f"{one_line(a.get('title'), 30)} · {m}"))
        current = next((i for i, o in enumerate(opts) if o.value == (self.core.agent_id or "-")), 0)
        action = await self.ask("Agents · talk to one", opts, selected=current,
                                footer=f"{self.caps.glyphs.arrow_up_down} choose · enter to talk to it · esc cancel")
        if action.kind == "choose":
            await self._set_agent(action.value)

    async def cmd_agent(self, args) -> None:
        if not args:
            self.note(f"talking to {self.agent_name}" + (f" · {self.agent_title}" if self.agent_title else "")
                      + " · /agents to choose")
            return
        await self._set_agent(args[0])

    async def _set_agent(self, ref: str, announce: bool = True) -> None:
        await self._load_agents()
        ref_l = ref.lower().lstrip("@")
        if ref_l in {"-", "none", "echo", "chat", "default"}:
            changed = bool(self.core.agent_id)
            self.core.agent_id = ""
            self.agent_name, self.agent_title = "Echo", "Personal agent"
            if changed and (self.core.session or {}).get("environment") == "agents":
                self._open_chat(None)
            self._sync_default_identity()
            if announce:
                self.note(f"talking to {self.agent_name}" + (" · your next message starts a new session" if changed and not self.sid else ""))
            self.app.invalidate()
            return
        hit = next((a for a in self.agents if str(a.get("id")).lower() == ref_l or str(a.get("name")).lower() == ref_l), None)
        if hit is None:
            names = ", ".join(one_line(a.get("name"), 20) for a in self.agents)
            raise LookupError(f"no agent named {ref!r} (agents: {names})")
        self.core.agent_id = str(hit.get("id"))
        self.agent_name = one_line(hit.get("name"), 30)
        self.agent_title = one_line(hit.get("title"), 30)
        # An agent answers in its own direct session, as the app's Agents view does.
        self._open_chat(None)
        self.context = None
        if announce:
            self.emit(B.AgentHeader(self.core.agent_id, self.agent_name, self.agent_title))
            self.note(f"Your next message starts a direct session with {self.agent_name} · /agent - for Echo")
        self.app.invalidate()

    async def cmd_project(self, args) -> None:
        if args and args[0] == "-":
            if self.sid:
                await self.call(self.client.request, "POST", "/projects/deactivate", None, {"thread_id": self.sid})
            self.core.project_id, self.project_name = "", ""
            self.home_project_id = ""
            self.note("project detached from this session")
            self.app.invalidate()
            return
        ref = args[0] if args else os.getcwd()
        path = Path(ref).expanduser()
        if not (os.sep in ref or ref.startswith((".", "~")) or path.is_dir()):
            project = await self.call(self.client.get, "/projects/" + ref)
            await self._activate_project(project)
            return
        target = str(path.resolve())
        existing = await self.call(self.core.project_for_path, target, False)
        if existing:
            project = await self.call(self.client.get, "/projects/" + existing)
            await self._activate_project(project)
            return
        body = [("", _home(target)),
                ("class:dim", "Echo will be able to read, edit and run commands in this folder, still within your "
                              "permission switches and approvals. Only attach folders you trust.")]
        action = await self.ask("Trust this folder?", [Option("No, cancel", False, "n"), Option("Yes, I trust this folder", True, "y")],
                                body=body, attention=True, selected=-1, kind="confirm",
                                footer="y/n or ↑↓ then enter · esc cancel")
        if action.kind != "choose" or action.value is not True:
            self.note("not attached")
            return
        await self.call(control.forget_folder_decline, target, self.env)
        project = await self.call(self.client.post, "/projects/attach-folder",
                                  {"path": target, "trust_state": "trusted", "session_id": self.sid})
        await self._activate_project(project, activated=bool(self.sid))

    async def _activate_project(self, project: dict, activated: bool = False) -> None:
        pid = str(project.get("id") or "")
        if self.sid and not activated:
            await self.call(self.client.request, "POST", f"/projects/{pid}/activate", None, {"thread_id": self.sid})
        self.core.project_id = pid
        self.home_project_id = pid
        self.project_name = one_line(project.get("name") or "", 40)
        self.project_root = str(project.get("workspace_root") or "")
        trust = str(project.get("trust_state") or "")
        extra = "" if trust == "trusted" else " · untrusted: Echo can't edit or run anything there"
        self.note(f"project {self.project_name} ({_home(one_line(project.get('workspace_root'), 120))}){extra}"
                  + ("" if self.sid else " · applies from your next message"))
        self.app.invalidate()

    async def cmd_context(self, args) -> None:
        """Choose the context window; it is saved for the app too and served from the next message."""
        info = await self.call(control.context_windows, self.client)
        rows = info.get("choices") or []
        if not rows:
            raise LookupError(str(info.get("note") or "this provider sets its own context window"))
        configured, served = int(info.get("configured") or 0), int(info.get("served") or 0)

        def k(n: int) -> str:
            return f"{n // 1024}K"
        if args:
            want = str(args[0]).lower().removesuffix("k").removesuffix("tokens").strip()
            match = next((r for r in rows if str(r["tokens"] // 1024) == want or str(r["tokens"]) == want), None)
            if match is None:
                raise LookupError("choose one of: " + ", ".join(r["label"] for r in rows))
            tokens = int(match["tokens"])
        else:
            opts = [Option(r["label"], int(r["tokens"]),
                           hint=r["note"] + (" (current)" if r["tokens"] == configured else "")
                           + (" · default" if r.get("default") and r["tokens"] != configured else "")) for r in rows]
            state = str(info.get("state") or "")
            loaded = ", ".join(f"{k(int(r.get('context') or 0))}" for r in info.get("loaded") or [] if r.get("context"))
            now = (f"Set to {k(configured)}" if configured else "Not set") + {
                "served": f"; the model is serving {k(served)}.",
                "different": f"; but the model is serving {k(served)}.",
                "switching": f"; {loaded or 'another size'} is loaded now, and {k(configured)} loads with your next message.",
            }.get(state, "; the model isn't loaded right now.")
            share = next((r.get("gpu_share") for r in info.get("loaded") or [] if r.get("gpu_share") is not None), None)
            if share is not None and share < 0.95:
                # Measured: qwen3.5:9b on an 8 GB GPU is 83% on the GPU at 16K, 79% at 32K, 70% at 64K, 57% at 128K.
                now += f" {round(share * 100)}% of it is on the GPU; the rest runs on the CPU, which is slower."
            sel = next((i for i, r in enumerate(rows) if r["tokens"] == configured), 0)
            action = await self.ask(f"Context window for {info.get('model') or 'the model'}", opts,
                                    body=[("class:dim", now + " Larger windows keep more of a long task in view and use "
                                                        "more memory.")], selected=sel)
            if action.kind != "choose":
                return
            tokens = int(action.value)
        if info.get("preset"):
            # Qwen4 / Bonsai: the window is the preset's; the backend rewrites it (with a backup) and restarts the
            # model's service.
            if tokens == configured:
                self.note(f"context window is already {k(tokens)}")
                return
            self.note(f"setting {k(tokens)}: rewriting the preset and restarting the model's service…", "dim")
            result = await self.call(control.set_preset_window, self.client, tokens)
            await self._load_settings()
            self.note(f"context window {k(tokens)} · the model loads at that size with your next message "
                      f"(previous preset kept as {_home(str(result.get('backup') or ''))})", "bold", self.caps.glyphs.ok)
            return
        await self.call(control.save_context_length, self.client, tokens)
        await self._load_settings()
        self.note(f"context window {k(tokens)} · served from your next message (EchoSpeak checks what the model "
                  f"really gets and shows it under /context)", "bold", self.caps.glyphs.ok)

    async def cmd_mode(self, args) -> None:
        current = str(self.settings.get("assistant_mode") or "unified")
        if args:
            choice = args[0].lower()
            if choice not in control.ASSISTANT_MODES:
                raise LookupError("modes: unified, environments")
        else:
            opts = [Option(v, k, hint=control.setting_label("assistant_mode") + (" (current)" if k == current else ""))
                    for k, v in control.ASSISTANT_MODES.items()]
            action = await self.ask("Assistant mode (global: the app uses it too)", opts,
                                    selected=list(control.ASSISTANT_MODES).index(current) if current in control.ASSISTANT_MODES else 0)
            if action.kind != "choose":
                return
            choice = action.value
        if choice == current:
            self.note(f"assistant mode is already {choice}")
            return
        await self.call(control.put_setting, self.client, "assistant_mode", choice)
        await self._load_settings()
        self.note(f"assistant mode: {control.option_label('assistant_mode', choice)}")

    # ── settings and permissions (cli-design.md §10) ──────────────────
    async def cmd_settings(self, args) -> None:
        """One place for what the app's Settings changes most: each section opens, and Esc comes back here."""
        selected = 0
        while True:
            await self._load_settings()
            await self._load_agents()
            s = self.settings
            allowed = sum(1 for k, _l, _d in control.PERMISSIONS if control.switch_state(s, k) == "on")
            model = self.model or control.current_model(s)[1] or "not chosen"
            privacy = str(s.get("privacy_mode") or "standard")
            search = str(s.get("web_search_provider") or "auto")
            mode = str(s.get("assistant_mode") or "unified")
            sections = [
                ("permissions", "Permissions", f"{control.mode_name(self.approval_mode)} · {allowed} of "
                                               f"{len(control.PERMISSIONS)} switches on"),
                ("agents", "Agents and their tools", "what " + (", ".join(one_line(x.get("name"), 20) for x in self.agents
                                                                   if x.get("name")) or "each agent") + " may use"),
                ("model", "Model", model),
                ("privacy", "Privacy", control.option_label("privacy_mode", privacy)),
                ("effort", control.setting_label("chat_reasoning_effort"), self._effort_line()),
                ("voice", control.setting_label("voice_read_aloud"), "on" if s.get("voice_read_aloud") else "off"),
                ("search", control.setting_label("web_search_provider"), control.option_label("web_search_provider", search)),
                ("mode", control.setting_label("assistant_mode"), control.option_label("assistant_mode", mode)),
            ]
            opts = [Option(label, sid, hint=hint) for sid, label, hint in sections]
            action = await self.ask("Settings", opts, selected=selected,
                                    body=[("class:dim", "Global: the desktop app and every agent use these.")],
                                    footer=f"{self.caps.glyphs.arrow_up_down} choose · enter open · esc close")
            if action.kind != "choose":
                return
            selected = next(i for i, (sid, _l, _h) in enumerate(sections) if sid == action.value)
            if action.value == "permissions":
                await self.cmd_permissions([])
            elif action.value == "agents":
                await self.cmd_tools([])
            elif action.value == "model":
                await self.cmd_model([])
            elif action.value == "privacy":
                await self._pick_setting("privacy_mode", "Privacy", privacy)
            elif action.value == "effort":
                await self.cmd_effort([])
            elif action.value == "voice":
                await self.cmd_voice(["off" if s.get("voice_read_aloud") else "on"])
            elif action.value == "search":
                await self._pick_setting("web_search_provider", control.setting_label("web_search_provider"), search)
            elif action.value == "mode":
                await self.cmd_mode([])

    async def _pick_setting(self, key: str, title: str, current: str) -> None:
        """Pick one option of a select setting; the words are the shared list's, the same as the app shows."""
        choices = control.schema_options(key)
        names = [o["value"] for o in choices]
        opts = [Option(o["label"], o["value"], hint=(o.get("description") or "") + (" · current" if o["value"] == current else ""))
                for o in choices]
        action = await self.ask(title, opts, selected=names.index(current) if current in names else 0,
                                footer=f"{self.caps.glyphs.arrow_up_down} choose · enter use it · esc back")
        if action.kind != "choose" or action.value == current:
            return
        await self.call(control.put_setting, self.client, key, action.value)
        await self._load_settings()
        self.note(f"{title.lower()}: {control.option_label(key, action.value)}", "bold", self.caps.glyphs.ok)

    def _switch_row(self, key: str, label: str, desc: str) -> Option:
        state = control.switch_state(self.settings, key)
        mark = {"on": "[on] ", "off": "[off]", "blocked": "[on] "}[state]
        hint = desc if state != "blocked" else f"blocked: {control.switch_label(control.MASTER)} is off"
        return Option(f"{mark} {label}", ("switch", key), hint=hint,
                      style="attention" if state == "blocked" else "" if state == "on" else "dim")

    async def cmd_permissions(self, args) -> None:
        """The approval mode and the action switches. The list stays open, so several can change in a row.

        ``/permissions <mode>`` sets the approval mode; ``/permissions <switch> on|off`` a switch ("files", "terminal").
        """
        if args and args[0].lower() in control.APPROVAL_MODES and len(args) == 1:
            await self._set_approval_mode(args[0].lower(), confirm=True)
            return
        if args:
            key = control.switch_key(" ".join(a for a in args if a.lower() not in {"on", "off"}))
            want = {"on": True, "off": False}.get(args[-1].lower())
            if key is None or want is None:
                raise LookupError("usage: /permissions [smart|autonomous|always|never] · "
                                  "/permissions <files|terminal|actions|apps|browser|desktop|email|self> on|off")
            await self._load_settings()
            await self._change_switch(key, want)
            return
        selected = 0
        while True:
            await self._load_settings()
            opts = [Option(f"{control.setting_label('lean_approval_mode')}: {control.mode_name(self.approval_mode)}", ("mode", None),
                           hint=control.APPROVAL_MODES.get(self.approval_mode, ""))]
            opts += [self._switch_row(key, label, desc) for key, label, desc in control.PERMISSIONS]
            action = await self.ask("Permissions", opts, selected=selected,
                                    body=[("class:dim", "Global: the desktop app and every agent use these. "
                                                        "Agents still ask before risky actions.")],
                                    footer=f"{self.caps.glyphs.arrow_up_down} choose · enter to change (asks first) · "
                                           "esc back")
            if action.kind != "choose":
                return
            kind, key = action.value
            selected = next(i for i, o in enumerate(opts) if o.value == action.value)
            if kind == "mode":
                modes = list(control.APPROVAL_MODES)
                mopts = [Option(control.mode_name(m), m, hint=control.APPROVAL_MODES[m].split(": ", 1)[-1]) for m in modes]
                act = await self.ask(control.setting_label("lean_approval_mode"), mopts, body=[("class:dim", control.APPROVAL_LIMITS)],
                                     selected=modes.index(self.approval_mode) if self.approval_mode in modes else 0)
                if act.kind == "choose":
                    await self._set_approval_mode(act.value, confirm=True)
                continue
            await self._change_switch(key, control.switch_state(self.settings, key) == "off" or
                                      (control.switch_state(self.settings, key) == "blocked"))

    async def _change_switch(self, key: str, on: bool) -> None:
        """Turn a switch on (with the master switch it needs, after asking) or off (at once: turning off is safe)."""
        label = control.switch_label(key)
        desc = next((d for k, _l, d in control.PERMISSIONS if k == key), "")
        if not on:
            if not self.settings.get(key):
                self.note(f"{label} is already off")
                return
            await self.call(control.put_setting_many, self.client, {key: False})
            await self._load_settings()
            extra = " · every action on this computer is off now" if key == control.MASTER else ""
            self.note(f"{label}: off{extra}", "bold")
            return
        plan = control.enable_plan(self.settings, key)
        if not plan:
            self.note(f"{label} is already on")
            return
        body = [("", f"{label}: {desc.rstrip('.')}.")]
        if len(plan) > 1:
            body.append(("", f"It needs {control.switch_label(control.MASTER)}, which is off, so both will be turned on."))
        body.append(("class:dim", "Global: the desktop app and every agent use it. Agents still ask before risky actions."))
        act = await self.ask(f"Turn on {label}?", [Option("No, keep it off", False, "n"), Option("Yes, turn it on", True, "y")],
                             body=body, attention=True, selected=-1, kind="confirm",
                             footer="y/n or ↑↓ then enter · esc cancel")
        if not (act.kind == "choose" and act.value is True):
            self.note("unchanged")
            return
        await self.call(control.put_setting_many, self.client, {k: True for k in plan})
        await self._load_settings()
        self.note(" · ".join(f"{control.switch_label(k)}: on" for k in plan), "bold", self.caps.glyphs.ok)

    async def cmd_tools(self, args) -> None:
        """What an agent may use: its tool groups, toggled one at a time (PATCH /lean/agents/{id})."""
        await self._load_agents()
        agents = [a for a in self.agents if a.get("id")]
        if not agents:
            raise LookupError("no agents to configure")
        if args:
            ref = " ".join(args).lower().lstrip("@")
            agent = next((a for a in agents if str(a.get("id")).lower() == ref or str(a.get("name")).lower() == ref), None)
            if agent is None:
                raise LookupError(f"no agent named {' '.join(args)!r} (agents: "
                                  f"{', '.join(one_line(a.get('name'), 20) for a in agents)})")
            await self._agent_tools(str(agent["id"]))
            return
        selected = 0
        while True:
            await self._load_agents()
            agents = [a for a in self.agents if a.get("id")]
            opts = [Option(one_line(a.get("name"), 30), str(a.get("id")),
                           hint=f"{one_line(a.get('title'), 30)} · "
                                + ", ".join(control.TOOLSET_INFO.get(t, t).split(" and ")[0].split(",")[0]
                                            for t in a.get("toolsets") or []))
                    for a in agents]
            action = await self.ask("Agents and their tools", opts, selected=selected,
                                    footer=f"{self.caps.glyphs.arrow_up_down} choose · enter to change its tools · esc back")
            if action.kind != "choose":
                return
            selected = next(i for i, o in enumerate(opts) if o.value == action.value)
            await self._agent_tools(action.value)

    async def _agent_tools(self, agent_id: str) -> None:
        selected = 0
        while True:
            await self._load_agents()
            await self._load_settings()
            agent = next((a for a in self.agents if str(a.get("id")) == agent_id), None)
            if agent is None:
                return
            try:
                available = [str(t.get("id")) for t in (await self.call(self.client.get, "/lean/toolsets") or {})
                             .get("toolsets") or [] if t.get("id")]
            except ApiError:
                available = list(control.TOOLSET_ORDER)
            have = [str(t) for t in agent.get("toolsets") or []]
            rows = control.toolset_rows(have, available, self.settings)
            opts = [Option(f"{'[on] ' if r['on'] else '[off]'} {r['label']}", r["id"],
                           hint=(f"also needs: {r['needs']}" if r["needs"] and r["on"] else ""),
                           style="" if r["on"] else "dim") for r in rows]
            name = one_line(agent.get("name"), 30)
            action = await self.ask(f"{name}'s tools", opts, selected=selected,
                                    body=[("class:dim", f"What {name} may use. The global switches in /permissions still "
                                                        "apply to every agent.")],
                                    footer=f"{self.caps.glyphs.arrow_up_down} choose · enter to turn on or off · esc back")
            if action.kind != "choose":
                return
            tid = action.value
            selected = next(i for i, o in enumerate(opts) if o.value == tid)
            turning_on = tid not in have
            label = control.TOOLSET_INFO.get(tid, tid)
            if turning_on and tid in control.TOOLSET_POWERFUL:
                needs = next((r["needs"] for r in rows if r["id"] == tid), "")
                body = [("", f"{name} could use: {label}.")]
                if needs:
                    body.append(("", f"It also needs {needs} in /permissions before anything runs."))
                body.append(("class:dim", f"{name} still asks before risky actions."))
                act = await self.ask(f"Let {name} use {label.lower()}?",
                                     [Option("No", False, "n"), Option("Yes", True, "y")],
                                     body=body, attention=True, selected=-1, kind="confirm",
                                     footer="y/n or ↑↓ then enter · esc cancel")
                if not (act.kind == "choose" and act.value is True):
                    continue
            new = have + [tid] if turning_on else [t for t in have if t != tid]
            await self.call(self.client.request, "PATCH", f"/lean/agents/{agent_id}", {"toolsets": new})
            self.note(f"{name}: {label} {'on' if turning_on else 'off'}", "bold", self.caps.glyphs.ok)

    async def _settings_hint(self, run) -> None:
        """After a run: one line when the answer or a step says a permission blocked it and that switch is off."""
        texts = [run.final_text] + [t.summary for t in run.transcript if isinstance(t, B.ToolLine) and t.status != "ok"]
        texts += [b.text for b in run.transcript if isinstance(b, B.Note)]
        if not any(texts):
            return
        try:
            settings = await self.call(control.settings_of, self.client)
        except (ApiError, ConnectError):
            return
        hint = control.blocked_hint(texts, settings)
        if hint:
            self.emit(B.Note("!", hint, "attention", 0))   # "!" as other notes that need you; ⚙ draws as a wide emoji

    async def _set_approval_mode(self, mode: str, confirm: bool) -> None:
        if mode == self.approval_mode:
            self.note(f"approval mode is already {control.mode_name(mode)}")
            return
        if mode == "never":
            body = [("", control.APPROVAL_MODES["never"].rstrip(".") + "."),
                    ("class:dim", "Agents will act without asking you, everywhere (the app too). " + control.APPROVAL_LIMITS
                     + " Type don't ask to confirm.")]
            act = await self.ask("Turn approvals off?", [Option("Type don't ask to confirm", "never", text_entry=True),
                                                        Option("Cancel", None, "n")],
                                 body=body, attention=True, selected=0, kind="confirm", text_prompt="Type don't ask:")
            if not (act.kind == "text" and act.text.strip().lower().replace("’", "'") in {"don't ask", "dont ask"}):
                self.note("approval mode unchanged")
                return
        elif confirm:
            act = await self.ask(f"Change the approval mode to {control.mode_name(mode)}?",
                                 [Option("No", False, "n"), Option("Yes, change it", True, "y")],
                                 body=[("", control.APPROVAL_MODES[mode].rstrip(".") + "."),
                                       ("class:dim", "Global: the app uses it too.")],
                                 attention=mode != "always", selected=-1, kind="confirm",
                                 footer="y/n or ↑↓ then enter · esc cancel")
            if not (act.kind == "choose" and act.value is True):
                self.note("approval mode unchanged")
                return
        await self.call(control.put_setting, self.client, "lean_approval_mode", mode)
        await self._load_settings()
        self.say_notice(f"approval mode: {control.mode_name(self.approval_mode)}", 2.5)

    async def _cycle_mode(self) -> None:
        try:
            await self._load_settings()    # step from what is saved now, not from the copy the last poll left
        except (ApiError, ConnectError):
            pass
        mode = control.next_approval_mode(self.approval_mode)
        try:
            await self.call(control.put_setting, self.client, "lean_approval_mode", mode)
        except (ApiError, ConnectError) as exc:
            self._report(exc)
            return
        await self._load_settings()
        self.say_notice(f"approval mode: {control.APPROVAL_MODES.get(self.approval_mode, self.approval_mode).split(':')[0]}", 2.0)

    async def cmd_approvals(self, args) -> None:
        items = await self.call(self.client.approvals, self.sid) if self.sid else await self.call(self.client.approvals)
        if not items and self.sid:
            items = await self.call(self.client.approvals)
        if not items:
            self.note("no approvals waiting")
            return
        for item in items:
            self.prompted.discard(str(item.get("id")))
            await self._on_approval(item, verified=True)

    async def cmd_settle(self, args) -> None:
        works = await self.call(control.unsettled, self.client, self.sid)
        if not works:
            self.note("nothing is waiting for you to check")
        for work in works:
            body = [("", one_line(work.get("unclear") or work.get("objective") or "An earlier action", 300))]
            if self.sid and work.get("session_id") != self.sid:
                body.append(("class:dim", "from another chat"))
            body.append(("class:dim", "Its outcome is unknown, so later changes wait. Check it first; nothing runs again."))
            act = await self.ask("Did this work?", [Option("Yes, it worked", True, "y"), Option("No, it didn't", False, "n")],
                                 body=body, selected=-1, kind="confirm", footer="y/n or ↑↓ then enter · esc later")
            if act.kind != "choose":
                self.note("Still waiting · /settle asks again")
                return
            await self.call(control.settle, self.client, work, bool(act.value))
            self.note("Recorded. Changes can go on: tell Echo what to do next.")

    async def cmd_memory(self, args) -> None:
        query = " ".join(args).strip().lower()
        params = {"limit": 200}
        if self.sid:
            params["thread_id"] = self.sid
        res = await self.call(self.client.get, "/memory", **params)
        items = (res or {}).get("items") or []
        if query:
            words = query.split()
            items = [i for i in items if all(w in str(i.get("text") or "").lower() for w in words)]
        if not items:
            self.note("nothing remembered yet" if not query else f"nothing in memory matches {query!r}")
            return
        rows = [["type", "remembered", "when"]]
        for i in items[:25]:
            rows.append([one_line(i.get("memory_type") or i.get("scope") or "", 12), one_line(i.get("text"), 160),
                         one_line(i.get("timestamp") or "", 10)[:10]])
        title = f"Memory · {len(items)} item(s)" + (f" matching {query!r}" if query else "")
        self.emit(B.Table(rows, header=True, title=title))

    async def cmd_model(self, args) -> None:
        """One list of every connected model; choosing one uses it. Which program serves it never needs an answer."""
        args = list(args)
        only_chat = "--chat" in args
        if only_chat:
            args.remove("--chat")
        if len(args) > 2:
            raise LookupError("Use /model, or /model <name>. Add --chat to change this chat only.")
        await self._load_settings()
        self.note("looking for connected models…", "class:dim")
        models, _default = await self.call(control.connected_models, self.client)
        active = await self.call(self.client.get, "/provider", session_id=self.sid or "default")
        current = (str(active.get("provider") or ""), str(active.get("model") or ""))
        if args:
            wanted = control.find_model(models, args[-1], args[0] if len(args) == 2 else "", current[0])
            if wanted is None:
                raise LookupError(f"{args[-1]} isn't connected. Use /model to see what is.")
            await self._apply_model(wanted, only_chat)
            return
        if not models:
            self.note(control.NO_MODELS, "bold", "!")
            return
        wanted = await self._pick_model(models, current)
        if wanted is not None:
            await self._apply_model(wanted, only_chat)

    async def _pick_model(self, models, current, body=None, attention=False, kind="picker"):
        vram = await self.call(control.gpu_vram_mib)
        control.with_hints(models, vram, current)
        opts = [Option(m.name, m, hint=m.hint) for m in models]
        # A question that opens by itself highlights nothing, as approval cards do: Enter alone never picks a model.
        sel = next((i for i, m in enumerate(models) if (m.provider, m.name) == current), 0) if kind == "picker" else -1
        action = await self.ask("Choose a model", opts, body=body, selected=sel, attention=attention, kind=kind,
                                filterable=len(models) > 9,
                                footer=f"{self.caps.glyphs.arrow_up_down} choose · enter use it · esc cancel")
        return action.value if action.kind == "choose" else None

    async def _apply_model(self, model, only_chat: bool = False) -> None:
        if not model.local and not self.sid:
            raise LookupError("Start a conversation first, or change cloud defaults in Settings.")
        if only_chat and not self.sid:
            raise LookupError("There is no chat yet. Leave out --chat to use it for new chats.")
        # A cloud model costs money, so it never becomes the default from here.
        default = model.local and not only_chat
        if default:
            await self.call(control.save_default_model, self.client, model)
        if self.sid:
            res = await self.call(control.switch_session_model, self.client, self.sid, model.provider, model.name)
            if res.get("cancelled_turns"):
                self.note("the running task was stopped to switch models")
        await self._load_settings()
        await self._refresh_model()
        where = "this chat and new chats" if default and self.sid else "new chats" if default else "this chat"
        self.note(f"model: {model.name} for {where}", "bold", self.caps.glyphs.ok)

    # ── session switching ───────────────────────────────────────────
    async def _switch(self, session: dict) -> None:
        if self.running:
            self._detach()
        self._open_chat(session)
        # Off the screen before anything is waited for: a message typed from here on goes to the new one.
        self.transcript.clear()
        self._screen_blocks.clear()
        self._screen_rows.clear()
        self._screen_rendered = 0
        self.core.project_id = str(session.get("project_id") or "")
        self.project_name = await self._project_name(self.core.project_id)
        # What belonged to the conversation you left stays with it: its context meter, its token
        # count, its file changes and its queued follow-ups are not this one's.
        self._reset_session_context()
        self._history_top = None
        await self._sync_agent_from_session(session)
        await self._refresh_model()
        who = f" {self.caps.glyphs.sep} {self.agent_name}" if self.core.agent_id else ""
        where = f" {self.caps.glyphs.sep} {self.project_name}" if self.project_name else ""
        self.emit(B.RuleLine(f"Resumed {one_line(session.get('title') or '(untitled)', 60)}{who}{where}"))
        await self._restore_history()
        await self._catch_up()

    async def _sync_agent_from_session(self, session: dict) -> None:
        if session.get("environment") != "agents":
            if self.core.agent_id:
                self.core.agent_id, self.agent_name, self.agent_title = "", "Echo", "Personal agent"
            return
        try:
            rooms = (await self.call(self.client.get, "/lean/rooms") or {}).get("items") or []
        except ApiError:
            return
        room = next((r for r in rooms if r.get("thread_id") == session.get("thread_id")), None)
        if room and room.get("kind") == "direct" and room.get("agent_ids"):
            await self._load_agents()
            aid = str(room["agent_ids"][0])
            hit = next((a for a in self.agents if a.get("id") == aid), None)
            self.core.agent_id = aid
            self.agent_name = one_line((hit or {}).get("name") or aid, 30)
            self.agent_title = one_line((hit or {}).get("title") or "", 30)

    async def _restore_history(self) -> None:
        try:
            hist = (await self.call(self.client.get, "/history", thread_id=self.sid) or {}).get("history") or []
        except (ApiError, ConnectError):
            return
        messages = []
        for item in hist:
            if not isinstance(item, str):
                continue
            if item.startswith("Human: "):
                messages.append(B.UserLine(item[7:]))
            elif item.startswith("Assistant: "):
                messages.append(B.MarkdownBlock(item[11:], bullet=True))
        if messages:
            self.emit(*messages)

    async def _catch_up(self) -> None:
        if not self.sid:
            return
        runs = [r for r in await self.call(self.client.runs, self.sid) if r.get("status") == "running"]
        if runs:
            self.note(f"following the running task {one_line(runs[0]['id'], 60)}")
            self._begin_run(str(runs[0]["id"]))
            self._follow(str(runs[0]["id"]))
            return
        items = await self.call(self.client.approvals, self.sid)
        live = [i for i in items if not i.get("recovered")]
        for item in live:
            await self._on_approval(item, verified=True)
        self.held = len(items) - len(live)
        await self._sync_queue()

    async def _refresh_title(self) -> None:
        if not self.sid:
            return
        sid = self.sid
        try:
            session = await self.call(self.client.thread, sid)
        except (ApiError, ConnectError):
            return
        if self.sid == sid:                     # else another chat was opened meanwhile
            self.core.session = session
        self.app.invalidate()

    # ── backend state ────────────────────────────────────────────────
    async def _load_settings(self) -> None:
        if not self._schema_fetched:
            self._schema_fetched = True
            await self.call(control.refresh_schema, self.client)   # the backend's words; the offline copy otherwise
        data = await self.call(control.settings_answer, self.client)
        self.settings = data.get("settings") or {}
        notice = control.settings_notice(data)
        if notice and notice != self._settings_notice:   # said once, not after every change
            self.note(notice, "error", self.caps.glyphs.fail)
        self._settings_notice = notice
        mode = str(self.settings.get("lean_approval_mode") or "smart").lower()
        self.approval_mode = mode if mode in control.APPROVAL_MODES else "smart"
        self._read_aloud = bool(self.settings.get("voice_read_aloud"))
        self._sync_default_identity()
        self.app.invalidate()

    async def _load_agents(self) -> None:
        try:
            self.agents = (await self.call(self.client.get, "/lean/agents") or {}).get("items") or []
        except ApiError:
            self.agents = []

    async def _refresh_model(self) -> None:
        provider, model = control.current_model(self.settings)
        try:
            info = await self.call(self.client.get, "/provider", session_id=self.sid or "default") if self.sid else None
        except (ApiError, ConnectError):
            info = None
        if info:
            self.provider, self.model = str(info.get("provider") or ""), str(info.get("model") or "")
        else:
            self.provider, self.model = provider, model
        self._sync_default_identity()
        self.app.invalidate()

    def _sync_default_identity(self) -> None:
        if self.core.agent_id or (self.core.session or {}).get("environment") == "agents":
            return
        if self.settings.get("assistant_mode", "unified") == "environments":
            self.agent_name = one_line((self.model or "Assistant").rsplit("/", 1)[-1], 60)
            self.agent_title = "Code" if (self.core.session or {}).get("environment") == "code" else "Chat"
        else:
            self.agent_name, self.agent_title = "Echo", "Personal agent"

    def _model_line(self) -> str:
        provider, default = control.current_model(self.settings)
        text = f"{self.model or default or 'not chosen'}"
        if self.provider in control.CLOUD_PROVIDERS:
            text += " (cloud)"
        if default and self.model and default != self.model:
            text += f" · default for new chats: {default}"
        return text

    async def _project_name(self, pid: str) -> str:
        if not pid:
            return ""
        try:
            return one_line((await self.call(self.client.get, "/projects/" + pid) or {}).get("name"), 40)
        except (ApiError, ConnectError):
            return ""

    async def _probe(self) -> None:
        checks = {"agents": ("/lean/agents", {}), "projects": ("/projects", {}), "settings": ("/settings", {}),
                  "memory": ("/memory", {"limit": 1}), "models": ("/provider/models", {})}
        for name, (path, params) in checks.items():
            try:
                await self.call(self.client.get, path, **params)
                self.features.add(name)
            except (ApiError, ConnectError):
                pass
        self.commands = visible(COMMANDS, self.features)

    # ── Echo's entrance (tui/avatar.py) ──────────────────────────────
    def _welcome_lines(self) -> list[StyleAndTextTuples]:
        """The banner as it will be printed, with the face at this moment of the entrance, or blinking after it."""
        b = self.welcome
        if b is None:
            return []
        face = self._welcome_face()
        key = (face, self.width(), id(b))
        if self._welcome_cache is not None and self._welcome_cache[0] == key:
            return self._welcome_cache[1]
        b.face = face
        text = B.render(b, self.width(), self.caps).rstrip("\n")
        b.face = None
        lines = self._ansi_lines(text)
        self._welcome_cache = (key, lines)
        return lines

    def _welcome_face(self) -> tuple[str, str, str]:
        animate = self.width() >= L.NARROW and self.height() >= 14 and self.welcome_t0 is not None
        return A.terminal_face(self.caps, (self.now() - self.welcome_t0) * 1000 if animate else A.ENTRANCE_MS, live=animate)

    def _commit_welcome(self) -> None:
        if self.welcome is not None:
            self._screen_blocks.append((self.welcome, False))
            self.welcome = None

    # ── startup ──────────────────────────────────────────────────────
    def _banner(self) -> B.Banner:
        cwd = _home(os.getcwd())
        model = self.model or control.current_model(self.settings)[1] or "no model yet"
        prov = " (cloud)" if self.provider in control.CLOUD_PROVIDERS else ""
        return B.Banner(version=self.version, agent=self.agent_name, agent_title=self.agent_title, model=model + prov,
                        cwd=cwd, project=self.project_name,
                        mode_label=M.MODE_LABEL.get(self.approval_mode, self.approval_mode),
                        tagline=self._phrases()[0])

    async def _prepare(self) -> Optional[dict]:
        """Resolve the startup session and build the first viewport."""
        await self._load_settings()
        await self._probe()
        await self._load_agents()
        found = discovery.read_endpoint_file(discovery.runtime_dirs(self.env)[0] / "endpoint.json") or {}
        self.data_dir = str(found.get("data_dir") or discovery.data_dir(self.env))
        if self.start_agent:
            await self._set_agent(self.start_agent, announce=False)
        session = None
        last = None
        if self.start_resume:
            session = await self.call(self.core.find_session, self.start_resume)
        elif not self.start_new:
            # A clean start: the latest conversation in this folder's project is offered, not reopened.
            try:
                last = await self.call(self.core.default_session, os.getcwd())
            except (ApiError, ConnectError):
                last = None
            if self.start_continue:
                session, last = last, None
        if self.start_project:
            project = self.start_project
            pid = await self.call(self.core.project_for_path, project, False) if (os.sep in project or Path(project).is_dir()) \
                else project
            if pid:
                self.core.project_id = pid
        elif not session:
            pid = await self.call(self.core.project_for_path, os.getcwd(), False)
            self.core.project_id = pid or ""
        if session:
            self.core.session = session
            self.core.project_id = str(session.get("project_id") or self.core.project_id)
            await self._sync_agent_from_session(session)
        self.project_name = await self._project_name(self.core.project_id)
        await self._refresh_model()
        self.last_here = last
        banner = self._banner()
        sep = f" {self.caps.glyphs.sep} "
        if session:
            banner.resumed = sep.join([f'Resumed “{one_line(session.get("title") or "(untitled)", 50)}”',
                                       _plural_msgs(session.get("message_count")),
                                       f'last active {_ago(session.get("last_active_at"))}', "/new for a fresh one"])
        elif last:
            arrow = "<-" if self.caps.ascii else "←"
            banner.last = sep.join([f'Last here: “{one_line(last.get("title") or "(untitled)", 50)}”',
                                    _plural_msgs(last.get("message_count")), _ago(last.get("last_active_at")),
                                    f"{arrow} to pick it up"])
        self.welcome = banner
        return session

    async def _after_start(self) -> None:
        try:
            await self._model_setup()
            await self._folder_setup()
            if self.sid:
                await self._restore_history()
                await self._catch_up()
        except (ApiError, ConnectError, LookupError) as exc:
            self._report(exc)

    async def _folder_setup(self) -> None:
        """Work in the folder Echo was started in, like Claude Code and Codex, but only once the owner trusts it.

        Without a project the backend's file tools fall back to its default root, which in a source
        checkout is EchoSpeak itself; the terminal should mean "here".
        """
        if self.core.project_id or self.start_project:
            return
        cwd = os.getcwd()
        existing = await self.call(self.core.project_for_path, cwd, False)
        if existing:
            project = await self.call(self.client.get, "/projects/" + existing)
            if str(project.get("trust_state") or "") == "trusted":
                await self._activate_project(project)
            return
        if not control.folder_offer(cwd, self.env):
            return
        body = [("", _home(str(Path(cwd).resolve()))),
                ("class:dim", "Echo can read, edit and run commands in this folder, still within your permission "
                              "switches and approvals. Say no to just chat; /project changes this later.")]
        action = await self.ask("Work in this folder?", [Option("Yes, I trust this folder", True, "y"),
                                                         Option("No, just chat", False, "n")],
                                body=body, attention=True, selected=-1, kind="confirm",
                                footer="y/n or ↑↓ then enter · esc decide later")
        if action.kind != "choose":
            self.note("not working in this folder yet · /project when you want to")
            return
        if action.value is not True:
            await self.call(control.decline_folder, cwd, self.env)
            self.note("just chatting · /project to work in this folder later")
            return
        await self.call(control.forget_folder_decline, cwd, self.env)
        project = await self.call(self.client.post, "/projects/attach-folder",
                                  {"path": str(Path(cwd).resolve()), "trust_state": "trusted",
                                   **({"session_id": self.sid} if self.sid else {})})
        await self._activate_project(project, activated=bool(self.sid))

    async def _model_setup(self) -> None:
        """Connect by itself: nothing is asked while the saved model is there. A question only when it isn't."""
        if control.current_model(self.settings)[0] in {"cloud", "llama_cpp"}:
            return
        before = control.current_model(self.settings)[1]
        try:
            models, default = await self.call(control.connected_models, self.client)
        except (ApiError, ConnectError):
            return
        models = [m for m in models if m.local]
        if not models:
            self.note(control.NO_MODELS, "bold", "!")
            return
        reason = control.model_setup_reason(default, models)
        if not reason:
            if default.get("model") != before:      # the backend just connected to what is running
                await self._load_settings()
                await self._refresh_model()
                self.note(f"connected to {default['model']} · /model to change it", "bold", self.caps.glyphs.ok)
            return
        chosen = await self._pick_model(models, ("", ""), body=[("", reason)], attention=True, kind="confirm")
        if chosen is None:
            self.note("No model chosen yet · /model when you're ready", "bold", "!")
            return
        # Keep the window already saved (the app or /context may have set 64K); the default only when none is.
        _saved, ctx = await self.call(control.model_saved, self.client)
        if not ctx:
            ctx = int(self.env.get("ECHOSPEAK_CONTEXT_LENGTH") or control.DEFAULT_CONTEXT)
            await self.call(control.save_context_length, self.client, ctx)
        try:
            await self._apply_model(chosen)
        except ApiError as exc:
            self._report(exc)

    # ── redraw and pager ───────────────────────────────────────────────
    async def _ticker(self) -> None:
        while True:
            if (self.browser and not self.browser.deleting and not self.browser.confirm_delete
                    and self.now() - self._sessions_refreshed_at >= 15):
                self._sessions_refreshed_at = self.now()
                self.app.create_background_task(self._load_sessions())
            if self.now() - self._settings_polled_at >= 3:
                self._settings_polled_at = self.now()
                self.app.create_background_task(self._watch_settings())
            await asyncio.sleep(self._animate())

    def _animate(self) -> float:
        """Redraw what moves by itself; returns the seconds until the next look."""
        appearing = (self.welcome is not None and self.welcome_t0 is not None
                     and not A.done((self.now() - self.welcome_t0) * 1000, self.caps.reduced_motion))
        page_appearing = (self.browser is not None and self.browser.mode == "page"
                          and not A.done((self.now() - self.browser.opened_at) * 1000, self.caps.reduced_motion))
        if page_appearing:
            self.app.invalidate()
            return 0.033
        if self.run is not None and not appearing:
            self.app.invalidate()
            return 1.0 if self.caps.reduced_motion else 0.05
        if self.notice[0] and self.notice[1] < self.now():
            self.notice = ("", 0.0)
            self.app.invalidate()
        if self.browser is not None:
            return 0.25
        # Nothing runs: look often enough to catch every step, but only redraw when something looks different.
        shown = self._moving()
        if shown != self._moving_shown:
            self._moving_shown = shown
            self.app.invalidate()
        if appearing:
            return 0.033
        if self.caps.reduced_motion:
            return 0.25
        if self._typewriting():
            return 0.05
        if self._pet_size() is not None:
            return self.pet.interval()
        return 0.08 if self.welcome is not None and A.BANNER_FACE else 0.25

    def _typewriting(self) -> bool:
        return not self.typed and not self.caps.reduced_motion and not self.buffer.text and self.dialog is None

    def _moving(self) -> tuple:
        """Everything on screen that changes without anything happening, as it looks at this moment."""
        return (self._placeholder() if self._typewriting() else "",
                self._welcome_face() if self.welcome is not None else (), self._pet_rows())

    async def _watch_settings(self) -> None:
        """Hear about a setting the app (or another terminal) changed: the footer, Shift+Tab and read-aloud then
        start from what is saved, not from what this terminal last saw."""
        try:
            revision = await self.call(control.revision_of, self.client)
        except (ApiError, ConnectError, OSError, ValueError):
            return
        if not self._settings_revision:
            self._settings_revision = revision
            return
        if revision != self._settings_revision:
            self._settings_revision = revision
            try:
                await self._load_settings()
            except (ApiError, ConnectError, OSError, ValueError):
                pass

    async def _pager(self) -> None:
        width = self.width()
        parts = [B.render(b, width, self.caps, verbose=True) for b in self.transcript]
        if self.run:
            parts += [B.render(b, width, self.caps, verbose=True) for b in self.run.transcript]
            if self.run.tail():
                parts.append(self.run.tail())
        await self._page_text("".join(parts) or "(nothing in this session yet)\n")

    async def _page_text(self, text: str, end: bool = True) -> None:
        pager = shutil.which("less")
        fd, path = tempfile.mkstemp(prefix="echospeak-", suffix=".txt")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            async with in_terminal():
                if pager:
                    subprocess.call([pager, "-R", "+G", path] if end else [pager, "-R", path])
                else:
                    from prompt_toolkit.widgets import TextArea

                    area = TextArea(text=re.sub(r"\x1b\[[0-9;]*m", "", text), read_only=True, scrollbar=True)
                    keys = KeyBindings()

                    @keys.add("escape")
                    @keys.add("c-c")
                    def close(event) -> None:
                        event.app.exit()

                    await Application(layout=Layout(area), key_bindings=keys, full_screen=True).run_async()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    # ── main ─────────────────────────────────────────────────────────
    async def run_async(self) -> int:
        self.loop = asyncio.get_running_loop()
        self._events = asyncio.Queue()
        await self._prepare()
        def pre_run() -> None:
            for coro in (self._ticker(), self._consume(), self._after_start()):
                self.app.create_background_task(coro)

        try:
            await self.app.run_async(pre_run=pre_run)
        finally:
            if self.follow_abandon:
                self.follow_abandon.set()
        if self.running:
            print(f"The task keeps running on the backend · echospeak attach {self.sid[:8]}")
        elif self.sid:
            print(f"\x1b[2mSession {self.sid[:8]} · resume with: echospeak resume {self.sid[:8]}\x1b[0m"
                  if self.caps.color else f"Session {self.sid[:8]} · resume with: echospeak resume {self.sid[:8]}")
        return 0



# ── /diff text, read-only git, and tmux (only on /preview) ─────────
PREVIEW_MIN_COLS = 140
PREVIEW_ENV = ("HOME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "COLORTERM", "NO_COLOR", "XDG_RUNTIME_DIR", "XDG_DATA_HOME",
               "ECHOSPEAK_DATA_DIR", "ECHOSPEAK_RUNTIME_DIR", "ECHOSPEAK_URL", "ECHOSPEAK_BACKEND_DIR",
               "ECHO_TUI_ASCII", "ECHO_TUI_ACCENT", "ECHO_TUI_BG", "ECHO_TUI_FG", "ECHO_TUI_DIFF_TINT", "ECHO_REDUCED_MOTION")


def session_diff_text(changes: list, width: int, caps: Caps) -> str:
    """The file list with net counts, then every change in full, oldest first."""
    files: dict[str, list[int]] = {}
    for c in changes:
        row = files.setdefault(c.display, [0, 0])
        row[0] += c.added
        row[1] += c.removed
    g = caps.glyphs
    rows = [[name, f"+{a}", f"{g.minus}{r}"] for name, (a, r) in files.items()]
    out = B.render(B.Table(rows, title=f"Changes {g.sep} this session {g.sep} {len(files)} file"
                                       f"{'s' if len(files) != 1 else ''}"), width, caps)
    for c in changes:
        out += "\n" + B.render(B.FileDiff(c, "ok", 0, full=True), width, caps, verbose=True)
    return out


def _git(root: str, *args: str, timeout: float = 15) -> str:
    try:
        res = subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=timeout,
                             env={**os.environ, "GIT_PAGER": "cat", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if res.returncode not in (0, 1):
        return ""
    return res.stdout.decode("utf-8", "replace")


def git_toplevel(path: str) -> str:
    if not shutil.which("git"):
        return ""
    return _git(path, "rev-parse", "--show-toplevel", timeout=5).strip()


def git_diff_text(root: str, width: int, max_untracked: int = 50) -> str:
    """Uncommitted changes plus untracked files (as Codex's /diff does), coloured by git. File contents are
    untrusted, so everything except git's own colour codes goes through sanitize."""
    color = "--color=always"
    tracked = _git(root, "diff", color, "HEAD") or _git(root, "diff", color)
    names = [n for n in _git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0") if n][:max_untracked]
    parts = [tracked] if tracked.strip() else []
    for name in names:
        parts.append(_git(root, "diff", color, "--no-index", "--", "/dev/null", name))
    text = "".join(parts)
    if not text.strip():
        return ""
    head = f"Uncommitted changes in {_home(root)}" + (f" · {len(names)} untracked file(s) included" if names else "")
    return head + "\n\n" + _sgr_only(text)


_SGR = re.compile(r"\x1b\[[0-9;]*m")


def _sgr_only(text: str) -> str:
    out, pos = [], 0
    for m in _SGR.finditer(text):
        out.append(sanitize(text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(sanitize(text[pos:]))
    return "".join(out)


def tmux(*args: str) -> str:
    res = subprocess.run(["tmux", *args], capture_output=True, timeout=10, check=True)
    return res.stdout.decode("utf-8", "replace").strip()


def tmux_pane_alive(pane: str) -> bool:
    try:
        return pane in tmux("list-panes", "-a", "-F", "#{pane_id}").split()
    except (OSError, subprocess.SubprocessError):
        return False


def tmux_pane_width(pane: str) -> int:
    try:
        return int(tmux("display-message", "-p", *(["-t", pane] if pane else []), "#{pane_width}") or 0)
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0


def preview_command(sid: str, endpoint: discovery.Endpoint, client: Client, env) -> tuple[list[str], dict[str, str]]:
    """argv and environment for `echospeak preview --follow <sid>` in a new pane.

    tmux runs pane commands in its server's environment, so the discovery variables are passed with -e.
    The API key is never on a command line or in the pane's environment: when it didn't come from the
    endpoint file (which the viewer finds itself), it goes in a private 0600 file the viewer deletes.
    """
    import json

    root = str(Path(__file__).resolve().parents[2])
    argv = [sys.executable, "-m", "echospeak_cli", "preview", "--follow", sid]
    passed = {k: str(env[k]) for k in PREVIEW_ENV if env.get(k)}
    passed["PYTHONPATH"] = root
    passed["ECHOSPEAK_NO_VENV"] = "1"
    if endpoint.source != "endpoint-file":
        argv += ["--url", client.base_url]
        if client.key:
            folder = tempfile.mkdtemp(prefix="echospeak-preview-")
            path = os.path.join(folder, "endpoint.json")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"url": client.base_url, "key": client.key}, fh)
            argv += ["--key-file", path]
    return argv, passed


def tmux_split(target: str, argv: list[str], env: dict[str, str]) -> str:
    """The viewer in a right-hand split of ``target`` (this pane); focus stays here. Returns the pane id."""
    args = ["split-window", "-h", "-d", "-l", "40%", "-P", "-F", "#{pane_id}"]
    if target:
        args += ["-t", target]
    for key, value in env.items():
        args += ["-e", f"{key}={value}"]
    args.append(" ".join(shlex.quote(a) for a in argv))
    return tmux(*args)


def _plural_msgs(n) -> str:
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        n = 0
    return f"{n} message" + ("" if n == 1 else "s")


def _ago(ts) -> str:
    try:
        sec = max(0, time.time() - float(ts))
    except (TypeError, ValueError):
        return ""
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if sec >= size:
            return f"{int(sec // size)}{unit} ago"
    return "just now"


def run_tui(client: Client, endpoint: discovery.Endpoint, caps: Caps, **kwargs) -> int:
    tui = EchoTUI(client, endpoint, caps, **kwargs)
    return asyncio.run(tui.run_async())
