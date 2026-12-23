"""Does a shell command download from a web address (curl, wget, a text browser)?

For commands that reach the internet without the call saying network=true (agent/lean/policy.py): those on this PC,
and those in a sandbox whose internet is always on. Their output is a web page's text, like safe_web_fetch's (#357).

An address on this computer (localhost, 127.0.0.1) is not outside: checking a dev server is ordinary local work. An
address the command hides (`curl "$URL"`, `xargs curl`) counts as outside.

Limits: only these programs. git, gh, package managers and scripts that open a connection themselves count when the
call sets network=true, as before.

`fetches` is the wider question, asked in a sandbox whose internet is always on: is the command known to bring
something in from another computer (also git, gh, package managers, ssh, container pulls)? A build, a test or a script
isn't; one that downloads by itself is not recognized.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Iterator
from urllib.parse import urlsplit

from agent.lean.delete_check import _GIT_VALUE_FLAGS, _INTERPRETER, _MAX_DEPTH, _RUNNERS, _base, _scripts, simple_commands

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


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Per program, the subcommands that bring something in from another computer ("compose pull": the first two words).
_NODE = _words("install i ci add update upgrade up outdated audit view info show search create dlx publish")
_PYTHON = _words("install download index search add update upgrade sync lock")
_SYSTEM = _words("install add update upgrade dist-upgrade full-upgrade download search fetch info refresh")
_FETCHING: dict[str, frozenset[str]] = {
    "git": _words("clone fetch pull push ls-remote") | {"submodule update", "submodule add", "remote update", "remote show",
                                                         "lfs pull", "lfs fetch", "lfs clone"},
    "svn": _words("checkout co update up export"), "hg": _words("clone pull incoming"),
    **dict.fromkeys(("npm", "pnpm", "yarn", "bun"), _NODE),
    **dict.fromkeys(("pip", "pip3", "pipx", "pipenv", "pdm", "poetry", "conda", "mamba"), _PYTHON),
    "uv": _words("add sync lock") | {"pip install", "pip sync", "pip compile", "tool install", "tool run", "tool upgrade",
                                      "python install"},
    "cargo": _words("install add update fetch search publish"), "go": _words("get") | {"mod download", "mod tidy"},
    "gem": _words("install update fetch search"), "bundle": _words("install update add"),
    "composer": _words("install update require create-project"), "rustup": _words("install update toolchain component target"),
    "deno": _words("install add cache"), "dotnet": _words("restore") | {"tool install", "add package"},
    **dict.fromkeys(("apt", "apt-get", "dnf", "yum", "apk", "zypper", "brew", "snap", "flatpak"), _SYSTEM),
    **dict.fromkeys(("docker", "podman", "nerdctl"),
                    _words("pull push search login") | {"image pull", "image push", "compose pull", "compose push"}),
    "helm": _words("pull install upgrade repo"), "ollama": _words("pull push"),
    **dict.fromkeys(("hf", "huggingface-cli"), _words("download upload")),
}
# Programs that do nothing but reach another computer (looking at their version or help aside).
_ALWAYS = _words("gh glab uvx pnpx skopeo aria2c axel yt-dlp youtube-dl dig nslookup whois drill sftp ftp lftp telnet mosh "
                 "kubectl aws gcloud az gsutil rclone")
_HOSTS = _words("ssh nc ncat netcat")
_COPIES = _words("scp rsync")
_REMOTE = re.compile(r"^(?:rsync://|(?:[\w.-]+@)?([\w.-]+|\[[0-9a-fA-F:.]+\]):)")
_VALUE_FLAGS = _GIT_VALUE_FLAGS | _words("--prefix --dir --cwd --filter -F -w --workspace --directory --project --color")
_ASKS_ABOUT_ITSELF = _words("--version -V -v --help -h version help")
_WRAPPERS = _RUNNERS | _words("find watch")


def _fetching(program: str, args: list[str]) -> bool:
    if len(args) == 1 and args[0] in _ASKS_ABOUT_ITSELF:
        return False
    plain, skip = [], False
    for word in args:
        if not skip and not word.startswith("-"):
            plain.append(word)
        skip = not skip and word in _VALUE_FLAGS
    if program in _ALWAYS:
        return bool(args)
    if program in _HOSTS:
        return any(not word.isdigit() and not _local(word) for word in plain)
    if program in _COPIES:
        remote = [match for word in plain if (match := _REMOTE.match(word))]
        return any(not (match[1] and _local(match[1])) for match in remote)
    if program in {"npx", "bunx"}:
        # A project's own tool (`npx vitest`) is local work; a starter, or one named with a version or "yes, fetch it", isn't.
        return bool({"-y", "--yes"} & set(args)) or bool(plain) and ("@" in plain[0][1:] or plain[0].startswith("create-"))
    if program in {"pacman", "yay", "paru"}:
        return any(word.startswith(("-S", "--sync")) for word in args)
    if program in {"yarn", "bundle"} and not plain:
        return True  # alone, these install
    if program == "go" and plain[:1] == ["install"]:
        return any("@" in word for word in plain[1:])
    if program == "npm" and plain[:1] == ["init"]:
        return len(plain) > 1
    if program == "npm" and plain[:1] == ["exec"]:
        return bool({"-y", "--yes"} & set(args))
    if _INTERPRETER.match(program):
        at = next((index for index, word in enumerate(args) if word == "-m" or not word.startswith("-")), len(args))
        return args[at:at + 1] == ["-m"] and args[at + 1:at + 2] in (["pip"], ["pipx"]) and _fetching(args[at + 1], args[at + 2:])
    known = _FETCHING.get(program, frozenset())
    return bool(plain) and (plain[0] in known or " ".join(plain[:2]) in known)


def fetches(command: str) -> bool:
    """Whether any part of the command is known to bring something in from another computer."""
    if downloads(command):
        return True
    for words in _commands(command):
        names = [word.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe") for word in words]
        if _fetching(names[0], words[1:]):
            return True
        start = 1
        if names[0] == "find":  # only what it runs, not the names it looks for
            start = next((at for at, name in enumerate(names) if name in {"-exec", "-execdir", "-ok", "-okdir"}), len(names))
        if names[0] in _WRAPPERS and not (names[0] == "command" and names[1:2] in (["-v"], ["-V"])):
            for at, name in enumerate(names[start:], start=start):
                if (name in _FETCHING or name in _ALWAYS | _HOSTS | _COPIES or _INTERPRETER.match(name)
                        or name in {"npx", "bunx", "pacman"}):
                    if _fetching(name, words[at + 1:]):
                        return True
                    break  # the program the wrapper runs; the words after it are its own
    return False
