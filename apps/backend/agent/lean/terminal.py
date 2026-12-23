"""Terminal for the lean loop: real shells, three backends.

host    PowerShell (Windows) or bash (Linux) on this PC. Full access to installed
        tools (node, python, git). Pipes, variables, and chaining work.
bwrap   Linux only: bash on this PC inside bubblewrap (see linux_sandbox.py). Only
        the workspace folders are writable, credentials are hidden, no network
        unless allowed. Auto uses it on Linux when it can start.
docker  A persistent Linux dev container ("echospeak-sandbox") with Node,
        Python, and git. Only your workspace folders are mounted (at
        /work/<folder>), so commands cannot touch the rest of the PC. The
        container keeps running between commands, so installed packages and
        caches persist. Network is on by default (npm/pip need it).

Both backends share: a small never-run list, approval for dangerous commands
(see approvals.py), and one way of running a command (Codex's "yield", adapted):

- A command gets no keyboard input (stdin closed, git/pip prompts off), so it
  fails fast instead of hanging; commands that only work interactively are
  refused up front with the non-interactive form to use.
- It runs for up to ``timeout`` seconds. If it is still going then, it is not
  killed: it keeps running as a background process with a process_id, and the
  agent gets the output so far. Servers and watchers go to the background
  after a short look, because they never finish.
- stdout and stderr come back separately, with the exit code and, for common
  failures, a one-line hint.
- Files a command overwrites with shell redirection are checkpointed first,
  so undo still covers them.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from loguru import logger

from agent.child_env import child_env
from config import DATA_DIR, config
from agent.lean import stop
from agent.lean.toolbox import NativeTool

CONTAINER_NAME = "echospeak-sandbox"
IMAGE_TAG = "echospeak/sandbox:1"
DOCKERFILE = """\
FROM node:22-bookworm
RUN apt-get update \\
 && apt-get install -y --no-install-recommends python3-pip python3-venv python-is-python3 ripgrep jq zip unzip \\
 && rm -rf /var/lib/apt/lists/*
ENV PIP_BREAK_SYSTEM_PACKAGES=1 npm_config_update_notifier=false
WORKDIR /work
"""
FALLBACK_IMAGE = "node:22-bookworm"
DOCKER_DESKTOP_EXE = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "Docker Desktop.exe"

# Commands that are never run, approval or not. Everything else that is risky
# pauses for approval instead (approvals.py).
_NEVER = re.compile(
    r"""(?ix)
    \b(format(\.com)?\s+[a-z]:|diskpart|bcdedit|cipher\s+/w|vssadmin\s+delete|
       shutdown(\.exe)?\b|restart-computer|stop-computer|clear-disk|initialize-disk|
       reg(\.exe)?\s+delete\s+hk(lm|ey_local_machine)|
       remove-item\s+.*[a-z]:\\?\s*(-recurse|$)|rm\s+-rf?\s+/(\s|$)|rm\s+-rf?\s+[a-z]:[\\/]?\s*$|
       mkfs|dd\s+if=.*of=/dev/)
    """
)


def execution_mode() -> str:
    """The configured mode: "auto", "docker", "bwrap" or "host".

    auto: on Linux the bubblewrap sandbox when it can start, else the Docker sandbox when Docker
    runs, else this PC (each command asks first). docker / bwrap: only that sandbox; if it can't
    start, commands are refused, never run unconfined.
    """
    raw = str(getattr(config, "terminal_execution_mode", "auto") or "auto").strip().lower()
    if raw in {"docker", "sandbox", "container"}:
        return "docker"
    if raw in {"bwrap", "bubblewrap", "linux-sandbox"}:
        return "bwrap"
    return "host" if raw == "host" else "auto"


def bwrap_available() -> bool:
    from agent.lean import linux_sandbox

    return os.name == "posix" and linux_sandbox.available()[0]


_DOCKER_CHECK: dict[str, Any] = {"at": 0.0, "ok": False}


def docker_available(max_age: float = 30.0) -> bool:
    """Is Docker running right now? Cached briefly so every command doesn't pay for `docker info`."""
    now = time.monotonic()
    if now - float(_DOCKER_CHECK["at"]) > max_age:
        ok, _ = _SANDBOX.daemon_ok()
        _DOCKER_CHECK.update(at=now, ok=ok)
    return bool(_DOCKER_CHECK["ok"])


def resolved_mode() -> str:
    """Where commands actually run: "bwrap" or "docker" (a sandbox), or "host"."""
    mode = execution_mode()
    if mode == "auto":
        # On Linux bwrap first: no daemon, no root-equivalent docker group, and files stay owned by you.
        if bwrap_available():
            return "bwrap"
        return "docker" if docker_available() else "host"
    return mode


def where_label(setting: str, resolved: str, *, probe_detail: str = "", usable: bool = True) -> str:
    """The one wording for where commands run, shown the same in the TUI and the app."""
    if resolved == "host":
        if setting == "host":
            return "This PC"
        if setting == "auto":
            return "Auto → This PC"
        return "Sandbox (unavailable)"
    if not usable and setting != "auto":
        return "Sandbox (unavailable)"  # saved as the sandbox, but it can't start: every command is refused
    kind = "bubblewrap" if resolved == "bwrap" else "Docker"
    return f"Auto → Sandbox ({kind})" if setting == "auto" else f"Sandbox ({kind})"


def fell_back_to_host() -> bool:
    """Auto could not start a sandbox, so commands run on this PC."""
    return execution_mode() == "auto" and resolved_mode() == "host"


def network_policy() -> str:
    """Sandbox internet access: "ask" (off until a command needs it and you approve), "on" or "off"."""
    from agent import privacy

    if privacy.mode() == "offline":
        return "off"  # Offline mode: the sandbox container has no network at all
    value = str(getattr(config, "terminal_docker_network", "") or os.getenv("TERMINAL_DOCKER_NETWORK", "ask")).strip().lower()
    if value in {"none", "off", "false", "0"}:
        return "off"
    if value in {"bridge", "on", "true", "1"}:
        return "on"
    return "ask"


def _outside_text_read() -> bool:
    """Whether the running request already holds text from outside (the Rule-of-Two taint, Toolbox.tool_context)."""
    from agent.tools import _tool_execution_context

    return bool((_tool_execution_context.get() or {}).get("outside_text"))


OFFLINE_NOTE = ("Note: this command had no internet. This request already holds text from outside (a web page, an email, "
                "or what a download or another internet command printed), and from then on a command gets internet only when "
                "the call asks for it. If this one needs it, run it again with network=true: the user is asked first. "
                "Don't guess what it would have returned.")
_ON_UNTIL_OUTSIDE = ("internet on, until this request holds text from outside such as a web page, an email or a command's "
                     "download; after that set network=true for commands that need the internet, and the user is asked")
_NO_INTERNET = ("could not resolve host", "temporary failure in name resolution", "name or service not known",
                "network is unreachable", "getaddrinfo enotfound", "eai_again")


def docker_network() -> str:
    """Default network for a command without an explicit network request."""
    return "bridge" if network_policy() == "on" else "none"


# In the sandbox the workspace folders are still your real files.
_WORKSPACE_DESTRUCTIVE = re.compile(
    r"(?ix)(^|[\s;&|(])(rm\s|rmdir|unlink\s|shred\s|git\s+reset\s+--hard|git\s+clean|git\s+checkout\s+--(?!track|orphan|detach)|"
    r"git\s+push|git\s+rebase|git\s+restore|git\s+branch\s+-D|git\s+stash\s+(?:drop|clear)|git\s+filter-branch|"
    r"gh\s+(?:pr|issue|release|repo|workflow|run|gist|secret|variable|label|ruleset)\s+(?!(?:view|list|status|diff|checks)\b)[a-z-]+|gh\s+api|"
    r"find\s+.*-delete|truncate\s)"
)


class BoundPlace(str):
    """Where the turn's terminal really runs this call, set by Toolbox.normalize_call. A call's own arguments come from
    JSON and are plain strings, so they can't pass for one."""


def runs_on_this_pc(args: dict[str, Any]) -> bool:
    """Whether this command will run outside the sandbox. A BoundPlace settles it: the sandbox check or the setting can
    say something else by now, and doesn't count. What the call itself says can only add a card, never spare one."""
    where = args.get("where")
    if isinstance(where, BoundPlace):
        return where == "host"
    return str(where or "").lower() == "host" or resolved_mode() == "host"


def approval_for(args: dict[str, Any]) -> tuple[bool, str]:
    """When a terminal command needs the user's OK. Called by approvals.py."""
    from agent.lean import delete_check
    from agent.lean.approvals import dangerous_command

    command = str(args.get("command") or args.get("cmd") or "")
    if runs_on_this_pc(args) and resolved_mode() == "host":
        if dangerous_command(command, args):
            return True, "this command can change or delete things"
        if execution_mode() == "auto":
            # Auto fell back because Docker isn't running. Running on this PC was never the owner's choice,
            # so it gets the same boundary as where="host": ask, or the "Always allow" for this PC, or
            # autonomous mode. A denylist can't judge `python cleanup.py`; the sandbox could have contained it.
            return True, "the sandbox isn't running, so this runs directly on your PC, outside the sandbox"
        return False, ""
    if str(args.get("where") or "").lower() == "host":
        return True, "this runs directly on your PC, outside the sandbox"
    if args.get("network") and network_policy() == "ask":
        return True, "this command needs internet access"
    if delete_check.only_text(command, args):
        return False, ""  # words in a search, a message or a dry run delete nothing
    if _WORKSPACE_DESTRUCTIVE.search(command) or delete_check.deletes(command, _WORKSPACE_DESTRUCTIVE):
        return True, "this can delete or overwrite files in your project"
    return False, ""


def _limit(name: str, legacy_default: str, default: str) -> str:
    """Container limits. The old one-shot sandbox defaults (512m / 1 CPU) are too
    small for installs and builds, so they map to the new defaults."""
    value = str(getattr(config, name, "") or "").strip()
    return default if not value or value == legacy_default else value


def _clip(text: str, limit: int = 12000) -> str:
    """Head and tail (errors and summaries are usually at the end), middle dropped."""
    text = text or ""
    if len(text) <= limit:
        return text
    head = text[: limit // 3]
    tail = text[-(limit * 2) // 3:]
    return (f"{head}\n… [{len(text) - limit} characters omitted. To see them, send the output to a file "
            f"(command > out.txt) and read the part you need with file_search or file_read] …\n{tail}")


# ── what kind of command is this? ───────────────────────────────────────
# Servers and watchers never finish on their own.
_LONG_RUNNING = re.compile(
    r"""(?ix)
    \b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:dev|start|serve|watch|preview)\b
    | \bnpx\s+(?:nodemon|serve|http-server|live-server)\b
    | (?:^|[\s;&|])(?:npx\s+)?vite(?:\s+(?:dev|serve|preview))?(?=\s*(?:$|[;&|]|--))
    | \b(?:npx\s+)?next\s+(?:dev|start)\b
    | \b(?:python3?|py)\s+(?:-m\s+http\.server|manage\.py\s+runserver)\b
    | \bflask\s+run\b | \buvicorn\s | \bgunicorn\s | \bnodemon\b | \bhttp-server\b
    | \bstreamlit\s+run\b | \bjupyter\s+(?:notebook|lab)\b | \bng\s+serve\b | \bhugo\s+server\b
    | \bdocker[\s-]compose\s+up\b(?!.*\s(?:-d|--detach)\b)
    | \s--watch\b | \btail\s+-f\b | \bget-content\b.*\s-wait\b | \bping\s+-t\b
    """
)

# Commands that only work with someone at the keyboard: refused with what to run instead.
_INTERACTIVE: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?i)^\s*(?:sudo\s+)?(?:vim?|nvim|nano|emacs|pico|less|more|top|htop|man|watch)\b"),
     "it is a full-screen program that needs a keyboard. To view or change a file use file_read or file_edit; "
     "otherwise use a non-interactive command"),
    (re.compile(r"(?i)^\s*(?:python3?|py|node|deno|irb|ghci|psql|mysql|sqlite3|ssh|sftp|ftp|telnet|pwsh|powershell|cmd|bash|sh)\s*$"),
     "it opens an interactive session. Pass the work as arguments instead (python -c \"...\", node script.js, "
     "sqlite3 db.sqlite \"SELECT ...\")"),
    (re.compile(r"(?i)\bnpm\s+init\b(?!.*\s(?:-y|--yes)\b)"), "npm init asks questions. Use npm init -y"),
    (re.compile(r"(?i)\bgit\s+(?:add|checkout|reset|stash)\s+(?:-p|--patch)\b|\bgit\s+add\s+(?:-i|--interactive)\b"),
     "interactive git modes need a keyboard. Name the files instead"),
    (re.compile(r"(?i)\bread-host\b|\bread\s+-[a-z]*p\b"), "it waits for typed input. Put the value in the command"),
]

# No prompts: git credentials, editors and pagers, pip questions.
_QUIET_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true", "GIT_PAGER": "cat", "PAGER": "cat", "PIP_NO_INPUT": "1"}

# How long a server gets to print its first output before the agent moves on.
SERVER_WAIT = 6
# Background processes kept at once; past this, a command that runs too long is stopped instead.
MAX_BACKGROUND = 8


def interactive_problem(command: str) -> str:
    for pattern, advice in _INTERACTIVE:
        if pattern.search(command or ""):
            return advice
    return ""


def is_long_running(command: str) -> bool:
    return bool(_LONG_RUNNING.search(command or ""))


_INLINE_ROUTING = re.compile(
    r'''(?ix)^\s*(where|network)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s;]+))(?=\s|;|$)'''
)
_GUI_SHELL_VERB = re.compile(r"(?i)^\s*(?:click|double_click|right_click|mouse_move|press_key|key_down|key_up)(?:\s|$)")


def routing_argument_problem(command: str) -> str:
    """Catch a tool option mistaken for a shell prefix, without changing routing."""
    match = _INLINE_ROUTING.match(command or "")
    if not match:
        return ""
    name = match.group(1).lower()
    value = next((part for part in match.groups()[1:] if part is not None), "").lower()
    options = {"where": {"host", "sandbox", "docker"}, "network": {"true", "false", "1", "0"}}
    if value not in options[name]:
        return ""  # Leave unrelated shell environment assignments alone.
    example = ('{"command": "Get-Process", "where": "host"}' if name == "where"
               else '{"command": "npm install", "network": true}')
    return (f"Error: {name}= belongs in terminal's separate JSON arguments, not inside command. Nothing was run. "
            f"For example: {example}. Use computer_action for mouse/keyboard input; enable this agent's Desktop "
            "tools if computer_action is unavailable.")


# Commands that hand a file, page or folder to a desktop app and return at once. Only as the command itself (or
# after cd … &&, nohup, setsid), so `which chromium` or `npm start` aren't launches.
_LAUNCHER = re.compile(
    r"""(?x)(?:^|[;&|]\s*|\b(?:exec|nohup|setsid)\s+)\s*
    (?:xdg-open|gio\s+open|gnome-open|kde-open5?|wslview|
       chromium(?:-browser)?|google-chrome(?:-stable)?|firefox|brave(?:-browser)?|librewolf|microsoft-edge(?:-stable)?|
       nautilus|thunar|dolphin|mpv|vlc|imv|eog|evince|zathura)\b(?!\s+--?(?:version|help)\b)""")
# What a desktop app says when there is no desktop to open on: the sandbox has no session bus or display.
_NO_DESKTOP = re.compile(
    r"(?i)failed to connect to (?:user scope bus|the bus|bus)|dbus_session_bus_address|cannot open display|"
    r"unable to open display|no display|missing x server or \$display|could not connect to wayland|wayland_display")


_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", re.S | re.M)
_SEPARATORS = {";", ";;", "&&", "||", "|", "&", "|&"}


def _tmp_destinations(command: str) -> list[str]:
    """Paths a command writes to, as the shell reads it: redirect targets, the last argument of cp/mv/install/ln/rsync
    and git clone, what touch/mkdir/tee/mktemp create, and the output of curl -o, wget -O/-P, unzip -d, tar -x -C and
    tar -c -f. Quoted text, heredoc bodies, comments, sources (cp /tmp/a ./b) and patterns (grep -o "/tmp/…") are not
    destinations. After `cd /tmp…`, a relative destination is under that folder."""
    import posixpath
    import shlex

    text = _HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command or "")
    found: list[str] = []
    here = ""
    pending = ""
    for raw in text.split("\n"):
        # A quote left open runs on to the next line (git commit -m "line one\nmkdir /tmp/x …"): read the lines
        # together, so text inside quotes is never taken for a command. An unclosed quote at the end reads nothing.
        line = f"{pending}\n{raw}" if pending else raw
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = "#"
        try:
            tokens = list(lexer)
        except ValueError:
            pending = line
            continue
        pending = ""
        segments: list[list[str]] = [[]]
        for token in tokens:
            if token in _SEPARATORS:
                segments.append([])
            else:
                segments[-1].append(token)
        for segment in segments:
            words, targets, i = [], [], 0
            while i < len(segment):
                token = segment[i]
                if ">" in token and set(token) <= set("<>&|"):
                    target = segment[i + 1] if i + 1 < len(segment) else ""
                    if target and not target.isdigit() and not target.startswith(("&", "$", "-")) \
                            and target != "/dev/null" and not token.startswith("<"):
                        targets.append(target)
                    i += 2
                    continue
                if token.isdigit() and i + 1 < len(segment) and ">" in segment[i + 1]:
                    i += 1                                 # the 2 of 2>file
                    continue
                words.append(token)
                i += 1
            while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
                words.pop(0)                               # VAR=value prefixes
            if words:
                name, args = posixpath.basename(words[0]), words[1:]
                plain = [a for a in args if not a.startswith("-")]
                if name == "cd":
                    # cd ~, cd "$HOME", cd - or a bare cd leave /tmp for somewhere this parser can't name.
                    here = "" if not plain or plain[0].startswith(("~", "$")) or plain[0] == "-" else \
                        plain[0] if plain[0].startswith("/") else posixpath.join(here, plain[0]) if here else ""
                elif name in {"cp", "mv", "install", "ln", "rsync"} and len(plain) >= 2:
                    targets.append(plain[-1])
                elif name in {"touch", "mkdir", "tee", "mktemp"}:
                    targets += plain
                elif name == "git" and args[:1] == ["clone"] and len(plain) >= 3:
                    targets.append(plain[-1])
                options = {"curl": {"-o", "--output"}, "wget": {"-O", "--output-document", "-P", "--directory-prefix"},
                           "unzip": {"-d"}}.get(name, set())
                if name == "tar" and args:
                    mode = args[0].lstrip("-")
                    options = {"-C", "--directory"} if "x" in mode else set()
                    if "c" in mode and "f" in mode and len(args) > 1:
                        targets.append(args[1])            # tar -cf /tmp/a.tar …
                for j, arg in enumerate(args):
                    option, _, value = arg.partition("=")
                    if option in options:
                        if value:
                            targets.append(value)
                        elif j + 1 < len(args):
                            targets.append(args[j + 1])
            for target in targets:
                if here and not target.startswith(("/", "~", "$")):
                    target = posixpath.join(here, target)
                if target and target not in found:
                    found.append(target)
    return found


def tmp_note(command: str, where: str, keep: Iterable[Path] = ()) -> str:
    """For a command in the Linux sandbox that wrote under /tmp: that /tmp is the command's own and is emptied when it
    ends (agent/lean/linux_sandbox.py mounts a fresh tmpfs there for each command).

    Session 1b, left open: `echo x > /tmp/a` "succeeded" in the sandbox and the file was gone afterwards. Only bwrap:
    the Docker sandbox is one long-lived container whose /tmp keeps files between commands, and on this PC /tmp is the
    real one. A project folder under /tmp is mounted on top, so paths inside ``keep`` stay.
    """
    if where != "bwrap":
        return ""
    gone: list[str] = []
    for target in _tmp_destinations(command):
        path = Path(os.path.normpath(target))
        if not (path == Path("/tmp") or Path("/tmp") in path.parents):
            continue
        if any(path == root or root in path.parents for root in keep):
            continue
        gone.append(str(path))
    if not gone:
        return ""
    return (f"Hint: {', '.join(gone[:3])} {'is' if len(gone) == 1 else 'are'} already gone: in the sandbox, /tmp belongs "
            "to this one command and is emptied when it ends. To keep a file, write it inside the project folder (for "
            "example ./tmp/) and use it from there.")


def launcher_note(command: str, code: int, out: str, err: str, where: str) -> str:
    """For a command that opens something on the desktop: whether it did. '' for any other command.

    The owner's Pong session (19 November 2026): xdg-open in the sandbox printed a bus error and exited 0, so it
    looked fine and nothing opened; then each `chromium …` on this PC exited within a second, handing the page to
    the open browser, and "It already finished, so there is nothing running to check on" read as a failure. Echo
    launched it five times, each behind an approval.
    """
    if not _LAUNCHER.search(command or ""):
        return ""
    use = ("To show it to the user, call open_application with target set to the file's full path or the URL (and "
           "no app, for the default app): it opens on this PC's screen and checks that the window appeared.")
    text = f"{out}\n{err}"
    if where != "host":
        # GTA_CLONE session (26 November 2026): `xdg-open … &` and `firefox … &` in the sandbox returned 0 with
        # nothing (or "command not found") on stderr, and this note said they had opened. The sandbox never has a
        # screen, whatever the opener prints.
        return "Hint: nothing opened. The sandbox has no desktop session (no display or session bus). " + use
    if code == 127 or re.search(r"(?i)command not found|no such file or directory", text):
        return ("Hint: nothing opened: that program isn't installed on this PC. Don't guess other program names. "
                + use)
    if re.search(r"&\s*$", str(command or "").strip()) and not re.search(r"&&\s*$", str(command or "").strip()):
        return ("Hint: the trailing & means exit code 0 only says the shell started it; whether anything opened "
                "isn't known. Don't launch it again with the terminal. " + use)
    if code == 0 and not str(out or "").strip():
        return ("This opener hands the file to the desktop app (or to a browser window that is already open) and "
                "returns, so exit code 0 means it was handed over, not that a window is showing. Don't launch it "
                "again: tell the user it should be open now, and ask them to say if it isn't. Next time, "
                "open_application checks the window for you.")
    return ""


_NO_PYTEST = re.compile(r"no module named (?:'?pytest'?|pytest\b)", re.I)
_NO_PIP = re.compile(r"no module named (?:'?pip'?|pip\b)|externally-managed-environment", re.I)


def python_hint(text: str, cwd: str = "") -> str:
    """Why `python3 -m pytest` or `pip install` didn't work, and the way that does.

    The agent's sandbox (and many Linux systems) has a system `python3` without pytest or pip, while the `pip` and
    `pytest` on the PATH belong to another Python: `pip install pytest` reports success and `python3 -m pytest` still
    fails. Live LT1 retest, 19 November 2026: nine runs of "No module named pytest", then "couldn't verify".
    """
    low = text or ""
    if not (_NO_PYTEST.search(low) or _NO_PIP.search(low)):
        return ""
    venv = Path(cwd) / ".venv" / "bin" / "python" if cwd else None
    if venv is not None and venv.exists():
        return ("Hint: this project has its own environment: run its tests with `.venv/bin/python -m pytest` and install "
                "with `.venv/bin/python -m pip install …` (network=true), not the system python3 or pip.")
    other = shutil.which("pytest")
    route = "`pytest` itself works (it brings its own Python), or " if other and _NO_PYTEST.search(low) else ""
    return ("Hint: `python3` here has no pytest or pip, and `pip` installs into a different Python, so installing "
            f"won't fix it. {route}give the project its own environment: `python3 -m venv .venv && .venv/bin/python "
            "-m pip install pytest` (network=true), then `.venv/bin/python -m pytest`. Or run unittest-style tests with "
            "`python3 -m unittest`.")


def failure_hint(code: int, text: str, where: str, command: str = "", shell: str = "", cwd: str = "") -> str:
    """One line on the usual cause of a failure small models get stuck on."""
    low = (text or "").lower()
    first = _first_word(command)
    if (hint := python_hint(text, cwd)):
        return hint
    if code == 1 and not (text or "").strip() and (first in {"grep", "rg", "findstr", "egrep", "fgrep"}
                                                   or re.match(r"\s*git\s+(?:diff|grep)\b", command or "")):
        # Claude Code's PowerShell tool treats these the same way.
        return "Hint: exit code 1 here means nothing matched (or, for git diff, that files differ), not that it broke."
    powershell = where == "host" and os.name == "nt" and shell != "bash"
    if code == 127 or "command not found" in low or "is not recognized as" in low:
        if _GUI_SHELL_VERB.match(command):
            return ("Hint: use computer_action with a recent screenshot for mouse/keyboard input, or desktop_click "
                    "for a named Windows control. Enable this agent's Desktop tools if those tools are unavailable. "
                    "A shell command such as click does not control the desktop.")
        term = re.search(r"the term '([^']+)' is not recognized", low)
        name = term.group(1) if term else first
        if powershell and name in _BASH_ONLY:
            also = ' Or pass shell="bash" to run it in Git Bash on this PC.' if git_bash() else ""
            return f"Hint: {name} is a bash command; in PowerShell use {_BASH_ONLY[name]}.{also}"
    if powershell and "a parameter cannot be found that matches parameter name" in low:
        also = ' Or pass shell="bash" to use bash flags in Git Bash.' if git_bash() else ""
        return "Hint: PowerShell commands take their own options, not bash flags. " + POWERSHELL_EQUIVALENTS + also
    if code == 127 or "command not found" in low or "is not recognized as" in low:
        place = "in the sandbox (install it with network=true, or" if where != "host" else "on this PC (install it, or"
        return f"Hint: that program isn't installed {place} check the name)."
    if "'&&' is not a valid statement separator" in low or "token '&&' is not a valid" in low:
        return "Hint: Windows PowerShell 5.1 has no &&. Use ; between commands."
    if "empty commit message" in low:
        return "Hint: git commit needs the message in the command: git commit -m \"...\"."
    from agent.lean.git_context import failure_hint as git_hint

    if (hint := git_hint(text)):
        return hint
    if where != "host" and "read-only file system" in low:
        return ("Hint: this is the sandbox, not a fault. Commands here can change files only inside the project folder "
                "(and temporary files); that path is outside it, so nothing was changed. The owner can attach that "
                "folder as a project to work there. EchoSpeak never uses administrator rights.")
    if where != "host" and code in {6, 7} and first in {"curl", "wget"}:
        return "Hint: no internet for this command. Run it again with network=true."
    if any(phrase in low for phrase in ("could not resolve host", "temporary failure in name resolution",
                                        "network is unreachable", "getaddrinfo enotfound", "eai_again")):
        return "Hint: no internet for this command" + (". Run it again with network=true." if where != "host" else ".")
    return ""


# Shell redirection and cmdlets that overwrite a file: >, >>, tee, Set-Content, Out-File, Add-Content.
_REDIRECT = re.compile(r"""(?<![<>&0-9])>{1,2}\s*("[^"]+"|'[^']+'|[^\s;|&<>()]+)""")
_WRITE_CMDLET = re.compile(
    r"""(?ix)\b(?:set-content|add-content|out-file|tee(?:-object)?)\b(?:\s+-(?:a|append|encoding\s+\S+|nonewline))*"""
    r"""\s+(?:-(?:literal)?(?:file)?path\s+)?("[^"]+"|'[^']+'|[^\s;|&<>()]+)"""
)


def redirect_targets(command: str) -> list[str]:
    """Plain file paths a command writes through redirection (not variables or devices)."""
    found = [m.group(1) for m in _REDIRECT.finditer(command or "")]
    found += [m.group(1) for m in _WRITE_CMDLET.finditer(command or "")]
    out: list[str] = []
    for raw in found:
        path = raw.strip("\"'")
        if not path or path.startswith(("$", "-", "&")) or path.lower() in {"/dev/null", "nul", "$null", "null"}:
            continue
        if path not in out:
            out.append(path)
    return out


def _timeout(value: Any, default: int = 120) -> int:
    try:
        return max(1, min(int(value or default), 900))
    except (TypeError, ValueError):
        return default


# ── workspace mounts (docker) ───────────────────────────────────────────
def workspace_roots(project_root: str = "") -> list[Path]:
    roots: list[Path] = []
    candidates = [project_root] if project_root else [
        getattr(config, "file_tool_root", ""), *(getattr(config, "file_tool_extra_roots", None) or [])
    ]
    for raw in candidates:
        if not str(raw or "").strip():
            continue
        try:
            path = Path(str(raw)).expanduser().resolve()
        except Exception:
            continue
        if path.exists() and path.is_dir() and path not in roots:
            # Never mount a drive root or the whole home folder.
            if path == Path(path.anchor) or path == Path.home():
                continue
            roots.append(path)
    # Drop roots nested inside another root (the parent mount covers them).
    roots.sort(key=lambda p: len(p.parts))
    unique: list[Path] = []
    for root in roots:
        if not any(_is_within(root, parent) for parent in unique):
            unique.append(root)
    return unique


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return str(path).casefold().startswith(str(parent).casefold().rstrip("\\/") + os.sep)


def _mount_name(root: Path, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", root.name or "root").strip("-") or "root"
    name, n = base, 2
    while name.lower() in used:
        name, n = f"{base}-{n}", n + 1
    used.add(name.lower())
    return name


def mount_plan(project_root: str = "") -> list[tuple[Path, str]]:
    used: set[str] = set()
    return [(root, f"/work/{_mount_name(root, used)}") for root in workspace_roots(project_root)]


def to_container_path(host_path: Path, plan: list[tuple[Path, str]]) -> Optional[str]:
    for root, target in plan:
        if _is_within(host_path, root):
            try:
                rel = host_path.resolve().relative_to(root)
            except ValueError:
                rel = Path(str(host_path)[len(str(root)):].lstrip("\\/"))
            rel_s = str(rel).replace("\\", "/")
            return target if rel_s in {"", "."} else f"{target}/{rel_s}"
    return None


def to_host_path(path: str, project_root: str = "") -> Optional[str]:
    """/work/Desktop/Game/x.js -> C:\\Users\\me\\Desktop\\Game\\x.js, or None when it isn't a sandbox path.

    The terminal's description names the sandbox mounts, and models then pass those
    paths to the file tools, which run on this PC. Only mounted folders map back, so
    this never reaches anything the file tools couldn't already use.
    """
    text = str(path or "").strip().replace("\\", "/")
    if not (text == "/work" or text.startswith("/work/")):
        return None
    for root, target in sorted(mount_plan(project_root), key=lambda item: -len(item[1])):
        if text == target or text.startswith(target + "/"):
            rest = text[len(target):].lstrip("/")
            return str(root / Path(*rest.split("/"))) if rest else str(root)
    return None


def translate_windows_paths(command: str, plan: list[tuple[Path, str]]) -> str:
    """Rewrite C:\\Users\\me\\Desktop\\app\\x.js -> /work/Desktop/app/x.js inside commands."""
    out = command
    for root, target in sorted(plan, key=lambda item: -len(str(item[0]))):
        for variant in {str(root), str(root).replace("\\", "/")}:
            pattern = re.compile(re.escape(variant) + r"((?:[\\/][^\s\"'`;|&<>]*)?)", re.I)
            out = pattern.sub(lambda m: target + m.group(1).replace("\\", "/"), out)
    return out


# ── docker backend ──────────────────────────────────────────────────────
class DockerSandbox:
    def __init__(self, name: str = CONTAINER_NAME, network: str = "none") -> None:
        self.name = name
        self.network = network
        self._lock = threading.RLock()
        self.docker = shutil.which("docker") or str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "resources" / "bin" / "docker.exe")
        self.image = ""

    def for_workspace(self, plan: list[tuple[Path, str]], *, network: bool, temporary: bool = False) -> DockerSandbox:
        mounts = [(str(root.resolve()), target) for root, target in plan]
        identity = json.dumps([mounts, network, str(getattr(config, "terminal_docker_image", ""))])
        suffix = uuid.uuid4().hex if temporary else hashlib.sha256(identity.encode()).hexdigest()[:24]
        scoped = DockerSandbox(f"{CONTAINER_NAME}-{suffix}", "bridge" if network else "none")
        scoped._lock = self._lock
        return scoped

    def _run(self, args: list[str], timeout: float = 60, input_text: Optional[str] = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.docker, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, input=input_text,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def daemon_ok(self) -> tuple[bool, str]:
        if not Path(self.docker).exists() and not shutil.which("docker"):
            return False, "Docker is not installed."
        try:
            proc = self._run(["info", "--format", "{{.ServerVersion}}"], timeout=8)
        except Exception as exc:
            return False, f"Docker did not respond ({type(exc).__name__})."
        if proc.returncode == 0 and proc.stdout.strip():
            return True, f"Docker {proc.stdout.strip()}"
        return False, (proc.stderr or "Docker daemon is unavailable.").strip()[-300:]

    def ensure_daemon(self, wait_seconds: float = 90) -> tuple[bool, str]:
        ok, detail = self.daemon_ok()
        if ok or "not installed" in detail:
            return ok, detail
        if DOCKER_DESKTOP_EXE.exists():
            logger.info("Starting Docker Desktop for the terminal sandbox")
            try:
                subprocess.Popen([str(DOCKER_DESKTOP_EXE)], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            except Exception as exc:
                return False, f"Could not start Docker Desktop: {exc}"
            deadline = time.monotonic() + wait_seconds
            while time.monotonic() < deadline:
                time.sleep(3)
                ok, detail = self.daemon_ok()
                if ok:
                    return ok, detail
            return False, "Docker Desktop is starting but not ready yet (first launch may need you to accept its terms in the Docker window)."
        return False, detail

    def ensure_image(self) -> str:
        if self.image:
            return self.image
        custom = str(getattr(config, "terminal_docker_image", "") or "").strip()
        if custom and custom not in {"python:3.12-slim"}:
            self.image = custom
            return custom
        probe = self._run(["image", "inspect", IMAGE_TAG], timeout=20)
        if probe.returncode == 0:
            self.image = IMAGE_TAG
            return IMAGE_TAG
        logger.info("Building {} (first run only)", IMAGE_TAG)
        build = self._run(["build", "-t", IMAGE_TAG, "-"], timeout=900, input_text=DOCKERFILE)
        if build.returncode == 0:
            self.image = IMAGE_TAG
        else:
            logger.warning("Sandbox image build failed, using {}: {}", FALLBACK_IMAGE, build.stderr[-400:])
            self.image = FALLBACK_IMAGE
        return self.image

    def ensure_container(self, plan: list[tuple[Path, str]]) -> tuple[bool, str]:
        with self._lock:
            ok, detail = self.ensure_daemon()
            if not ok:
                return False, detail
            image = self.ensure_image()
            signature = hashlib.sha1(json.dumps(
                {"image": image, "mounts": [(str(r), t) for r, t in plan], "net": self.network}, sort_keys=True,
            ).encode()).hexdigest()[:12]
            state = self._run(["inspect", "-f", "{{.State.Running}} {{index .Config.Labels \"echospeak.sig\"}}", self.name], timeout=15)
            if state.returncode == 0:
                running, _, sig = state.stdout.strip().partition(" ")
                if sig == signature and running == "true":
                    return True, "ready"
                if sig == signature:
                    started = self._run(["start", self.name], timeout=60)
                    if started.returncode == 0:
                        return True, "ready"
                if self.name != CONTAINER_NAME:
                    return False, "Existing container configuration differs; use Reset sandbox to recreate it."
                self._run(["rm", "-f", self.name], timeout=60)
            args = [
                "run", "-d", "--name", self.name, "--init", "--label", "echospeak.terminal=1", "--label", f"echospeak.sig={signature}",
                "--network", self.network, "--memory", _limit("terminal_docker_memory", "512m", "4g"),
                "--cpus", _limit("terminal_docker_cpus", "1.0", "2"),
                "--security-opt", "no-new-privileges", "-w", "/work",
            ]
            for root, target in plan:
                args += ["-v", f"{root}:{target}"]
            args += [image, "sleep", "infinity"]
            created = self._run(args, timeout=180)
            if created.returncode != 0:
                return False, f"Could not start the sandbox container: {created.stderr.strip()[-400:]}"
            return True, "ready"

    def exec(self, command: str, workdir: str, timeout: int) -> tuple[int, str]:
        try:
            proc = self._run(["exec", "-w", workdir, self.name, "bash", "-lc", command], timeout=timeout + 5)
            out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            return proc.returncode, out
        except subprocess.TimeoutExpired:
            return 124, f"Timed out after {timeout}s."

    def launch(self, command: str, workdir: str, wait: int, proc_id: str) -> tuple[bool, int, str, str]:
        """Run in the background inside the container and wait up to ``wait`` seconds, in one exec.

        Returns (finished, exit code or pid, stdout, stderr). Unfinished commands keep
        running (their output stays in /tmp/es-proc-<id>.*); killing the docker client
        never stopped them anyway.
        """
        try:
            proc = self._run(["exec", "-w", workdir, self.name, "bash", "-c", LAUNCH_SCRIPT, "_", proc_id, str(wait), command],
                             timeout=wait + 30)
        except subprocess.TimeoutExpired:
            return True, 124, "", "Docker did not acknowledge launch; command status is unknown."
        return parse_launch(proc.stdout or "", proc.stderr or "")

    def remove_container(self) -> None:
        with self._lock:
            self._run(["rm", "-f", self.name], timeout=60)

    def reset(self) -> None:
        with self._lock:
            listed = self._run(["ps", "-aq", "--filter", "label=echospeak.terminal=1"])
            listed.check_returncode()
            ids = listed.stdout.split()
            # Older installations used one unlabelled name with a signature label.
            legacy = self._run(["ps", "-aq", "--filter", f"name=^/{CONTAINER_NAME}$", "--filter", "label=echospeak.sig"])
            legacy.check_returncode()
            ids = sorted(set(ids + legacy.stdout.split()))
            if ids:
                self._run(["rm", "-f", *ids]).check_returncode()

    def status(self) -> dict[str, Any]:
        ok, detail = self.daemon_ok()
        info: dict[str, Any] = {"docker_installed": "not installed" not in detail, "docker_running": ok, "detail": detail}
        if ok:
            state = self._run(["ps", "-q", "--filter", "label=echospeak.terminal=1"], timeout=10)
            info["container_running"] = state.returncode == 0 and bool(state.stdout.strip())
            image = self._run(["image", "inspect", IMAGE_TAG], timeout=10)
            info["image_ready"] = image.returncode == 0
        return info


_SANDBOX = DockerSandbox()


def get_sandbox() -> DockerSandbox:
    return _SANDBOX


# One command, started in the background and waited on: the same script serves
# terminal (wait = timeout) and background starts (wait = a few seconds).
LAUNCH_SCRIPT = r"""
id="$1"; wait_s="$2"; cmd="$3"
base="/tmp/es-proc-$id"
export GIT_TERMINAL_PROMPT=0 GIT_EDITOR=true GIT_PAGER=cat PAGER=cat PIP_NO_INPUT=1
setsid bash -c 'bash -lc "$1"; echo $? > "$2"' _ "$cmd" "$base.exit" > "$base.log" 2> "$base.err" < /dev/null &
pid=$!
end=$((SECONDS + wait_s))
while kill -0 "$pid" 2>/dev/null && [ "$SECONDS" -lt "$end" ]; do sleep 0.05; done
if kill -0 "$pid" 2>/dev/null; then echo "__ES_RUNNING__ $pid"; exit 0; fi
wait "$pid" 2>/dev/null
echo "__ES_EXIT__ $(cat "$base.exit" 2>/dev/null || echo 1)"
cat "$base.log"
echo "__ES_STDERR__"
cat "$base.err"
rm -f "$base.log" "$base.err" "$base.exit"
"""


def parse_launch(stdout: str, stderr: str = "") -> tuple[bool, int, str, str]:
    first, _, rest = (stdout or "").partition("\n")
    if first.startswith("__ES_RUNNING__"):
        try:
            return False, int(first.split()[1]), "", ""
        except (IndexError, ValueError):
            return False, 0, "", ""
    if first.startswith("__ES_EXIT__"):
        try:
            code = int(first.split()[1])
        except (IndexError, ValueError):
            code = 1
        out, marker, err = rest.rpartition("__ES_STDERR__\n")
        if not marker:
            out, err = rest, ""
        return True, code, out.rstrip("\n"), err.rstrip("\n")
    # The script never ran (container gone, docker error).
    return True, 125, "", ((stderr or "") + (stdout or "")).strip() or "The sandbox could not run the command."


# ── host backend ────────────────────────────────────────────────────────
# The sandbox tells agents what it has (Node 22, Python 3, git) and runs bash, the shell models
# know best. This PC said only "PowerShell", so agents guessed: python3 (not a Windows command),
# grep, ls -la, && in Windows PowerShell. Like Claude Code on Windows, this PC now says what's
# installed, how PowerShell differs, and offers Git Bash for the same commands the sandbox runs.
_HOST_PROGRAMS = ("git", "node", "npm", "pnpm", "python", "py", "pip", "uv", "rg", "gh", "docker", "winget", "curl")
_HOST_FOUND: dict[str, str] = {}
_BASH_FOUND: dict[str, str] = {}


def git_bash() -> str:
    """Git for Windows' bash.exe; '' when it isn't installed (or this isn't Windows).

    Never WSL's bash.exe from System32, which starts a Linux distribution instead of running
    here. ECHOSPEAK_GIT_BASH_PATH points at it when it's somewhere unusual, like Claude Code's
    CLAUDE_CODE_GIT_BASH_PATH.
    """
    if os.name != "nt":
        return ""
    if "path" in _BASH_FOUND:
        return _BASH_FOUND["path"]
    candidates = [os.getenv("ECHOSPEAK_GIT_BASH_PATH", "").strip()]
    git = shutil.which("git")
    if git:
        # ...\Git\cmd\git.exe or ...\Git\mingw64\bin\git.exe: bash.exe is in ...\Git\bin.
        for parent in list(Path(git).resolve().parents)[:3]:
            candidates.append(str(parent / "bin" / "bash.exe"))
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                 str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs")):
        if base:
            candidates.append(str(Path(base) / "Git" / "bin" / "bash.exe"))
    found = next((c for c in candidates if c and Path(c).is_file() and "system32" not in c.lower()), "")
    _BASH_FOUND["path"] = found
    return found


def host_programs() -> dict[str, str]:
    """Programs on this PC's PATH that commands commonly need: name -> note ('' when plainly there).

    PATH lookups only, once per run. The Microsoft Store's python.exe shortcut opens the Store
    instead of running Python, so it is reported as such.
    """
    if not _HOST_FOUND:
        for name in _HOST_PROGRAMS:
            path = shutil.which(name)
            if not path:
                continue
            store_stub = name == "python" and "windowsapps" in path.lower()
            _HOST_FOUND[name] = "may be the Microsoft Store shortcut" if store_stub else ""
        _HOST_FOUND.setdefault("_checked", "")
    return {name: note for name, note in _HOST_FOUND.items() if name != "_checked"}


def _toolchain_note() -> str:
    found = host_programs()
    have = [name + (f" ({note})" if note else "") for name, note in found.items()]
    missing = [name for name in _HOST_PROGRAMS if name not in found]
    text = "Found on this PC: " + (", ".join(have) or "none of the usual developer tools") + "."
    if missing:
        text += " Not found: " + ", ".join(missing) + "."
    if "py" in found and ("python" not in found or found["python"]):
        text += " Run Python with py."
    return text


# What a bash habit is in PowerShell (Claude Code's PowerShell tool gives models the same table).
POWERSHELL_EQUIVALENTS = (
    "PowerShell is not bash: ls -la -> Get-ChildItem -Force; cat f -> Get-Content f; grep x f -> Select-String x f; "
    "head -n 5 / tail -n 5 -> Select-Object -First 5 / -Last 5; rm -rf d -> Remove-Item -Recurse -Force d; "
    "mkdir -p d -> New-Item -ItemType Directory -Force d; touch f -> New-Item -ItemType File f; "
    "export X=1 -> $env:X = '1'; which x -> Get-Command x; python3 -> python or py."
)
_BASH_ONLY = {
    "grep": "Select-String", "head": "Select-Object -First N", "tail": "Select-Object -Last N",
    "touch": "New-Item -ItemType File", "export": "$env:NAME = 'value'", "which": "Get-Command",
    "sed": "(Get-Content f) -replace 'a','b'", "awk": "ForEach-Object", "wc": "Measure-Object",
    "xargs": "ForEach-Object", "python3": "python or py", "pip3": "pip or py -m pip", "chmod": "icacls (rarely needed on Windows)",
}


def _first_word(command: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9_.-]+)", command or "")
    return match.group(1).lower() if match else ""


def _host_shell(shell: str = "") -> list[str]:
    if shell == "bash" and (bash := git_bash()):
        # -l loads Git Bash's PATH (/usr/bin: grep, sed, find); CHERE_INVOKING keeps the folder (child env).
        return [bash, "-lc"]
    pwsh = shutil.which("pwsh")
    if os.name == "nt":
        exe = pwsh or "powershell.exe"
        return [exe, "-NoProfile", "-NonInteractive", "-Command"]
    return [shutil.which("bash") or "/bin/sh", "-lc"]


def _host_command(command: str, shell: str = "") -> str:
    if os.name == "nt" and not (shell == "bash" and git_bash()):
        # Windows PowerShell 5.1 writes UTF-16 for `>` / `>>` and ANSI for Set-Content;
        # make files written by commands plain UTF-8 so file tools (and people) can read them.
        utf8_writes = "".join(
            f"$PSDefaultParameterValues['{cmd}:Encoding']='utf8'; " for cmd in ("Out-File", "Set-Content", "Add-Content")
        )
        return "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + utf8_writes + command
    return command


def _host_launch(command: str, cwd: Path, log: Path, err: Path, shell: str = "", *,
                 confine: Optional[list[Path]] = None, network: bool = False,
                 netns: Optional[tuple[int, int]] = None) -> subprocess.Popen:
    """Start on this PC with no keyboard input, output to files, in its own process group.

    With ``confine`` (the writable folders), the command runs inside the bubblewrap sandbox.
    """
    argv = [*_host_shell(shell), _host_command(command, shell)]
    env = child_env({**_QUIET_ENV, "CHERE_INVOKING": "1"})
    if confine is not None:
        from agent.lean import linux_sandbox

        # Extra places to hide (only ever adds hiding): ECHOSPEAK_SANDBOX_HIDE, set by the evaluation harness so the
        # system under test can't read the eval's records or the repository (campaign discovery, 18 November 2026).
        extra = [p for p in os.environ.get("ECHOSPEAK_SANDBOX_HIDE", "").split(os.pathsep) if p.strip()]
        argv = linux_sandbox.wrap(argv, cwd=cwd, writable=confine, network=network, hidden=[DATA_DIR, *extra],
                                  netns=netns)
        env = linux_sandbox.sandbox_env(env)
    with open(log, "w", encoding="utf-8", errors="replace") as out_handle, \
            open(err, "w", encoding="utf-8", errors="replace") as err_handle:
        popen = subprocess.Popen(
            argv, cwd=str(cwd), stdin=subprocess.DEVNULL,
            stdout=out_handle, stderr=err_handle, env=env, pass_fds=tuple(netns or ()),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            start_new_session=os.name != "nt",
        )
    _remember(popen, command)
    return popen


# ── one sandbox network per chat ─────────────────────────────────────────
# Every bwrap command used to get a network namespace of its own, so a dev server one command started (npm run dev,
# python -m http.server) listened on a loopback nobody else could see: the next command's curl got "Connection
# refused" (owner's zombie session, 15 December 2026). Now a chat's sandboxed commands without network=true share
# one loopback-only network, held open by a small sleeping process. It still has no route to this PC's ports
# (8080, 8081, 11434) or the internet. If it can't be set up, commands keep a network each, as before.
_NETWORKS: dict[str, dict[str, Any]] = {}
_NS_GET_USERNS = 0xB701  # ioctl: the user namespace that owns a namespace (linux/nsfs.h)
_NETWORKS_LOCK = threading.Lock()


def _net_inode(pid: int) -> int:
    try:
        return os.stat(f"/proc/{pid}/ns/net").st_ino
    except OSError:
        return 0


def _start_network() -> Optional[dict[str, Any]]:
    import fcntl
    import select

    from agent.lean import linux_sandbox

    read_fd, write_fd = os.pipe()
    popen = None
    try:
        # stdin is a pipe only this backend can write to: its end (EOF) ends the holder, even after a crash.
        popen = subprocess.Popen(linux_sandbox.network_holder(write_fd), pass_fds=(write_fd,),
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
        os.close(write_fd)
        write_fd = -1
        data, deadline = b"", time.monotonic() + 5
        while time.monotonic() < deadline:
            if not select.select([read_fd], [], [], max(0.0, deadline - time.monotonic()))[0]:
                break
            chunk = os.read(read_fd, 4096)
            if not chunk:
                break
            data += chunk
        info = json.loads(data.decode() or "{}")
        pid, inode = int(info["child-pid"]), int(info["net-namespace"])
        if not inode or _net_inode(pid) != inode:
            raise RuntimeError("the network holder isn't running")
        # Open the network namespace once and check it is the holder's; its owning user namespace comes from that
        # descriptor (NS_GET_USERNS), not from the pid. From here on commands use these descriptors, so a reused pid
        # can't point them anywhere else (security review of #414).
        net_fd = os.open(f"/proc/{pid}/ns/net", os.O_RDONLY | os.O_CLOEXEC)
        try:
            if os.fstat(net_fd).st_ino != inode or popen.poll() is not None:
                raise RuntimeError("the network holder changed while it was opened")
            user_fd = fcntl.ioctl(net_fd, _NS_GET_USERNS)
            os.set_inheritable(user_fd, False)
        except Exception:
            os.close(net_fd)
            raise
        _remember(popen, "sandbox network")
        return {"popen": popen, "pid": pid, "inode": inode, "fds": (user_fd, net_fd)}
    except Exception:
        logger.debug("Shared sandbox network unavailable; commands get one each", exc_info=True)
        if popen is not None:
            if popen.stdin is not None:
                popen.stdin.close()  # the holder's lifeline: closing it ends the holder by itself
            _kill_group(popen, grace=1.0)
        return None
    finally:
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)


def _end_network(held: dict[str, Any]) -> None:
    forwards = held.pop("forwards", None)
    if forwards is not None:
        forwards.close()
    for fd in held.get("fds", ()):
        try:
            os.close(fd)
        except OSError:
            pass
    popen = held["popen"]
    if popen.stdin is not None:
        try:
            popen.stdin.close()  # the holder ends by itself on EOF
        except OSError:
            pass
    if popen.poll() is None:
        _kill_group(popen, grace=1.0)


def session_network(session_id: str) -> Optional[tuple[int, int]]:
    """Fresh copies of the descriptors (user, network) of this chat's loopback-only network, which the caller
    closes once its command started. None (no chat, or it can't be set up): the command gets a network of its own."""
    if not session_id or os.name != "posix" or not shutil.which("nsenter"):
        return None
    with _NETWORKS_LOCK:
        held = _NETWORKS.get(session_id)
        if held and held["popen"].poll() is not None:
            _end_network(_NETWORKS.pop(session_id))
            held = None
        if held is None:
            held = _start_network()
            if held is None:
                return None
            _NETWORKS[session_id] = held
        user_fd = os.dup(held["fds"][0])
        try:
            return user_fd, os.dup(held["fds"][1])
        except OSError:
            os.close(user_fd)
            raise


def end_session_networks(session_id: Optional[str] = None) -> None:
    """End one chat's sandbox network (None: all of them). Servers still running in it keep it alive."""
    with _NETWORKS_LOCK:
        for key in [k for k in _NETWORKS if session_id is None or k == session_id]:
            try:
                _end_network(_NETWORKS.pop(key))
            except Exception:
                logger.debug("Ending sandbox network failed", exc_info=True)


# ── the user's browser reaches a chat's dev server (owner-approved, 16 December 2026) ─────────────────
# One way only: a listener on this PC's 127.0.0.1 hands each connection to a helper inside the chat network,
# which connects to the server there and passes the connected socket back (SCM_RIGHTS); the backend then copies
# bytes both ways. Nothing in the sandbox gets a route out. The helper joins the network by the held descriptors.
# Host ports come only from one dedicated range, so the sandbox can never take a port the owner uses (his model
# and lab servers, EchoSpeak, an OAuth callback, a dev server he starts later); reserved and busy ones are skipped
# and the result names the real address. Security review of ba64625: teardown that really stops listening, limits
# (ports and connections per chat), and one reply channel per helper request.
FORWARD_RANGE = (41000, 41999)
MAX_FORWARDED_PORTS = 8
MAX_FORWARD_CONNECTIONS = 64
_RESERVED_PORTS = frozenset({8080, 8081, 11434, *range(8094, 8097), *range(8797, 8803), *range(8810, 8820)})
# Requests arrive on one socket; each carries its own reply socket, so a late or lost reply can't reach the wrong
# request, and slow connects run in threads, so they don't hold up the others.
_HELPER = r"""
import json, socket, sys, threading
rpc = socket.socket(fileno=int(sys.argv[1]))

def ports():
    found = set()
    for name in ("tcp", "tcp6"):
        try:
            rows = open("/proc/self/net/" + name).read().splitlines()[1:]
        except OSError:
            continue
        found.update(int(r.split()[1].rsplit(":", 1)[1], 16) for r in rows if r.split()[3] == "0A")
    return sorted(found)[:64]

def connect(port, reply):
    conn = None
    for host in ("127.0.0.1", "::1"):
        try:
            conn = socket.create_connection((host, port), timeout=3)
            break
        except OSError:
            pass
    try:
        if conn is None:
            reply.send(b"err")
        else:
            socket.send_fds(reply, [b"ok"], [conn.fileno()])
    except OSError:
        pass
    for sock in (conn, reply):
        if sock is not None:
            sock.close()

while True:
    try:
        msg, fds, _, _ = socket.recv_fds(rpc, 64, 1)
    except OSError:
        break
    if not msg:
        break
    if not fds:
        continue
    reply = socket.socket(fileno=fds[0])
    if msg == b"ports":
        try:
            reply.send(json.dumps(ports()).encode())
        except OSError:
            pass
        reply.close()
    elif msg.startswith(b"connect "):
        threading.Thread(target=connect, args=(int(msg.split()[1]), reply), daemon=True).start()
    else:
        reply.close()
"""


def _echospeak_ports() -> set[int]:
    ports = set()
    try:
        ports.add(int(getattr(getattr(config, "api", None), "port", 0) or 0))
    except (TypeError, ValueError):
        pass
    try:
        from agent import endpoint_file

        ports.add(int((endpoint_file.read_endpoint() or {}).get("port") or 0))
    except Exception:
        pass
    return ports - {0}


def _port_free(port: int) -> bool:
    import socket

    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family) as probe:
                probe.settimeout(0.3)
                if probe.connect_ex((host, port)) == 0:
                    return False  # something on this PC answers there
        except OSError:
            continue
    return True


# Host ports the forwarders hold now. They are skipped without a probe: probing one would be accepted and forwarded
# into a chat as a real connection (seen in the sealed suite, where it took the only connection slot).
_FORWARDED_HOST_PORTS: set[int] = set()


def host_port_for(port: int, skip: Iterable[int] = ()) -> int:
    """A port on this PC's 127.0.0.1 for a chat server on ``port``: always from FORWARD_RANGE, never reserved, never
    EchoSpeak's own, never one something answers on. 0 when the range is full."""
    blocked = _RESERVED_PORTS | _echospeak_ports() | set(_FORWARDED_HOST_PORTS) | set(skip)
    for candidate in range(FORWARD_RANGE[0], FORWARD_RANGE[1] + 1):
        if candidate >= 1024 and candidate not in blocked and _port_free(candidate):
            return candidate
    return 0


def _close_listener(listener: Any) -> None:
    """Stop listening for real: close() alone leaves the port open while another thread waits in accept()."""
    import socket

    try:
        _FORWARDED_HOST_PORTS.discard(listener.getsockname()[1])
    except OSError:
        pass

    try:
        listener.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        listener.close()
    except OSError:
        pass


class ChatForwards:
    """One chat's forwarders: host 127.0.0.1:H (H in FORWARD_RANGE) -> the chat network's port, while a server runs."""

    def __init__(self, session_id: str, fds: tuple[int, int], *, watch: bool = True) -> None:
        import socket

        self.session_id = session_id
        self.fds = fds
        self.send_lock = threading.Lock()  # held only to put one request on the socket
        self.sync_lock = threading.Lock()  # the result and the watcher don't both add a port
        self.ports: dict[int, tuple[int, Any]] = {}  # chat port -> (host port, listening socket)
        self.skipped = 0  # ports past MAX_FORWARDED_PORTS at the last check
        self.connections = 0
        self.conn_lock = threading.Lock()
        self.closed = False
        self.rpc, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            argv, keep = self._helper_command(child.fileno())
            self.helper = subprocess.Popen(argv, pass_fds=keep, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, start_new_session=True)
        finally:
            child.close()
        _remember(self.helper, "sandbox port forwarder")
        if watch:
            threading.Thread(target=self._watch, name="chat-forwards", daemon=True).start()

    def _helper_command(self, child_fd: int) -> tuple[list[str], tuple[int, ...]]:
        import sys

        user_fd, net_fd = self.fds
        # The packaged backend is a PyInstaller program that can't run `-c`; it runs the helper behind its own
        # flag (apps/desktop/backend/echospeak_backend.py), as it does --workbench-shell (review r2 of #428).
        helper = ["--sandbox-port-helper"] if getattr(sys, "frozen", False) else ["-I", "-c", _HELPER]
        return ([shutil.which("nsenter") or "nsenter", f"--user=/proc/self/fd/{user_fd}",
                 f"--net=/proc/self/fd/{net_fd}", "--preserve-credentials", sys.executable, *helper,
                 str(child_fd)], (user_fd, net_fd, child_fd))

    def _ask(self, message: bytes, timeout: float = 5.0) -> tuple[bytes, list[int]]:
        """One request with its own reply socket: a reply that comes too late is dropped with that socket."""
        import socket

        mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            with self.send_lock:
                socket.send_fds(self.rpc, [message], [theirs.fileno()])
            theirs.close()
            mine.settimeout(timeout)
            data, fds, _, _ = socket.recv_fds(mine, 4096, 1)
            return data, fds
        finally:
            theirs.close()
            mine.close()

    def sync(self) -> dict[int, int]:
        """Forward ports listening in the chat network (at most MAX_FORWARDED_PORTS), drop the ones that stopped.
        Returns chat port -> host port."""
        with self.sync_lock:
            if self.closed:
                return {}
            return self._sync()

    def _sync(self) -> dict[int, int]:
        import socket

        listening = set(json.loads(self._ask(b"ports")[0] or b"[]"))
        for port in [p for p in self.ports if p not in listening]:
            _close_listener(self.ports.pop(port)[1])
        waiting = sorted(listening - set(self.ports))
        room = max(0, MAX_FORWARDED_PORTS - len(self.ports))
        self.skipped = max(0, len(waiting) - room)
        for port in waiting[:room]:
            tried: set[int] = set()
            while True:
                host = host_port_for(port, skip=tried)
                if not host:
                    break
                listener = socket.socket()
                try:
                    listener.bind(("127.0.0.1", host))  # this PC's loopback only, never every address
                    listener.listen(64)
                except OSError:
                    listener.close()
                    tried.add(host)
                    continue
                self.ports[port] = (host, listener)
                _FORWARDED_HOST_PORTS.add(host)
                threading.Thread(target=self._accept, args=(port, listener), name="chat-forward", daemon=True).start()
                break
        return {port: host for port, (host, _) in self.ports.items()}

    def _accept(self, port: int, listener: Any) -> None:
        while not self.closed:
            try:
                client, _ = listener.accept()
            except OSError:
                return
            with self.conn_lock:
                full = self.connections >= MAX_FORWARD_CONNECTIONS
                if not full:
                    self.connections += 1
            if full:
                client.close()
                continue
            threading.Thread(target=self._serve, args=(port, client), name="chat-forward-conn", daemon=True).start()

    def _serve(self, port: int, client: Any) -> None:
        import socket

        try:
            try:
                data, fds = self._ask(f"connect {port}".encode())
            except OSError:
                data, fds = b"", []
            if data != b"ok" or not fds:
                for fd in fds:
                    os.close(fd)
                client.close()
                return
            inside = socket.socket(fileno=fds[0])
            inside.setblocking(True)  # the helper connected with a timeout, which left the shared socket non-blocking
            other = threading.Thread(target=_pump, args=(inside, client), daemon=True)
            other.start()
            _pump(client, inside)
            other.join()
        finally:
            with self.conn_lock:
                self.connections -= 1

    def _watch(self) -> None:
        """Keep forwarding while one of the chat's sandbox servers runs; then close."""
        while not self.closed:
            time.sleep(1.0)
            alive = [p for p in session_processes(self.session_id) if p.server and p.chat_network and _process_alive(p)]
            try:
                if alive:
                    self.sync()
                else:
                    self.close_ports()
            except Exception:
                logger.debug("Sandbox port forwarding check failed", exc_info=True)

    def close_ports(self) -> None:
        with self.sync_lock:
            for _, listener in list(self.ports.values()):
                _close_listener(listener)
            self.ports.clear()

    def close(self) -> None:
        self.closed = True
        self.close_ports()
        try:
            self.rpc.close()
        except OSError:
            pass
        if self.helper.poll() is None:
            _kill_group(self.helper, grace=1.0)


def _pump(src: Any, dst: Any) -> None:
    import socket

    try:
        while chunk := src.recv(65536):
            dst.sendall(chunk)
    except OSError:
        pass
    for sock in (src, dst):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    try:
        src.close()
    except OSError:
        pass


def session_forwards(session_id: str) -> Optional[ChatForwards]:
    """This chat's forwarders (started on first use), or None when the chat has no sandbox network."""
    with _NETWORKS_LOCK:
        held = _NETWORKS.get(session_id)
        if not session_id or held is None or held["popen"].poll() is not None:
            return None
        if held.get("forwards") is None:
            try:
                held["forwards"] = ChatForwards(session_id, held["fds"])
            except Exception:
                logger.debug("Sandbox port forwarding unavailable", exc_info=True)
                return None
        return held["forwards"]


def browser_urls(session_id: str, tries: int = 1) -> list[str]:
    """Addresses on this PC that reach the chat's sandbox servers (asks the chat network, then forwards)."""
    forwards = session_forwards(session_id)
    if forwards is None:
        return []
    mapping: dict[int, int] = {}
    for attempt in range(tries):
        try:
            mapping = forwards.sync()
        except Exception:
            logger.debug("Sandbox port forwarding failed", exc_info=True)
            return []
        if mapping or attempt == tries - 1:
            break
        time.sleep(0.5)
    urls = [f"http://127.0.0.1:{host} (port {port} inside the sandbox)" for port, host in sorted(mapping.items())]
    if forwards.skipped:
        urls.append(f"{forwards.skipped} more listening port(s) not forwarded: at most {MAX_FORWARDED_PORTS} per chat")
    return urls


# ── processes left behind by a crash ─────────────────────────────────────
# Each command runs in its own session, so a backend that crashes leaves them running, and the in-memory
# process list that could stop them is gone. Every host or bubblewrap process is recorded here (pid and the
# kernel's start time, so a recycled pid never matches); the next start of this backend ends what is still
# running from the last one (reap_orphans). POSIX only: Windows keeps its old behaviour.
_REGISTRY_LOCK = threading.Lock()


def _registry() -> Path:
    return Path(DATA_DIR) / "lean" / "processes" / "running.json"


def _start_time(pid: int) -> str:
    """The kernel's start time of ``pid`` (field 22 of /proc/<pid>/stat), or '' if it isn't running."""
    try:
        # Bytes: a process picks its own name (comm), and it need not be UTF-8 (review r5 of #414, L4).
        stat = Path(f"/proc/{pid}/stat").read_bytes()
        return stat.rsplit(b")", 1)[1].split()[19].decode("ascii")
    except (OSError, IndexError, ValueError):
        return ""


def _load_registry() -> dict[str, dict[str, str]]:
    try:
        data = json.loads(_registry().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember(popen: subprocess.Popen, command: str) -> None:
    if os.name != "posix":
        return
    start = _start_time(popen.pid)
    if not start:
        return
    with _REGISTRY_LOCK:
        live = {pid: row for pid, row in _load_registry().items() if _start_time(int(pid)) == row.get("start")}
        live[str(popen.pid)] = {"start": start, "command": command[:160]}
        try:
            _registry().parent.mkdir(parents=True, exist_ok=True)
            _registry().write_text(json.dumps(live), encoding="utf-8")
        except OSError:
            logger.debug("Could not record process {}", popen.pid, exc_info=True)


def reap_orphans() -> list[dict[str, str]]:
    """At startup: end the process groups a previous run of this backend left running. Returns what was ended."""
    if os.name != "posix":
        return []
    with _REGISTRY_LOCK:
        rows = _load_registry()
        ended = []
        for pid, row in rows.items():
            if _start_time(int(pid)) != row.get("start"):
                continue  # gone, or the pid now belongs to something else
            for sig in (15, 9):
                try:
                    os.killpg(int(pid), sig)
                except OSError:
                    break
                if sig == 15:
                    time.sleep(1.0)
            ended.append({"pid": pid, "command": row.get("command", "")})
        try:
            _registry().unlink()
        except OSError:
            pass
    if ended:
        logger.warning("Ended {} command(s) left running by EchoSpeak's last run: {}", len(ended),
                       "; ".join(r["command"][:60] for r in ended))
    return ended


def _read(path: Optional[Path], chars: int = 0) -> str:
    try:
        data = path.read_text(encoding="utf-8", errors="replace") if path else ""
    except OSError:
        return ""
    return data[-chars:] if chars else data


def _last_line(path: Optional[Path]) -> str:
    """The newest non-empty output line, for the live line under a running command."""
    for line in reversed(_read(path, 2000).splitlines()):
        line = line.strip()
        if line:
            return line[:140]
    return ""


# ── background processes ────────────────────────────────────────────────
@dataclass
class BackgroundProcess:
    id: str
    command: str
    cwd: str
    mode: str
    log_path: Path
    err_path: Optional[Path] = None
    started_at: float = field(default_factory=time.time)
    popen: Optional[subprocess.Popen] = None
    container_pid: str = ""
    sandbox: Optional[DockerSandbox] = None
    final_output: Optional[str] = None
    final_code: Optional[int] = None
    # Sandbox internet was switched on for it ("ask" policy): off again once it ends.
    network: bool = False
    # Who it belongs to (C3). `owner` is the Stop event of the turn that started it: when that turn is stopped,
    # its own work stops too. A server (a dev server or watcher, or anything started with process_start) is
    # kept running and reported instead, and stops only when asked (stop_servers).
    owner: Optional[threading.Event] = field(default=None, repr=False)
    session_id: str = ""
    server: bool = False
    # Runs in the chat's loopback-only sandbox network: later sandbox commands reach it, this PC's browser doesn't.
    chat_network: bool = False
    # It had internet through "Always on"; what it prints is outside text (it is known to fetch, or the call asked for
    # the internet); or it was kept offline because the request already held outside text (_outside_text_read).
    online: bool = False
    outside: bool = False
    kept_offline: bool = False


_PROCESSES: dict[str, BackgroundProcess] = {}


def process_command(process_id: str) -> str:
    """The command a background process was started with ("" if unknown): the secrets mask checks it for
    process_output, whose arguments hold only the process_id (#327)."""
    proc = _PROCESSES.get(str(process_id or ""))
    return proc.command if proc is not None else ""


CLOSING_GRACE_SECONDS = 1.0


def _kill_group(popen: subprocess.Popen, grace: float = 3.0) -> None:
    """Stop a process and everything it started. POSIX: SIGTERM to the group, then after the grace period
    SIGKILL to the group, not just the leader: a child that ignores SIGTERM used to outlive its leader.
    While EchoSpeak closes, the grace is short: the turn's reply still has to be saved (api/server.py)."""
    if stop.closing():
        grace = min(grace, CLOSING_GRACE_SECONDS)
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(popen.pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return
    try:
        os.killpg(popen.pid, 15)
    except OSError:
        popen.terminate()
    try:
        popen.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(popen.pid, 9)
    except OSError:
        pass  # the group is already gone
    try:
        popen.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass


def process_state(process_id: str, session_id: str) -> Optional[tuple[bool, str]]:
    """(still running, recent output) of a process this session started; None when there is no such process."""
    proc = _PROCESSES.get(str(process_id or ""))
    if proc is None or proc.session_id != session_id:
        return None
    try:
        return _process_alive(proc), _tail(proc)
    except Exception:
        logger.debug("Reading the state of process {} failed", proc.id, exc_info=True)
        return None


def job_running(session_id: str, process_id: str = "", servers: bool = False) -> str:
    """The command of a background job of this session (or this one) that still runs and will end; '' without one.
    `servers`: one that never ends will do too. A sleep that moved to the background is no job: it would wait for
    itself."""
    from agent.lean import stuck

    try:
        return next((p.command for p in session_processes(session_id)
                     if (servers or not p.server) and p.id == (process_id or p.id)
                     and not stuck.sleeps_then_looks(p.command) and _process_alive(p)), "")
    except Exception:
        logger.debug("Looking for a running job failed", exc_info=True)
        return ""


def _owner() -> tuple[Optional[threading.Event], str]:
    """The running turn's Stop event and session, for a process it starts (None and '' outside a turn)."""
    from agent.lean import progress

    try:
        from agent.tools import _tool_execution_context

        session = str((_tool_execution_context.get() or {}).get("session_id") or "")
    except Exception:
        session = ""
    return progress.cancel_event(), session


def stop_cancelled_processes() -> dict[str, Any]:
    """After a Stop: end the stopped turns' own background work and list their servers, which keep running.

    Called by the cancel routes, Stop everything and the loop when a turn ends stopped. Processes of turns
    that weren't stopped are untouched.
    """
    own, servers = [], []
    for proc in list(_PROCESSES.values()):
        if proc.owner is None or not proc.owner.is_set() or not _process_alive(proc):
            continue
        if proc.server:
            servers.append({"id": proc.id, "command": proc.command, "cwd": proc.cwd, "started_at": proc.started_at})
            continue
        own.append(proc)
    return {"stopped": _stop_each(own), "servers_running": servers}


def stop_servers(session_id: str = "") -> list[str]:
    """The explicit way to end servers that Stop left running: those of one chat, or all of them."""
    return _stop_each([proc for proc in list(_PROCESSES.values())
                       if proc.server and (not session_id or proc.session_id == session_id) and _process_alive(proc)])
_PROC_DIR = Path(DATA_DIR) / "lean" / "processes"


def _process_dir(session_id: str) -> Path:
    digest = hashlib.sha256(session_id.encode()).hexdigest()
    return _PROC_DIR / digest


def _process_alive(proc: BackgroundProcess) -> bool:
    if proc.mode == "host":
        return proc.popen is not None and proc.popen.poll() is None
    if proc.final_output is not None or not proc.sandbox:
        return False
    code, out = proc.sandbox.exec(f"kill -0 {proc.container_pid} 2>/dev/null && echo alive", "/work", 10)
    return "alive" in out


def _exit_code(proc: BackgroundProcess) -> Optional[int]:
    if proc.mode == "host":
        return proc.popen.poll() if proc.popen is not None else None
    if proc.final_output is not None or not proc.sandbox:
        return proc.final_code
    _, out = proc.sandbox.exec(f"cat /tmp/es-proc-{proc.id}.exit 2>/dev/null", "/work", 10)
    try:
        return int(out.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return None


def _tail(proc: BackgroundProcess, chars: int = 6000) -> str:
    """Recent stdout, then recent stderr under its own label."""
    if proc.final_output is not None:
        return proc.final_output[-chars:]
    if proc.mode == "host":
        out, err = _read(proc.log_path, chars), _read(proc.err_path, chars // 3)
    else:
        _, out = proc.sandbox.exec(f"tail -c {chars} /tmp/es-proc-{proc.id}.log 2>/dev/null", "/work", 15)
        _, err = proc.sandbox.exec(f"tail -c {chars // 3} /tmp/es-proc-{proc.id}.err 2>/dev/null", "/work", 15)
    out, err = out.strip(), err.strip()
    return out + (f"\n[stderr]\n{err}" if err else "")


def session_processes(session_id: str) -> list[BackgroundProcess]:
    return [proc for proc in list(_PROCESSES.values()) if proc.session_id == session_id]


def clear_session_processes(session_id: str) -> None:
    end_session_networks(session_id)
    for proc in session_processes(session_id):
        for path in (proc.log_path, proc.err_path):
            if path.parent == _PROC_DIR:
                path.unlink(missing_ok=True)
        _PROCESSES.pop(proc.id, None)
    folder = _process_dir(session_id)
    if folder.is_dir() and not folder.is_symlink():
        for path in folder.iterdir():
            if re.fullmatch(r"[a-f0-9]{8}\.(?:log|err)", path.name):
                path.unlink(missing_ok=True)
        if not any(folder.iterdir()):
            folder.rmdir()


def _running() -> list[BackgroundProcess]:
    return [proc for proc in _PROCESSES.values() if _process_alive(proc)]


def _release_network(proc: BackgroundProcess) -> None:
    """Close the sandbox's internet again once the last command that needed it ended."""
    if not proc.network:
        return
    proc.network = False
    if proc.sandbox:
        proc.final_code = _exit_code(proc)
        proc.final_output = _tail(proc)
        proc.sandbox.remove_container()


def stop_all_processes() -> None:
    _stop_each(list(_PROCESSES.values()))
    end_session_networks()


def _stop_each(procs: list[BackgroundProcess]) -> list[str]:
    """Stop these side by side, so one that ignores SIGTERM doesn't hold up the rest. The ids that were stopped."""
    def one(proc: BackgroundProcess) -> str:
        try:
            _stop(proc)
            return proc.id
        except Exception:
            logger.debug("Stopping process {} failed", proc.id, exc_info=True)
            return ""

    if not procs:
        return []
    with ThreadPoolExecutor(max_workers=min(16, len(procs))) as pool:
        return [stopped for stopped in pool.map(one, procs) if stopped]


def _stop(proc: BackgroundProcess) -> None:
    if proc.mode == "host" and proc.popen is not None and proc.popen.poll() is None:
        _kill_group(proc.popen)  # the whole group: a dev server's children too
    elif proc.mode == "docker" and proc.container_pid and proc.sandbox and proc.final_output is None:
        proc.sandbox.exec(f"kill -TERM -- -{proc.container_pid} 2>/dev/null || kill -TERM {proc.container_pid}", "/work", 15)
    _release_network(proc)


@dataclass
class Launch:
    finished: bool
    code: int = 0
    out: str = ""
    err: str = ""
    proc: Optional[BackgroundProcess] = None
    kept_offline: bool = False  # "Always on", but the request holds outside text and the call didn't ask


# ── tool surface ────────────────────────────────────────────────────────
def working_folder(project_root: str, raw: Any) -> tuple[Optional[Path], str]:
    """The folder a command runs in, or None and why not."""
    from agent.tools import _format_file_tool_roots, _safe_file_path

    value = str(raw or "").strip()
    if project_root and not workspace_roots(project_root):
        return None, "Error: the attached project is not an available workspace folder."
    if not value or value == ".":
        base = project_root or str(getattr(config, "file_tool_root", "") or "")
        path = Path(base) if base else None
        if path is None or not path.exists():
            roots = workspace_roots(project_root)
            path = roots[0] if roots else None
        if path is None:
            return None, "Error: no workspace folder is configured. Attach a project folder or set a workspace root in Settings."
        return path, ""
    target = _safe_file_path(value)
    if target is None:
        return None, f"Error: folder not allowed: {value}. Allowed: {_format_file_tool_roots()}"
    if project_root and not target.resolve().is_relative_to(Path(project_root).resolve()):
        return None, "Error: choose a working directory inside the attached project."
    if not target.exists() or not target.is_dir():
        return None, f"Error: folder not found: {target}"
    return target, ""


class Terminal:
    """Bound to one session's project folder."""

    def __init__(self, project_root: str = "") -> None:
        self.project_root = project_root
        # "docker" (sandbox) or "host"; "auto" resolves to one of them here.
        self.mode = resolved_mode()
        self._said_offline = False  # the reason a command is offline was given in this request (_offline_note)

    def _cwd(self, raw: Any) -> tuple[Optional[Path], str]:
        return working_folder(self.project_root, raw)

    def describe(self) -> str:
        if self.mode == "bwrap":
            roots = ", ".join(str(r) for r in workspace_roots(self.project_root)) or "the project folder"
            network = {
                "on": _ON_UNTIL_OUTSIDE,
                "off": "no internet",
                "ask": "offline by default; set network=true for commands that need the internet (npm/pip install, git clone)",
            }[network_policy()]
            return ("terminal runs bash inside Bubblewrap. Writable workspaces: "
                    f"{roots}. Temporary files and package caches are writable. Other unmasked files may be readable; {network}. "
                    "A server started without network: true answers on 127.0.0.1 to later sandbox commands in this "
                    "chat; its result gives the address the user's browser opens. "
                    "Paths are the same as for the file tools. Only if a task truly needs the whole computer, set "
                    "where=\"host\"; host approval policy applies.")
        if self.mode == "host":
            if os.name != "nt":
                return "terminal runs bash directly on this computer." + self._fallback_note()
            pwsh = bool(shutil.which("pwsh"))
            shell = "PowerShell 7" if pwsh else "Windows PowerShell 5.1"
            chaining = ("&& and ; both chain commands" if pwsh
                        else "chain commands with ; (there is no &&; for 'only if it worked' use: cmd1; if ($?) { cmd2 })")
            return (f"terminal runs {shell} directly on this PC: pipes and $variables work, {chaining}. "
                    f"{_toolchain_note()} {POWERSHELL_EQUIVALENTS}{self._bash_note()}" + self._fallback_note())
        plan = mount_plan(self.project_root)
        mounts = ", ".join(f"{root} -> {target}" for root, target in plan) or "none"
        policy = network_policy()
        network = {
            "on": _ON_UNTIL_OUTSIDE,
            "off": "no internet",
            "ask": "offline by default; set network=true for commands that need the internet (npm/pip install, git clone)",
        }[policy]
        if os.name != "nt":
            return (f"Terminal runs bash in a Docker container ({network}). Workspace mounts: {mounts}. "
                    "Use host workspace paths for file tools. Host commands run separately under host approval policy.")
        return ("terminal runs bash in a Linux sandbox container (Node 22, Python 3, git; "
                f"{network}). Your folders are mounted: {mounts}. "
                "Windows paths in commands are translated automatically. The /work paths exist only inside the "
                "terminal: give file_read, file_write and the other file tools the Windows paths. Only if a task truly needs this PC "
                "(Windows apps, installed tools), set where=\"host\"; host approval policy applies. On this PC commands run "
                f"in PowerShell{self._bash_note(host_only=True)}")

    @staticmethod
    def _bash_note(host_only: bool = False) -> str:
        if not git_bash():
            return "." if host_only else ""
        if host_only:
            return ', or in Git Bash with shell="bash" (the same commands as here).'
        return (' Git Bash is installed too: pass shell="bash" to run bash commands (grep, sed, ls -la, &&, the same '
                "ones the sandbox runs) on this PC; keep PowerShell for Windows things (Get-Process, the registry, "
                "Start-Process).")

    @staticmethod
    def _fallback_note() -> str:
        return (" No sandbox is available, so commands run here instead and each asks the user first (unless "
                "they chose Always allow)." if execution_mode() == "auto" else "")

    def effective_where(self, args: dict[str, Any]) -> str:
        """Use the same destination for policy checks and process launch: "host", "docker" or "bwrap"."""
        return "host" if self.mode == "host" or str(args.get("where") or "").lower() == "host" else self.mode

    @staticmethod
    def shell_for(args: dict[str, Any], where: str) -> str:
        """"bash" when a command on this PC asked for Git Bash and it's installed; '' (PowerShell) otherwise."""
        return "bash" if where == "host" and str(args.get("shell") or "").lower() == "bash" and git_bash() else ""

    def _checkpoint_redirects(self, command: str, cwd: Path) -> None:
        """Back up files the command overwrites via redirection, so undo covers them like file_write."""
        targets = redirect_targets(command)
        if not targets:
            return
        from agent.checkpoints import create_checkpoint

        for raw in targets[:6]:
            path = Path(os.path.expanduser(raw))
            path = path if path.is_absolute() else cwd / path
            if path.is_file() and any(_is_within(path.resolve(), root) for root in workspace_roots(self.project_root) or [cwd]):
                create_checkpoint(str(path), reason="before_terminal_write")

    def _launch(self, command: str, cwd: Path, wait: int, where: str, *, network: bool = False, shell: str = "") -> Launch:
        proc_id = uuid.uuid4().hex[:8]
        if where in {"host", "bwrap"}:
            owner, session = _owner()
            folder = _process_dir(session) if session else _PROC_DIR
            folder.mkdir(parents=True, exist_ok=True)
            log, err = folder / f"{proc_id}.log", folder / f"{proc_id}.err"
            confine = workspace_roots(self.project_root) if where == "bwrap" else None
            # A bwrap command is a local process like a host one (same logs, same stop). Without network=true it
            # joins the chat's loopback-only network, so a server started by one command answers the next one.
            # No chat (session ''): a network of its own, never one shared with other session-less calls.
            netns = session_network(session) if where == "bwrap" and not network and session else None
            try:
                popen = _host_launch(command, cwd, log, err, shell, confine=confine, network=network, netns=netns)
            finally:
                for fd in netns or ():
                    os.close(fd)
            from agent.coordination import note_launch

            note_launch(popen.pid, where=where, command=command, log=log, err=err, network=bool(network))
            # Wait in short slices, showing the newest output line under the step as it runs.
            from agent.lean import progress

            deadline = time.monotonic() + wait
            stopped = False
            while True:
                try:
                    code = popen.wait(timeout=max(0.05, min(0.6, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if progress.stop_requested():
                        # Stop ends the command now (C3): it used to run on for up to 900 s, then carry on
                        # in the background.
                        _kill_group(popen)
                        code, stopped = popen.returncode if popen.returncode is not None else -15, True
                        break
                    if time.monotonic() >= deadline:
                        proc = BackgroundProcess(id=proc_id, command=command, cwd=str(cwd), mode="host", log_path=log,
                                                 err_path=err, popen=popen, owner=owner, session_id=session,
                                                 chat_network=bool(netns))
                        return Launch(False, proc=proc)
                    latest = _last_line(log) or _last_line(err)
                    if latest:
                        progress.report(latest)
            out, error = _read(log), _read(err)
            for path in (log, err):
                try:
                    path.unlink()
                except OSError:
                    pass
            if stopped:
                error = (error + "\n" if error else "") + (
                    "EchoSpeak closed" if stop.closing() else "Stopped by the user") + ": the command and everything it started were ended."
            return Launch(True, code, out, error)
        plan = mount_plan(self.project_root)
        workdir = to_container_path(cwd, plan) or "/work"
        temporary = network and network_policy() != "on"
        sandbox = _SANDBOX.for_workspace(plan, network=network, temporary=temporary)
        ok, detail = sandbox.ensure_container(plan)
        if not ok:
            return Launch(True, 125, "", f"Docker sandbox unavailable: {detail}")
        try:
            finished, code, out, error = sandbox.launch(translate_windows_paths(command, plan), workdir, wait, proc_id)
        except Exception:
            if temporary:
                sandbox.remove_container()
            raise
        if finished and temporary:
            sandbox.remove_container()
        if finished:
            return Launch(True, code, out, error)
        owner, session = _owner()
        proc = BackgroundProcess(id=proc_id, command=command, cwd=str(cwd), mode="docker",
                                 log_path=Path(f"/tmp/es-proc-{proc_id}.log"), container_pid=str(code), sandbox=sandbox, network=temporary,
                                 owner=owner, session_id=session)
        return Launch(False, proc=proc)

    def _start(self, command: str, args: dict[str, Any], wait: int) -> tuple[Optional[Launch], str, Path, str]:
        """Shared checks and launch. Returns (launch, error, cwd, where)."""
        problem = routing_argument_problem(command)
        if problem:
            return None, problem, Path("."), ""
        if _NEVER.search(command):
            return None, "Refused: that command can damage the system (disk, boot, or OS-level destruction) and is never run.", Path("."), ""
        problem = interactive_problem(command)
        if problem:
            return None, f"Error: not run, because {problem}.", Path("."), ""
        cwd, error = self._cwd(args.get("cwd"))
        if error:
            return None, error, Path("."), ""
        where = self.effective_where(args)
        if where != "bwrap" and os.getenv("ECHOSPEAK_TERMINAL_REQUIRE_SANDBOX") == "1":
            return None, "Error: not run. This evaluation requires the Linux sandbox.", cwd, where
        if where == "host" and str(args.get("shell") or "").lower() == "bash" and os.name == "nt" and not git_bash():
            return None, ("Error: not run. Git Bash isn't installed on this PC, so bash commands can't run here. Write "
                          "it for PowerShell instead. " + POWERSHELL_EQUIVALENTS), cwd, where
        from agent.lean import web_commands

        want_net = kept_offline = False
        setting = network_policy() if where != "host" else ""
        if setting == "on" and _outside_text_read():
            # "Always on" also respects outside text: from here it works like "Ask first" (the card is the Rule of Two's).
            setting, kept_offline = "ask", not args.get("network")
        if where == "bwrap":
            from agent.lean import linux_sandbox

            ok, detail = linux_sandbox.available()
            if not ok:
                # Never fall back to running unconfined: the owner (or Auto) chose the sandbox.
                return None, (f"Error: not run, because the Linux sandbox can't start: {detail}. Tell the user; they can "
                              "install bubblewrap, or switch Terminal to This PC in Settings > Terminal (each command "
                              "then asks first)."), cwd, where
            if args.get("network") and setting == "off":
                return None, "Error: internet access is turned off for the sandbox in Settings > Terminal.", cwd, where
            want_net = setting == "on" or (bool(args.get("network")) and setting == "ask")
        if where == "docker":
            if args.get("network") and setting == "off":
                return None, "Error: internet access is turned off for the sandbox in Settings > Terminal.", cwd, where
            want_net = setting == "on" or (setting == "ask" and bool(args.get("network")))
        self._checkpoint_redirects(command, cwd)
        launch = self._launch(command, cwd, wait, where, network=want_net, shell=self.shell_for(args, where))
        launch.kept_offline = kept_offline
        online = want_net and setting == "on"
        outside = online and (bool(args.get("network")) or web_commands.fetches(command))
        if outside:
            self._brought_outside_text()
        if launch.proc is not None:
            launch.proc.online, launch.proc.outside, launch.proc.kept_offline = online, outside, kept_offline
        return launch, "", cwd, where

    @staticmethod
    def _brought_outside_text() -> None:
        """Tell the toolbox that this result can hold text from the internet (ToolResult.outside)."""
        from agent.tools import _tool_execution_context

        context = _tool_execution_context.get()
        if context is not None:
            context["brought_outside_text"] = True

    def _offline_note(self, kept_offline: bool, failed: bool, text: str) -> str:
        """Why a command had no internet: the first time, and whenever one fails or its output says so."""
        if not kept_offline or not (failed or not self._said_offline or any(p in text.lower() for p in _NO_INTERNET)):
            return ""
        self._said_offline = True
        servers = [p.id for p in _running() if p.online and p.server and p.session_id == _owner()[1]]
        return OFFLINE_NOTE + (f" It can't reach a server started with internet either ({', '.join(servers)}): stop it and "
                               "start it again, or ask with network=true." if servers else "")

    def _background(self, launch: Launch, wait: int, label: str, cwd: Path, *, server: bool) -> str:
        """A command still running after its wait: keep it as a background process (or stop it if too many)."""
        proc = launch.proc
        assert proc is not None
        running = _running()
        if len(running) >= MAX_BACKGROUND:
            so_far = _tail(proc, 3000)
            _stop(proc)
            others = ", ".join(f"{p.id} ({p.command[:40]})" for p in running if p.session_id == proc.session_id)
            return (f"[stopped after {wait}s · {label} · {cwd}]\n{_clip(so_far, 3000) or '(no output)'}\n"
                    f"It was stopped because {len(running)} background processes are already running: {others}. "
                    "It ran part way, so check what it did first. Then stop ones you no longer need with process_stop "
                    "and try again.")
        proc.server = server  # servers outlive a Stop and are reported; other background work stops with its turn
        _PROCESSES[proc.id] = proc
        so_far = _clip(_tail(proc, 4000), 4000) or "(no output yet)"
        headline = ("started in the background (it keeps running)" if server
                    else f"still running after {wait}s, so it keeps going in the background")
        reach = ""
        if server and proc.chat_network:
            urls = browser_urls(proc.session_id, tries=4)
            reach = (" It answers on 127.0.0.1 to your later sandbox terminal commands in this chat (check it with curl)."
                     + (f" Your browser can open it at {'; '.join(urls)}. Give the user that address."
                        if urls else " It isn't listening on a port yet; process_output shows the browser address once it is."))
        note = self._offline_note(launch.kept_offline, False, so_far)
        return (f"[{headline} · process {proc.id} · {label} · {cwd}]\nOutput so far:\n{so_far}\n"
                f"Check on it with process_output (process_id={proc.id}); stop it with process_stop. "
                "Don't start it again." + reach + (f"\n{note}" if note else ""))

    def run(self, args: dict[str, Any]) -> str:
        command = str(args.get("command") or args.get("cmd") or "").strip()
        if not command:
            return "Error: command is empty."
        if str(args.get("background") or "").lower() in {"true", "1", "yes"}:
            return self.process_start({**args, "command": command})
        server = is_long_running(command)
        # A server never finishes: look at its first output, then let it run.
        wait = SERVER_WAIT if server and not args.get("timeout") else _timeout(args.get("timeout"), 120)
        started = time.perf_counter()
        launch, error, cwd, where = self._start(command, args, wait)
        if launch is None:
            return error
        label = "this PC" if where == "host" else "sandbox"
        if not launch.finished:
            return self._background(launch, wait, label, cwd, server=server)
        elapsed = time.perf_counter() - started
        status = "ok" if launch.code == 0 else f"exit code {launch.code}"
        # The loop saves long output whole behind a read_output handle (agent/lean/tool_outputs.py).
        body = _clip(launch.out.strip(), 400_000) or ("(no output)" if not launch.err.strip() else "")
        if launch.err.strip():
            body = (body + "\n" if body else "") + "[stderr]\n" + _clip(launch.err.strip(), 6000)
        hint = (failure_hint(launch.code, launch.out + "\n" + launch.err, where, command, self.shell_for(args, where),
                             cwd=str(cwd))
                if launch.code != 0 else (launcher_note(command, launch.code, launch.out, launch.err, where)
                                          or (tmp_note(command, where, workspace_roots(self.project_root))
                                              if where == "bwrap" else "")))
        if note := self._offline_note(launch.kept_offline, launch.code != 0, body):
            hint = note if not hint or hint.startswith("Hint: no internet") else f"{hint}\n{note}"
        return f"[{status} · {elapsed:.1f}s · {label} · {cwd}]\n{body}" + (f"\n{hint}" if hint else "")

    def process_start(self, args: dict[str, Any]) -> str:
        command = str(args.get("command") or "").strip()
        if not command:
            return "Error: command is empty."
        try:
            wait = max(1, min(int(args.get("wait_seconds") or 3), 60))
        except (TypeError, ValueError):
            wait = 3
        launch, error, cwd, where = self._start(command, args, wait)
        if launch is None:
            return error
        label = "this PC" if where == "host" else "sandbox"
        if not launch.finished:
            return self._background(launch, wait, label, cwd, server=True)
        output = (launch.out.strip() + (f"\n[stderr]\n{launch.err.strip()}" if launch.err.strip() else "")).strip()
        ending = (launcher_note(command, launch.code, launch.out, launch.err, where)
                  or "It already finished, so there is nothing running to check on.")
        if note := self._offline_note(launch.kept_offline, launch.code != 0, output):
            ending += f"\n{note}"
        return (f"[exited with code {launch.code} within {wait}s · {label} · {cwd}]\n{_clip(output, 6000) or '(no output)'}\n"
                + ending)

    def process_output(self, args: dict[str, Any]) -> str:
        proc = _PROCESSES.get(str(args.get("process_id") or args.get("id") or ""))
        if proc is None or proc.session_id != _owner()[1]:
            return "Error: no process with that process_id in this session."
        if _process_alive(proc):
            state = f"still running ({int(time.time() - proc.started_at)}s so far)"
        else:
            code = _exit_code(proc)
            state = "finished" + (" (ok)" if code == 0 else f" with exit code {code}" if code is not None else "")
            _release_network(proc)
        urls = browser_urls(proc.session_id) if proc.chat_network and proc.server and _process_alive(proc) else []
        reach = f"\nYour browser can open it at {'; '.join(urls)}." if urls else ""
        if proc.outside:
            self._brought_outside_text()
        shown = _clip(_tail(proc), 6000)
        note = self._offline_note(proc.kept_offline, not _process_alive(proc) and bool(_exit_code(proc)), shown)
        return (f"Process {proc.id} is {state}: {proc.command}\nRecent output:\n"
                f"{shown or '(no output)'}{reach}" + (f"\n{note}" if note else ""))

    def process_stop(self, args: dict[str, Any]) -> str:
        proc = _PROCESSES.get(str(args.get("process_id") or args.get("id") or ""))
        if proc is None or proc.session_id != _owner()[1]:
            return "Error: no process with that process_id in this session."
        _stop(proc)
        return f"Stopped process {proc.id}."

    def tools(self) -> list[NativeTool]:
        return [
            NativeTool(
                name="terminal",
                description=(
                    "Run a program: builds, tests, git, package managers, scripts, CLIs. "
                    "For GUI clicks, typing and games use computer_action from the Desktop toolset. "
                    "Put where/network in separate JSON arguments, never inside command. "
                    f"{self.describe()} Default folder is the project folder. For files, use the file tools instead: "
                    "file_read to read, file_find / file_search to find, file_write / file_edit to change (scoped to "
                    "the project and undoable). Commands get no keyboard input, so use non-interactive forms "
                    "(git commit -m, npm init -y). Waits up to timeout seconds; a command still running then keeps "
                    "going in the background and you get a process_id for process_output / process_stop. Servers and "
                    "watchers start in the background by themselves (or set background=true). Check the exit code "
                    "and output before saying it worked."
                ),
                parameters={"type": "object", "properties": {
                    "command": {"type": "string", "description": "Shell command only, e.g. npm test. Put where/network in their own arguments; use computer_action for desktop input."},
                    "cwd": {"type": "string", "description": "Folder to run in (default: project folder)."},
                    "timeout": {"type": "integer", "description": "Seconds to wait before it moves to the background, up to 900 (default 120)."},
                    "background": {"type": "boolean", "description": "Start it in the background right away and return its first output."},
                    **({
                        "network": {"type": "boolean", "description": "Separate tool argument: true if the command needs internet (installs, git clone). Never put network=true inside command."},
                        "where": {"type": "string", "enum": ["sandbox", "host"], "description": "Separate tool argument, never a shell prefix. Use host only when the task needs the whole computer (installed apps, system settings); it asks the user. Default sandbox."},
                    } if self.mode in {"docker", "bwrap"} else {}),
                    **({
                        "shell": {"type": "string", "enum": ["powershell", "bash"], "description": (
                            "This PC only: powershell (default) or bash, which runs Git Bash here for bash commands "
                            "and scripts." + (" Applies with where=host." if self.mode == "docker" else ""))},
                    } if git_bash() else {}),
                }, "required": ["command"]},
                func=self.run,
            ),
            NativeTool(
                name="process_output",
                description="Whether a background process is still running (or its exit code), and its recent output.",
                parameters={"type": "object", "properties": {"process_id": {"type": "string", "description": "From terminal."}},
                            "required": ["process_id"]},
                func=self.process_output,
                parallel_safe=True,
            ),
            NativeTool(
                name="process_stop",
                description="Stop a background process (and anything it started).",
                parameters={"type": "object", "properties": {"process_id": {"type": "string", "description": "From terminal."}},
                            "required": ["process_id"]},
                func=self.process_stop,
            ),
        ]


def terminal_status() -> dict[str, Any]:
    mode = execution_mode()
    info: dict[str, Any] = {"mode": mode, "network": docker_network()}
    info["docker"] = _SANDBOX.status()
    if os.name == "posix":
        from agent.lean import linux_sandbox

        ok, detail = linux_sandbox.available()
        info["bwrap"] = {"available": ok, "detail": detail}
    info["platform"] = "win32" if os.name == "nt" else "linux" if sys.platform.startswith("linux") else sys.platform
    info["resolved"] = resolved_mode()  # where commands run right now: "bwrap", "docker" or "host"
    if info["resolved"] == "bwrap":
        usable = bool(info.get("bwrap", {}).get("available", True))
    elif info["resolved"] == "docker":
        usable = bool(info["docker"].get("docker_running"))
    else:
        usable = True
    info["label"] = where_label(mode, info["resolved"], usable=usable)
    info["host_shell"] = "PowerShell 7" if shutil.which("pwsh") else "Windows PowerShell" if os.name == "nt" else "bash"
    info["git_bash"] = git_bash()
    info["host_programs"] = sorted(host_programs())
    info["mounts"] = [{"host": str(r), "container": t} for r, t in mount_plan()]
    info["processes"] = [
        {"id": p.id, "command": p.command, "mode": p.mode, "started_at": p.started_at}
        for p in _PROCESSES.values()
    ]
    return info
