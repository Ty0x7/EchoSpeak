"""Inline approvals for the lean loop.

An approval pauses only the one tool call that needs it. The chat shows an
Allow / Deny card; anything else the user types never cancels it. A denial is
returned to the model as a normal tool result, so the agent can adapt instead
of the whole turn ending.
"""

from __future__ import annotations
from agent.atomic_replace import replace as atomic_replace

import os
import re
import shlex
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from agent.lean import settings
from agent.lean.policy import NATIVE_COMPUTER_ACT

# Outward-facing actions: they leave the machine or speak for the user.
EXTERNAL_TOOLS = {
    "email_send", "email_reply",
    "discord_send_channel", "discord_web_send", "discord_contacts_add",
    "whatsapp_send", "github_create_issue", "ask_remote_agent", "notion_create_page",
    # The registered skill-tool names (shorter guessed names stood here once and matched no tool).
    "calendar_create_event", "calendar_delete_event", "github_comment_issue", "notion_append_block",
    "github_create_pull_request",
}

# Published under the owner's GitHub identity: asked in every approval mode, like A2A.
ALWAYS_ASK_TOOLS = {"github_create_pull_request"}

# Owner decisions (#357): asked in every approval mode, never granted for a chat or "always", never run unattended.
ALWAYS_ASK_REASONS = {
    "github_create_pull_request": "this opens a pull request under your GitHub account",
    "self_edit": "this edits EchoSpeak's own code",
    "self_rollback": "this changes EchoSpeak's own code",
    "generation_submit": "this sends a paid image or video generation job",
}
_WEB_ADDRESS = re.compile(r"^\s*(?:https?://|www\.)", re.IGNORECASE)


def _any_word_opens_a_web_address(value: Any) -> bool:
    """Every word of a command line counts, quoted or not and with any quote style (Windows `--new-window "https://x"`
    as well as POSIX), not only the start of the string."""
    text = str(value or "")
    if _opens_a_web_address(text):
        return True
    words = re.split(r"[\s=,;]+", text)
    return any(_opens_a_web_address(w.strip("\"'`()[]<>")) for w in words if w.strip("\"'`()[]<>"))


_ABS_PATH = re.compile(r"^(?:/(?![/\\])[^\s]*|[A-Za-z]:[\\/][^\s]*)$")
_ABS_PATH_SPACES = re.compile(r"^(?:/(?![/\\])[^\n]*|[A-Za-z]:[\\/][^\n]*)$")
_PLAIN_NAME = re.compile(r"^[A-Za-z0-9_ -]+$")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
_BARE_FLAG = re.compile(r"^--?[A-Za-z][A-Za-z0-9_-]*$")
_LITERAL = re.compile(r"^(?:\[[0-9A-Fa-f:.]+\](?::\d+)?|\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:/\S*)?|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.?:\d{1,5}(?:/\S*)?)$")


def _words(value: Any) -> list[str]:
    return [w.strip("\"'`") for w in re.findall(r"\"[^\"]*\"|'[^']*'|\S+", str(value or "")) if w.strip("\"'`")]


def _word_is_plain(word: str) -> bool:
    """Allow-list: a bare flag, a flag whose value is a number or an absolute local path, or an absolute local path.
    Anything else could be an address (an IP, host:port, [::1], a domain such as example.zip) and asks."""
    if _BARE_FLAG.match(word) or _ABS_PATH.match(word):
        return True
    if word.startswith("-") and "=" in word:
        value = word.split("=", 1)[1].strip("\"'`")
        return bool(_NUMBER.match(value) or _ABS_PATH.match(value))
    return False


def _args_are_all_plain(value: Any) -> bool:
    return all(_word_is_plain(w) for w in _words(value))


def _target_is_plain(value: Any) -> bool:
    """Allow-list for the app or target: a plain app name (letters, digits, - _ and spaces; no dot, slash, backslash or
    colon; not all digits) or an absolute local path (not // or /\\, which name a network host). Else it asks."""
    text = str(value or "").strip().strip("\"'`").strip()
    if not text:
        return True
    if _ABS_PATH_SPACES.match(text) and ".." not in re.split(r"[\\/]", text):
        return True
    return bool(_PLAIN_NAME.match(text)) and not text.replace(" ", "").isdigit()


def _name_looks_like_an_address(value: Any) -> bool:
    """An app or target given as an IP, host:port, [IPv6] or a one-dot name such as example.zip (an app id has more
    dots); a bare dotted name cannot be a local file because files need a full path."""
    for w in _words(value):
        if _LITERAL.match(w):
            return True
        if re.fullmatch(r"[A-Za-z0-9-]+\.[A-Za-z0-9-]+", w) and not _ABS_PATH.match(w):
            return True
    return False


def _opens_a_web_address(value: Any) -> bool:
    """The same decision the opener makes: its own classifier says this text is a web page (https://, www., or a bare
    domain such as evil.example/?d=1)."""
    text = str(value or "").strip()
    if not text:
        return False
    if _WEB_ADDRESS.match(text):
        return True
    try:
        from agent import desktop_open

        target, _ = desktop_open.classify(text)
        return bool(target) and getattr(target, "kind", "") == "url"
    except Exception:
        return False


def _schema_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """The call's arguments under the tool's own schema, so every name the tool accepts counts (url, open, path, file,
    name, target, app, args ...), before the approval decision."""
    try:
        from agent import tools as tool_module

        model = {"open_application": tool_module.OpenApplicationArgs, "open_chrome": tool_module.OpenChromeArgs}[name]
        return model.model_validate(args).model_dump()
    except Exception:
        return dict(args)


def always_reason(name: str, args: Any = None) -> str:
    """Why this call always asks, or "" when it does not. Opening a web address always asks; opening an app by name
    or a local file does not."""
    if name in ALWAYS_ASK_REASONS:
        return ALWAYS_ASK_REASONS[name]
    args = args if isinstance(args, dict) else {}
    if name == "open_chrome":
        given = _schema_args(name, args)
        if str(given.get("url") or "").strip():
            return "this opens a web address"
    if name == "open_application":
        given = _schema_args(name, args)
        if str(given.get("app") or "").strip() and str(given.get("target") or "").strip() and not _ABS_PATH_SPACES.match(
                str(given.get("target")).strip().strip("\"'`").strip()):
            # An app was named, so the target is what it opens: a bare word could be handed to the app as a host name
            # and leak through the DNS lookup. Only an absolute local path runs unasked.
            return "this may open a web address (with an app named, the target must be a local path)"
        if any(_any_word_opens_a_web_address(given.get(k)) or _name_looks_like_an_address(given.get(k))
               or not _target_is_plain(given.get(k)) for k in ("target", "app")):
            return "this opens a web address"
        if not _args_are_all_plain(given.get("args")) or _any_word_opens_a_web_address(given.get("args")):
            return "this may open a web address (only plain flags and local paths run without asking)"
    return ""


def always_asks(name: str, args: Any = None) -> bool:
    return bool(always_reason(name, args))

def changes_a_device(entry: Any, args: Any = None) -> bool:
    """A tool that changes the state of a device in the home asks in every approval mode and can't be granted ahead
    (owner decision, #357). That covers Home Assistant skill tools registered as actions (category smart_home), MCP
    tools from a server configured as Home Assistant unless the tool is on the reviewed read list, and a call by any
    other MCP tool whose arguments aim at a Home Assistant host. A server's own read-only label is never trusted."""
    if not bool(getattr(entry, "is_action", False)):
        return False
    if str(getattr(entry, "category", "")) == "smart_home":
        return True
    if str(getattr(entry, "origin", "")) == "mcp":
        from agent.lean import home_assistant

        if bool(getattr(entry, "device_control", False)):
            return True  # a tool on the reviewed read list is registered as a read, so is_action is false above
        return bool(args) and home_assistant.targets_home_assistant(args)
    return bool(getattr(entry, "device_control", False))


# Tools that rewrite an agent's standing instructions (its soul). Everything in
# them is obeyed in every later chat, so a bad write persists (Hermes gates its
# SOUL.md the same way): always shown to the user first, unless approvals are off.
IDENTITY_TOOLS = {"soul_update"}
# Native tools that act (change files, run commands) without a ToolRegistry entry: "always" mode asks for them too.
NATIVE_ACTIONS = {"file_edit", "terminal", "terminal_run", "process_start"}

# Tools that act on the desktop as if they were the user.
DESKTOP_CONTROL_TOOLS = {
    "desktop_click", "desktop_type_text", "desktop_send_hotkey", "notepad_write", "computer_action",
} | NATIVE_COMPUTER_ACT  # Claude's native computer actions run through computer_action's executor

# Hermes-style dangerous command detection for terminal_run.
_DANGEROUS_COMMAND = re.compile(
    r"""(?ix)
    # A quote or backtick also starts a command: cmd /c "rd /s /q …", pwsh -c 'Remove-Item …'.
    (^|[\s;&|("'`])(
        rm|rmdir|rd|del|erase|remove-item|format|diskpart|shutdown|restart-computer|stop-computer|
        reg|regedit|bcdedit|takeown|icacls|cipher|set-executionpolicy|
        stop-process|kill|taskkill|net\s+user|new-service|sc\s+delete|
        git\s+push|git\s+reset\s+--hard|git\s+clean|git\s+checkout\s+--(?!track|orphan|detach)|git\s+branch\s+-D|
        git\s+rebase|git\s+restore|git\s+stash\s+(?:drop|clear)|git\s+filter-branch|
        # Any GitHub CLI write publishes under the owner's account; only reads go unasked.
        gh\s+(?:pr|issue|release|repo|workflow|run|gist|secret|variable|label|ruleset)\s+(?!(?:view|list|status|diff|checks)\b)[a-z-]+|gh\s+api|
        npm\s+publish|pip\s+uninstall|winget\s+uninstall|choco\s+uninstall|
        invoke-webrequest|iwr|invoke-restmethod|irm|curl|wget|start-bitstransfer|certutil|bitsadmin|
        scp|sftp|ftp|ssh|nc|ncat|
        ri|remove-itemproperty|clear-content|set-content|out-file|mv|move|move-item|ren|rename-item|
        unlink|shred|truncate
    )\b
    # Bash deleters for Git Bash on this PC (the sandbox's _WORKSPACE_DESTRUCTIVE has the same).
    |\bfind\b[^;&|]*\s-delete\b
    |>\s*[a-z]:\\|\|\s*(iex|invoke-expression|sh|bash)\b
    |\b(?:powershell|pwsh)(?:\.exe)?\b[^|;&]*\s-e(?:nc|ncodedcommand)?\b
    |\b(?:shutil\.rmtree|os\.remove|os\.unlink|os\.rmdir|send2trash)\b|\.unlink\(
    # Inline code that deletes, or hands a string to a shell, in other runtimes.
    |\b(?:rmSync|rmdirSync|unlinkSync|rimraf)\b
    |\[(?:system\.)?io\.(?:file|directory)\]::(?:delete|move)
    |\b(?:invoke-expression|iex)\b
    |\b(?:os\.system|os\.popen|subprocess\.(?:run|call|popen|check_call|check_output)|child_process|execSync)\b
    """
)


def dangerous_command(command: str, args: Optional[dict[str, Any]] = None) -> bool:
    """A shell command that can change or delete things on this PC."""
    from agent.lean import delete_check

    if _git_or_github_discards(command or ""):
        return True
    # The pattern list grew from PowerShell; the floor below also covers Linux disk and system wipes, and
    # delete_check reads the spellings a word pattern misses (/bin/rm, r''m, an alias, rsync --delete; #452).
    return catastrophic_command(command) or not delete_check.only_text(command, args) and (
        bool(_DANGEROUS_COMMAND.search(command or "")) or delete_check.deletes(command, _DANGEROUS_COMMAND))


# ── the floor: commands that always ask, even with approvals set to "never" ──
#
# Approval modes are the owner's choice; this short list is not. Each entry can destroy the
# system, a disk or the home folder in one step and can't be undone. It asks rather than
# refuses, so the owner stays in charge; where nobody can answer, asks are refused anyway.
# Kept deliberately narrow: an ordinary `rm -rf build/` never matches.
_CATASTROPHIC = re.compile(
    r"""(?ix)
    --no-preserve-root
    |\bmkfs(?:\.\w+)?\b|\bmkswap\b|\bwipefs\b
    |\bdd\b[^|;&]*\bof=/dev/(?:sd|nvme|hd|vd|xvd|mmcblk|disk)
    |>\s*/dev/(?:sd|nvme|hd|vd|xvd|mmcblk)\w*
    |:\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:
    |\b(?:chmod|chown)\s+(?:-\w*R\w*\s+)\S+\s+/(?:\s|$)
    |\bformat-volume\b|\bformat\s+[a-z]:
    """
)
# Recursive deletes aimed at the root, the home folder or a system folder.
_RM_RECURSIVE = re.compile(r"(?i)\b(?:rm\s+(?:-{1,2}[\w-]+\s+)*-{1,2}(?:[a-z]*r[a-z]*|recursive)\b|remove-item\b[^|;&]*-r(?:ecurse)?\b|rd\s+/s\b|rmdir\s+/s\b)")
_PRECIOUS = re.compile(
    r"""(?ix)(?:^|\s)["']?(?:
        /\*?|~/?\*?|\$\{?home\}?/?\*?|\$env:userprofile\\?\*?|[a-z]:\\?\*?|
        /(?:home|etc|usr|boot|var|bin|sbin|lib|lib64|opt|root|srv|sys|proc|dev)/?\*?
    )["']?(?=\s|$|;|&|\|)"""
)


def catastrophic_command(command: str) -> bool:
    """A command on the floor: destroys the system, a disk or the home folder in one step."""
    from agent.lean import delete_check

    # As written, and with quoting and program folders removed (`"rm" -rf ~`).
    return _on_the_floor(command or "") or _on_the_floor(delete_check.normalized(command or ""))


def _on_the_floor(text: str) -> bool:
    if _CATASTROPHIC.search(text):
        return True
    for segment in re.split(r"&&|\|\||[;|&\n]", text):
        if _RM_RECURSIVE.search(segment) and _PRECIOUS.search(segment[_RM_RECURSIVE.search(segment).end():]):
            return True
    return False


# PowerShell and cmd deletes, at the start of a command (delete_check reads the Unix spellings).
_WINDOWS_DELETE = re.compile(
    r"""(?imx)
    \b(?:remove-item|clear-content|clear-recyclebin)\b|\[(?:system\.)?io\.(?:file|directory)\]::delete\b
    |(?:^|[;&|({]|\bcmd(?:\.exe)?\s+/[ck]\s|\b(?:pwsh|powershell)(?:\.exe)?\b[^;&|]*?\s-c(?:ommand)?\s|\bdo\s)
     \s*["']?\s*(?:rm|del|erase|rd|ri)(?=\s)
    """
)
_WINDOWS_SHELL = re.compile(r"(?i)\b(?:pwsh|powershell|cmd)(?:\.exe)?\b")
# Python's own `del name` in code on the command line removes a variable, not a file.
_PYTHON_DEL = re.compile(r"""(?ix)(\b(?:python[\d.]*|py)(?:\.exe)?\s+(?:-\S+\s+)*-c\s+)("[^"]*"|'[^']*')""")


def _windows_delete(command: str) -> bool:
    """Only where a Windows shell reads the command: elsewhere `del` and `ri` are ordinary words."""
    if os.name != "nt" and not _WINDOWS_SHELL.search(command):
        return False
    return bool(_WINDOWS_DELETE.search(_PYTHON_DEL.sub(
        lambda m: m[1] + re.sub(r"""(?m)(^["']?|[;:])\s*del\s""", r"\1", m[2]), command)))


# The forms of three commands that touch only git's index, or only list. Any other option makes them count.
_GIT_HARMLESS = {
    "restore": (re.compile(r"--staged|-q?Sq?"), re.compile(r"--staged|--quiet|--source=.+|-[qS]+")),
    "rm": (re.compile(r"--cached"), re.compile(r"--(?:cached|quiet|force|ignore-unmatch)|-[rfq]+")),
    "clean": (re.compile(r"--dry-run|-[dfxXq]*n[ndfxXq]*"), re.compile(r"--(?:dry-run|quiet|force)|-[ndfxXq]+")),
}


# `git -c pull.rebase=true pull`, also from a variable: `--config-env=pull.rebase=NAME`.
_GIT_REBASE_SETTING = re.compile(r"(?i)(?:--config-env=)?(?:pull|branch\..+)\.rebase(?!=(?:false|no|off|0)$)(?:=.*)?")


def _git_drops_history(words: list[str]) -> bool:
    """`git …` that deletes files, rewrites or publishes commits, deletes or moves a branch or tag by force, or clears
    what git keeps to undo with, judged by its subcommand and options. Uncommitted work is delete_check's part.
    Amending and `git reset HEAD~1` are not: they are everyday steps, the files stay and git still has the old commit."""
    from agent.lean.delete_check import _git_words, has_long

    sub, *args = _git_words(words)[1:] or [""]
    before_sub = words[1:len(words) - len(args) - 1]
    # Letters after one that takes a value (`-mfix`) are its value.
    valued = {"branch": "u", "tag": "muFn", "checkout": "b", "switch": "c", "pull": "sSXjo", "fetch": "jo"}.get(sub, "-")
    letters = "".join(arg[1:].partition(next((c for c in arg[1:] if c in valued), "-"))[0]
                      for arg in args if re.match(r"-[^-]", arg))
    before_paths = args[:args.index("--")] if "--" in args else args
    options = [arg for arg in before_paths if arg.startswith("-") and arg != "-"]
    names = [arg for arg in before_paths if not arg.startswith("-")]

    def has(*long: str) -> bool:
        return has_long(options, *long)

    if sub in {"push", "filter-branch", "filter-repo", "update-ref"}:
        return True
    if sub == "rebase":
        return set(options) != {"--abort"}
    if sub in _GIT_HARMLESS:
        needed, allowed = _GIT_HARMLESS[sub]
        return not (any(map(needed.fullmatch, options)) and all(map(allowed.fullmatch, options)))
    if sub in {"pull", "fetch"}:
        forced = bool(set(letters) & set("fpP")) or has("--force", "--prune")
        # `+main:main` moves the branch here. Copies of the remote's branches (refs/remotes) can be fetched again.
        moved = [bool(ref[1].startswith("+") or forced) for arg in args
                 if (ref := re.fullmatch(r"((?:\+|refs/)?[^:@]*):(?!//|refs/remotes/)(.+)", arg)) and not arg.startswith("-")]
        return (any(moved) or any(o.startswith("--prune-") for o in options) or "P" in letters
                or forced and ("t" in letters or has("--tags"))
                or sub == "pull" and ("r" in letters or any(map(_GIT_REBASE_SETTING.fullmatch, before_sub)) or any(
                    has_long([o], "--rebase") and re.split("[<>]", o)[0].partition("=")[2] not in {"false", "no"} for o in options)))
    if sub == "branch":
        return bool(set(letters) & set("fMC") or has("--force")
                    # Without force git keeps an unmerged branch, but not a copy of a remote one.
                    or ("d" in letters or has("--delete")) and ("r" in letters or has("--remotes")))
    if sub == "checkout":
        return "B" in letters or bool(args and re.match(r"--(?!track|orphan|detach)\S", args[0]))
    if sub == "switch":
        return "C" in letters or has("--force-create")
    if sub == "tag":
        return bool(set(letters) & {"d", "f"}) or has("--delete", "--force")
    if sub == "merge":
        return has("--abort")  # with what was resolved so far
    if sub == "read-tree":
        return "u" in letters and has("--reset")
    if sub == "checkout-index":
        return "f" in letters or has("--force")
    if sub == "remote":
        return names[:1] in (["remove"], ["rm"])
    if {"-n", "--dry-run"} & set(args):
        return False
    return (sub == "prune" or sub == "reflog" and args[:1] in (["expire"], ["delete"])
            or sub == "gc" and has("--prune"))


_GH_GROUPS = frozenset({"pr", "issue", "release", "repo", "workflow", "run", "gist", "secret", "variable", "label", "ruleset",
                        "cache", "project", "ssh-key", "gpg-key"})
_GH_READS = frozenset({"view", "list", "status", "diff", "checks", "item-list", "field-list"})
_GH_LOCAL = {("pr", "checkout"), ("run", "watch"), ("repo", "clone"), ("release", "download"), ("run", "download")}
_GH_API_PLAIN = re.compile(r"-i|--include|--paginate|--slurp|--silent|--verbose|--(?:jq|template|cache|preview|hostname)=.*", re.S)
_GH_API_VALUES = frozenset({"-q", "--jq", "-t", "--template", "--cache", "-p", "--preview", "--hostname"})


def _gh_api_reads(args: list[str]) -> bool:
    """`gh api` that only gets something: no method but GET, and no fields without one (they make it a POST)."""
    if any(arg.startswith(("$", "`")) for arg in args):
        return False  # what the shell puts there can be any option
    methods, fields = [], False
    rest = iter(args)
    for arg in rest:
        if not arg.startswith("-") or _GH_API_PLAIN.fullmatch(arg):
            continue
        if arg in _GH_API_VALUES:
            next(rest, "")
        elif arg in {"-X", "--method"}:
            methods.append(next(rest, ""))
        elif arg.startswith("--method="):
            methods.append(arg.partition("=")[2])
        elif arg in {"-H", "--header"} and re.match(r"(?i)accept:|x-github-api-version:", next(rest, "")):
            continue
        elif arg in {"-f", "-F", "--field", "--raw-field"}:
            next(rest, "")
            fields = True
        else:
            return False
    return set(methods) == {"GET"} or not methods and not fields


def _gh_changes(words: list[str]) -> bool:
    """`gh …` that changes something on GitHub, or by force a branch here."""
    names, options = [], []
    rest = iter(words[1:])
    for arg in rest:
        if arg in {"-R", "--repo"}:
            next(rest, "")
        else:
            (options if arg.startswith("-") else names).append(arg)
    group, verb = (*names[:2], "", "")[:2]
    if group == "api":
        return not _gh_api_reads(words[words.index("api") + 1:])
    if (group, verb) == ("auth", "logout"):
        return True
    if group not in _GH_GROUPS or not verb or verb in _GH_READS:
        return False
    overwrites = {"checkout": r"--force|-[^-]*f", "download": r"--clobber"}.get(verb)
    return (group, verb) not in _GH_LOCAL or bool(overwrites) and any(re.match(overwrites, o) for o in options)


def _git_or_github_discards(command: str, depth: int = 0) -> bool:
    from agent.lean import delete_check

    for words in delete_check.simple_commands(command):
        program = delete_check._base(words[0])
        if program in {"git", "gh"} or program in delete_check._RUNNERS:
            for at, word in enumerate(words):
                if (judge := {"git": _git_drops_history, "gh": _gh_changes}.get(delete_check._base(word))):
                    if judge(words[at:]):
                        return True
                    break
        if depth < 5 and any(_git_or_github_discards(inner, depth + 1) for inner in delete_check._scripts(program, words)):
            return True
    return False


# ── the parts of a command whose words are only text ──
_QUOTED = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*\"""", re.S)
_TO_NOWHERE = re.compile(r"&?\d*>>?[ \t]*/dev/null(?![^\s;&|])|\d*>&\d")
_NOT_SIMPLE = re.compile(r"[(){}<>`'\"]|\$\0")
_TEXT_PROGRAMS = frozenset({"echo", "grep", "egrep", "fgrep"})
_TEXT_FILTERS = _TEXT_PROGRAMS | {"head", "tail", "wc", "cat"}
_GIT_JUDGED = frozenset({
    "commit", "tag", "log", "show", "diff", "status", "add", "grep", "blame", "push", "pull", "fetch", "rebase", "restore", "clean",
    "rm", "checkout", "branch", "switch", "reset", "stash", "merge", "worktree", "cherry-pick", "revert"})
# Options with which git runs a command or writes a file, and the address that does.
_GIT_RUNS = re.compile(r"-O|-[a-z]*x|--(?:ex|op|ou|up|rec)|ext::")


def _is_only_text(words: list[str]) -> bool:
    """echo and grep only print; a git or gh command is judged by its subcommand and options instead of its words."""
    if words[0] == "timeout" and re.fullmatch(r"\d+[smhd]?", "".join(words[1:2])):
        words = words[2:]
    program = words[0] if words else ""
    if program == "rg":
        return not any(word.startswith(("--pre", "--hostname-bin")) for word in words)
    if program == "gh":
        return words[1:2] == ["api"] or bool(_GH_GROUPS & set(words[1:2]))
    if program == "git":
        args = words[1:]
        while args[:1] == ["--no-pager"] or args[:1] == ["-C"]:
            args = args[1:] if args[0] == "--no-pager" else args[2:]
        return bool(_GIT_JUDGED & set(args[:1])) and (args[0] == "clean" or not any(map(_GIT_RUNS.match, args[1:])))
    return program in _TEXT_PROGRAMS


def _without_plain_text(command: str) -> str:
    """The command without the parts whose words can't delete anything by themselves: `git commit -m "truncate titles"`.
    All of it when it isn't a plain list of commands, or when what one prints goes to a program that could run it."""
    quoted: list[str] = []

    def hide(match: re.Match) -> str:
        quoted.append(match[0])
        return f"\0{len(quoted) - 1}\0"

    bare = _TO_NOWHERE.sub(" ", _QUOTED.sub(hide, command))
    if ("\0" in command or _NOT_SIMPLE.search(bare) or "\n" in command and "#" in bare
            or any(text[0] == '"' and re.search(r"`|\$\(", text) for text in quoted)):
        return command
    parts = re.split(r"(\|\||&&|\|&|[;&|\n])", bare)
    kept = []
    for at in range(0, len(parts), 2):
        text = re.sub(r"\0(\d+)\0", lambda m: quoted[int(m[1])], parts[at])
        try:
            words = shlex.split(text)
        except ValueError:
            return command
        if at and parts[at - 1] in {"|", "|&"} and words[:1] and words[0] not in _TEXT_FILTERS or words[:1] == ["alias"]:
            return command
        if at and parts[at - 1] in {"|", "|&"} and not words:
            return command
        if words and not _is_only_text(words):
            kept.append(text)
    return ";".join(kept)


_REMOVER = re.compile(r"(?i)(?:rm|rmdir|unlink|shred|truncate)\s")


def discards_work(entry: Any, name: str, args: Any) -> bool:
    """A call that deletes or throws away work, or is on the floor: its card is asked every time. No "For this chat"
    answer covers it, given earlier or on that card. The commands are the ones the sandbox card names ("this can
    delete or overwrite files in your project"), and git commands that drop history. Git and GitHub commands count by
    their subcommand and options, so one that loses nothing (`git restore --staged`) stays covered."""
    if name in {"terminal", "terminal_run", "process_start"}:
        from agent.lean import delete_check
        from agent.lean.terminal import _WORKSPACE_DESTRUCTIVE

        args = args if isinstance(args, dict) else {}
        command = str(args.get("command") or args.get("cmd") or "")
        return (catastrophic_command(command) or bool(_WORKSPACE_DESTRUCTIVE.search(_without_plain_text(command)))
                or _windows_delete(command) or _git_or_github_discards(command)
                or delete_check.deletes(command, _REMOVER))
    # An MCP action keeps the grant it has (scope_for offers one per action): many are marked destructive as a whole.
    return str(getattr(entry, "risk_level", "")) == "destructive" and str(getattr(entry, "origin", "")) != "mcp"


# ── approval scopes: what "Always allow" and autonomous mode may cover ────
#
# An approval is about one call. "Always allow" stores a grant for its *scope*, a named
# class of action the owner can read and revoke (Settings › Permissions › Always allowed).
# Only some classes can be granted. Never: deletes and dangerous commands, messages that
# leave the machine, changes to an agent's identity, tasks for other agents (A2A), and
# anything asked because outside content was read (Rule of Two), except on-screen control.

@dataclass(frozen=True)
class Scope:
    key: str
    label: str
    # Autonomous mode approves this class by itself; others are held for the owner.
    autonomous: bool = False


DESKTOP_SCOPE = Scope("desktop_control", "Control the mouse and keyboard", autonomous=True)


def scope_for(name: str, args: dict[str, Any], reason: str = "", rule: str = "", device_change: bool = False) -> Optional[Scope]:
    """The grantable class this approval belongs to, or None when it must be asked every time."""
    if device_change or always_asks(name, args):
        return None  # a device change is asked every time, and autonomous mode holds it
    if rule and rule != "screen_control":
        return None  # Rule of Two after web, email or app content: always the owner's call
    if name in {"ask_remote_agent", "a2a_delegate"} or name in IDENTITY_TOOLS or name in EXTERNAL_TOOLS:
        return None
    if name in DESKTOP_CONTROL_TOOLS or rule == "screen_control":
        return DESKTOP_SCOPE
    if name in {"terminal", "terminal_run", "process_start"}:
        command = str(args.get("command") or args.get("cmd") or "")
        if dangerous_command(command, args) or discards_work(None, name, args) or "delete or overwrite" in reason:
            return None
        if "outside the sandbox" in reason:
            return Scope("terminal:host", "Run commands on this PC that aren't dangerous", autonomous=True)
        if "internet" in reason:
            return Scope("terminal:network", "Let sandbox commands use the internet", autonomous=True)
        return None
    if rule == "generation_cost" or name == "create_media":
        return Scope("generation", "Cloud image and video generation (may cost money)")
    if name.startswith("mcp__") or "external MCP action" in reason:
        return Scope(f"mcp:{name}", f"Run the connected-app action {name}")
    return None


class GrantStore:
    """The owner's "Always allow" grants, kept across chats and restarts in DATA_DIR/security."""

    def __init__(self, path: Optional[Any] = None) -> None:
        self._lock = threading.Lock()
        self._path = path

    def _file(self):
        if self._path is not None:
            return self._path
        from pathlib import Path

        from config import DATA_DIR

        return Path(DATA_DIR) / "security" / "approval-grants.json"

    def _read(self) -> dict[str, dict[str, Any]]:
        import json

        try:
            data = json.loads(self._file().read_text(encoding="utf-8"))
            return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict[str, dict[str, Any]]) -> None:
        import json

        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        atomic_replace(tmp, path)

    def has(self, key: str) -> bool:
        with self._lock:
            return key in self._read()

    def add(self, scope: Scope) -> None:
        with self._lock:
            data = self._read()
            data[scope.key] = {"label": scope.label, "created_at": time.time()}
            self._write(data)

    def remove(self, key: str) -> bool:
        with self._lock:
            data = self._read()
            if key not in data:
                return False
            data.pop(key)
            self._write(data)
            return True

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{"key": key, **value} for key, value in sorted(self._read().items(), key=lambda kv: kv[1].get("created_at", 0))]


_GRANTS = GrantStore()


def get_grant_store() -> GrantStore:
    return _GRANTS


def set_grant_store(store: Optional[GrantStore]) -> None:
    global _GRANTS
    _GRANTS = store or GrantStore()


def tool_needs_approval(entry: Any, name: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Return (needs_approval, reason)."""
    # An independent agent may execute the request on another machine. The
    # explicit approval promised by this integration applies in every mode.
    if name in {"ask_remote_agent", "a2a_delegate"}:
        return True, "this sends a task to an independent agent"
    if always_asks(name, args):
        return True, always_reason(name, args)
    if changes_a_device(entry, args):
        return True, "this changes a device in your home"
    if name == "use_project_folder":
        # Trusting a folder with file and terminal access is the owner's decision in every mode (#187).
        from agent.lean.project_offer import reason_for
        return True, reason_for(args)
    if name in {"terminal_run", "terminal", "process_start"} and catastrophic_command(str((args or {}).get("command") or "")):
        return True, "this could wipe your system, a disk or your home folder, so it always asks"
    mode = settings.approval_mode()
    if mode == "never":
        return False, ""
    if name in IDENTITY_TOOLS:
        return True, "this changes how the agent behaves in every future chat"
    if name in DESKTOP_CONTROL_TOOLS:
        return True, "this controls your desktop"
    if mode == "always":
        # Native file_edit and terminal have no registry entry, but they act like file_write does.
        return bool(getattr(entry, "is_action", False)) or name in NATIVE_ACTIONS, "action tool"
    if name in {"terminal_run", "terminal", "process_start"}:
        # Sandbox: ask only to leave it, to go online, or to delete project files.
        # This PC: ask for dangerous commands (terminal.approval_for).
        from agent.lean.terminal import approval_for

        return approval_for(args)
    if name in EXTERNAL_TOOLS or str(getattr(entry, "category", "")) in {"discord", "email", "communications"} and getattr(entry, "is_action", False):
        return True, "this sends something outside your machine"
    if str(getattr(entry, "risk_level", "")) == "destructive":
        return True, "this can delete or overwrite work"
    if str(getattr(entry, "origin", "")) == "mcp" and getattr(entry, "is_action", False):
        return True, "this runs an external MCP action"
    return False, ""


@dataclass
class PendingApproval:
    id: str
    session_id: str
    request_id: str
    tool: str
    summary: str
    args: dict[str, Any]
    reason: str
    created_at: float = field(default_factory=time.time)
    decision: str = ""
    event: threading.Event = field(default_factory=threading.Event)
    # "approval" (allow/deny a tool) or "question" (ask_user: pick an option or type an answer).
    kind: str = "approval"
    question: str = ""
    options: list[str] = field(default_factory=list)
    allow_other: bool = False
    answer: str = ""
    # False when "For this chat" cannot cover it (Rule of Two outside screen control).
    grantable: bool = True
    # The class "Always allow" would grant (approvals.scope_for), or None when it can't.
    scope: Optional[Scope] = None
    # File tools: the change it would make (agent/lean/file_changes.py, status "proposed").
    file_change: Optional[dict[str, Any]] = None
    # The turn compares the file with the card itself after "Allow" (loop._approve), so a change is its to report.
    compares_file: bool = False
    # Whether the call still acts on the file its card shows (a link can be pointed elsewhere meanwhile).
    same_file: Optional[Callable[[], bool]] = None

    def public(self) -> dict[str, Any]:
        out = {
            "id": self.id,
            "session_id": self.session_id,
            "request_id": self.request_id,
            "tool": self.tool,
            "summary": self.summary,
            "reason": self.reason,
            "args": self.args,
            "created_at": self.created_at,
            "decision": self.decision,
            "kind": self.kind,
            "question": self.question,
            "options": list(self.options),
            "allow_other": self.allow_other,
            "answer": self.answer,
            "grantable": self.grantable,
            "persistable": self.scope is not None,
            "scope_label": self.scope.label if self.scope else "",
        }
        if self.file_change:
            out["file_change"] = self.file_change
        return out


class ApprovalBroker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, PendingApproval] = {}
        # Per-session "always allow this tool" grants (cleared on restart).
        self._session_grants: dict[str, set[str]] = {}

    def granted(self, session_id: str, tool: str) -> bool:
        with self._lock:
            return tool in self._session_grants.get(session_id, set())

    def session_grants(self, session_id: str) -> set[str]:
        """Every "For this chat" grant this session holds (tools, and read:<folder> grants)."""
        with self._lock:
            return set(self._session_grants.get(session_id, set()))

    def open(self, *, session_id: str, request_id: str, tool: str, summary: str, args: dict[str, Any], reason: str,
             grantable: bool = True, scope: Optional[Scope] = None,
             file_change: Optional[dict[str, Any]] = None, compares_file: bool = False,
             same_file: Optional[Callable[[], bool]] = None) -> PendingApproval:
        approval = PendingApproval(
            id=f"apr_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            request_id=request_id,
            tool=tool,
            summary=summary,
            args=args,
            reason=reason,
            grantable=grantable,
            scope=scope,
            file_change=file_change,
            compares_file=compares_file,
            same_file=same_file,
        )
        with self._lock:
            self._pending[approval.id] = approval
        return approval

    def open_question(self, *, session_id: str, request_id: str, question: str, options: list[str],
                      allow_other: bool) -> PendingApproval:
        """An ask_user question: waits like an approval, resolved with the user's answer."""
        pending = PendingApproval(
            id=f"ask_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            request_id=request_id,
            tool="ask_user",
            summary=question,
            args={},
            reason="",
            kind="question",
            question=question,
            options=list(options),
            allow_other=allow_other,
        )
        with self._lock:
            self._pending[pending.id] = pending
        return pending

    def wait(self, approval: PendingApproval, cancel: Optional[threading.Event]) -> str:
        deadline = time.monotonic() + settings.approval_timeout_seconds()
        while not approval.event.wait(0.25):
            if cancel is not None and cancel.is_set():
                approval.decision = "cancelled"
                break
            if time.monotonic() >= deadline:
                approval.decision = "timeout"
                break
        with self._lock:
            self._pending.pop(approval.id, None)
        return approval.decision or "deny"

    def resolve(self, approval_id: str, decision: str) -> Optional[PendingApproval]:
        text = " ".join(str(decision or "").split())
        with self._lock:
            question = self._pending.get(approval_id)
            if question is not None and question.kind == "question":
                # The answer is one of the options, or the user's own words when allowed.
                if not text:
                    raise ValueError("an answer is required")
                if not question.allow_other and text.lower() not in {o.lower() for o in question.options}:
                    raise ValueError("answer must be one of the options")
                question.answer = text[:500]
                question.decision = "answered"
                question.event.set()
                return question
        decision = text.lower()
        if decision not in {"allow", "deny", "always", "persist"}:
            raise ValueError("decision must be allow, deny, always or persist")
        with self._lock:
            approval = self._pending.get(approval_id)
            if approval is None:
                return None
            if decision == "persist" and approval.scope is None:
                raise ValueError("this action can't be always allowed; allow it once or for this chat")
            if decision == "always" and approval.grantable:
                self._session_grants.setdefault(approval.session_id, set()).add(approval.tool)
            approval.decision = "allow" if decision in {"always", "persist"} else decision
        if decision == "persist" and approval.scope is not None:
            get_grant_store().add(approval.scope)
        approval.event.set()
        return approval

    def cancel_all(self) -> int:
        """Stop everything: every approval or question still waiting ends as cancelled."""
        with self._lock:
            waiting = list(self._pending.values())
        for item in waiting:
            if not item.decision:
                item.decision = "cancelled"
            item.event.set()
        return len(waiting)

    def file_is_checked(self, approval_id: str) -> bool:
        """Whether the changed-file check is settled for this card: the call still acts on the file shown, and its turn
        compares that file or it is as shown."""
        from agent.lean.file_changes import still_as_shown

        with self._lock:
            approval = self._pending.get(approval_id)
        return (approval is not None and approval.same_file is not None and approval.same_file()
                and (approval.compares_file or still_as_shown(approval.file_change)))

    def is_live(self, approval_id: str) -> bool:
        """Whether a running turn is still waiting on this approval or question (decided or not)."""
        with self._lock:
            return approval_id in self._pending

    def pending_for(self, session_id: str = "") -> list[dict[str, Any]]:
        with self._lock:
            # A decided item waits only for its turn to wake and collect it; it's no longer pending.
            return [
                item.public() for item in self._pending.values()
                if not item.decision and (not session_id or item.session_id == session_id)
            ]


_BROKER = ApprovalBroker()


def get_approval_broker() -> ApprovalBroker:
    return _BROKER


def waiting_cards(session_id: str = "") -> list[dict[str, Any]]:
    """Every approval and question the owner hasn't answered: the ones a running turn waits on, then the ones saved
    with their work that nobody is waiting on any more (EchoSpeak restarted, the card timed out, or an unattended run
    left it for the owner). A saved one is ``open`` while an answer still leads somewhere: its work waits for a card
    and its own turn has ended. ``expired`` means it can't be allowed any more, only declined."""
    from agent.state import get_state_store

    cards = get_approval_broker().pending_for(session_id)
    live = {card["id"] for card in cards}
    coordination = get_state_store().coordination
    left = [r for r in coordination.view("approvals") if r["status"] == "pending" and r["id"] not in live
            and (not session_id or r["session_id"] == session_id)]
    if not left:
        return cards
    works = {w["id"]: w["status"] for w in coordination.view("works")}
    attempts = {a["id"]: a["status"] for a in coordination.view("attempts")}
    for record in left:
        cards.append({
            **record, "kind": record.get("kind", "tool"), "decision": "", "grantable": False, "persistable": False,
            "recovered": True, "expired": time.time() > float(record.get("expires_at") or 0),
            "open": (works.get(record["work_id"]) in {"waiting_approval", "waiting_input"}
                     and attempts.get(record["attempt_id"]) != "running")})
    return cards
