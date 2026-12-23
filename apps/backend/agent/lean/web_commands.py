"""Does a shell command download from a web address (curl, wget, a text browser)?

For commands that reach the internet without the call saying network=true (agent/lean/policy.py): those on this PC,
and those in a sandbox whose internet is always on. Their output is a web page's text, like safe_web_fetch's (#357).

An address on this computer (localhost, 127.0.0.1) is not outside: checking a dev server is ordinary local work. An
address the command hides (`curl "$URL"`, `xargs curl`) counts as outside.

Limits: only these programs. git, gh, package managers and scripts that open a connection themselves count when the
call sets network=true, as before.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Iterator
from urllib.parse import urlsplit

from agent.lean.delete_check import _MAX_DEPTH, _RUNNERS, _base, _scripts, simple_commands

_CLIENTS = frozenset({"curl", "wget", "http", "https", "xh", "lynx", "w3m", "links", "elinks", "iwr", "irm",
                      "invoke-webrequest", "invoke-restmethod"})
_SCHEME = re.compile(r"(?i)\b(?:https?|ftps?)://[^\s'\"`,}\])]+(?:\][^\s'\"`,}\])]*)?")
# host, host:port or host/path without a scheme: example.com, 203.0.113.5:8000/x, localhost:3000, [::1]:3000
_BARE = re.compile(r"(?i)^(?:localhost|(?:[\w-]+\.)+[\w-]+|\[[0-9a-f:.]+\])(?::\d+)?(?:[/?#].*)?$")


def _local(address: str) -> bool:
    try:
        host = (urlsplit(address if "://" in address else f"http://{address}").hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_unspecified


def _client(words: list[str]) -> tuple[str, list[str]]:
    """(the program that runs the download client, the client's arguments), or ("", [])."""
    names = [word.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe") for word in words]
    if names and names[0] in _CLIENTS:
        return names[0], words[1:]
    if names and names[0] in _RUNNERS:
        for index, name in enumerate(names[1:], start=1):
            if name in _CLIENTS:
                return names[0], words[index + 1:]
    return "", []


def _commands(command: str, depth: int = 0) -> Iterator[list[str]]:
    """Every simple command, those inside `sh -c "…"` and `$(…)` included, with its words kept whole."""
    for words in simple_commands(command):
        yield words
        if depth < _MAX_DEPTH:
            for inner in _scripts(_base(words[0]), words):
                yield from _commands(inner, depth + 1)


def downloads(command: str) -> bool:
    """Whether any part of the command reads an address that isn't on this computer."""
    for words in _commands(command):
        program, args = _client(words)
        if not program:
            continue
        addresses = [url for word in args for url in _SCHEME.findall(word)]
        hidden = program in {"xargs", "parallel"}
        after_flag = False
        for word in args:
            if "://" not in word:
                # Right after a flag it may be the flag's value (-o page.html, -d "$BODY"), so there only an address
                # on this computer is taken for one. With no address found at all, the command counts as outside.
                if _BARE.match(word) and (not after_flag or _local(word)):
                    addresses.append(word)
                hidden = hidden or (not after_flag and word.startswith(("$", "`")))
            after_flag = word.startswith("-") or word in {">", ">>", "2>", "&>"}
        named = any(not word.startswith("-") for word in args)   # `curl --version` names no address
        if hidden or any(not _local(address) for address in addresses) or (named and not addresses):
            return True
    return False
