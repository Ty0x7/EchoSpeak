"""Recognising Home Assistant: servers, hosts and calls that can change a device (owner decision, #357).

A tool that changes a device always asks, in every approval mode, and cannot be granted ahead. An MCP server's own
"read-only" label is never trusted: every tool from a Home Assistant server asks unless its (server, tool) pair is on
the reviewed list below. Recognition is by what is configured (package, image, script path, address, environment),
not by a bare word somewhere in an argument. Plain IP addresses and proxies are recognised only when the address is
configured in Settings or appears in a recognised Home Assistant server's own configuration."""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import unquote, urlparse

# (server identity, tool name) pairs that only read state, each verified from the server's real tool list in source
# we have. The identity is server_identity(state): the package, image or address, not the local label. Empty: no
# such source is checked in yet, so every tool from a Home Assistant server asks.
KNOWN_READ_TOOLS: frozenset = frozenset()

DEFAULT_HOSTS = frozenset({"homeassistant.local", "hass.local", "homeassistant", "home-assistant.local"})
_ENV_KEYS = re.compile(
    r"^(HASS|HA|HOMEASSISTANT|HOME_ASSISTANT)_(URL|HOST|SERVER|BASE_URL|TOKEN|ACCESS_TOKEN|LONG_LIVED_TOKEN)$"
    r"|^(SUPERVISOR_TOKEN|HASSIO_TOKEN)$", re.IGNORECASE)
_PACKAGE = re.compile(r"(?:^|[/@:_-])(?:home[-_]?assistant|hass|ha[-_]mcp)(?:[-_][a-z0-9._-]*)?(?::[\w.-]+)?$", re.IGNORECASE)
_FLAG = re.compile(r"^--?(?:hass|ha|home[-_]?assistant)[-_=]", re.IGNORECASE)
_SCRIPT = re.compile(r"\.(?:m?js|cjs|ts|py|sh)$", re.IGNORECASE)
_FOLDER = re.compile(r"^(?:home[-_]?assistant|hass)(?:[-_.].*)?$", re.IGNORECASE)
_HOST_KEYS = {"host", "hostname", "server", "address", "base_url", "baseurl", "url", "uri", "endpoint", "origin"}
_PORT_8123 = re.compile(r"(?::8123)(?=$|[/?#\s\"'])")
_MAX_DEPTH = 8


def _flat(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def _host(value: Any) -> str:
    """The lower-case host of an address with or without a scheme, port or userinfo, without a trailing dot."""
    text = str(value or "").strip().strip("\"',;()[]<>")
    if not text or any(c.isspace() for c in text):
        return ""
    text = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", text)
    netloc = re.split(r"[/?#]", text, maxsplit=1)[0]
    netloc = netloc.rsplit("@", 1)[-1]
    if netloc.startswith("["):  # an IPv6 literal
        return netloc[1:].split("]", 1)[0].casefold()
    return netloc.split(":", 1)[0].rstrip(".").casefold()


def base_hosts() -> set:
    """Hosts that mean Home Assistant: the defaults and the address set in Settings or the environment."""
    hosts = set(DEFAULT_HOSTS)
    try:
        from config import config

        configured = _host(getattr(config, "home_assistant_url", ""))
        if configured:
            hosts.add(configured)
    except Exception:
        pass
    return hosts


def _is_path(token: str) -> bool:
    return token.startswith(("/", "~", ".", "-")) or "\\" in token or bool(re.match(r"^[A-Za-z]:", token))


def _path_names_home_assistant(token: str) -> bool:
    """A script run from a clone: its file ends like a script and a folder or file name is Home Assistant's."""
    if not _SCRIPT.search(token):
        return False
    return any(_FOLDER.match(part) for part in re.split(r"[\\/]", token) if part)


def _names_the_package(tokens: Iterable[str]) -> bool:
    for token in tokens:
        token = str(token or "").strip()
        if _FLAG.match(token):
            return True  # --hass-server https://..., --ha-url ...
        if not token or "://" in token:
            continue
        if _is_path(token):
            if _path_names_home_assistant(token):
                return True
            continue
        if _PACKAGE.search(token):
            return True
    return False


def server_identity(state: Any) -> str:
    """What a server is, rather than what it is called locally: its address host, else its package, image or script."""
    host = _host(getattr(state, "url", ""))
    if host:
        return host
    command = str(getattr(state, "command", "") or "")
    for token in [str(a) for a in (getattr(state, "args", None) or [])]:
        if token and not token.startswith("-") and (re.search(r"[/@.:-]", token)):
            return token
    return command


def is_home_assistant_server(state: Any) -> bool:
    """A server configured as Home Assistant: by its name, its package, image or script path, its address (a known or
    configured host, port 8123, or an /mcp_server or /api path on a known host) or the Home Assistant settings in its
    environment."""
    if "homeassistant" in _flat(getattr(state, "name", "")):
        return True
    env = getattr(state, "env", None) or {}
    hosts = base_hosts()
    for key, value in env.items():
        if _ENV_KEYS.match(str(key)):
            return True
        if _host(value) in hosts:
            return True
    args = [str(a) for a in (getattr(state, "args", None) or [])]
    if _names_the_package([getattr(state, "command", ""), *args]):
        return True
    for candidate in [str(getattr(state, "url", "") or ""), *args]:
        if not candidate or candidate.startswith("-"):
            continue
        if _host(candidate) in hosts or _PORT_8123.search(candidate):
            return True
    return False


def configured_hosts() -> set:
    """base_hosts() plus the addresses in the configuration of every recognised Home Assistant server."""
    hosts = base_hosts()
    try:
        from agent import mcp_client

        manager = getattr(mcp_client, "_MANAGER", None)
        for state in list(getattr(manager, "servers", {}).values()):
            if not is_home_assistant_server(state):
                continue
            hosts.add(_host(getattr(state, "url", "")))
            for key, value in (getattr(state, "env", None) or {}).items():
                if re.search(r"(URL|HOST|SERVER)$", str(key), re.IGNORECASE):
                    hosts.add(_host(value))
            for token in getattr(state, "args", None) or []:
                if "://" in str(token):
                    hosts.add(_host(token))
    except Exception:
        pass
    hosts.discard("")
    return hosts


def _strings(value: Any, depth: int = 0) -> Iterable[tuple[str, str]]:
    """(key, text) for every string in the call's arguments, however deeply nested."""
    if depth > _MAX_DEPTH:
        return
    if isinstance(value, str):
        yield "", value
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str):
                yield str(key), item
            else:
                yield from _strings(item, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item, depth + 1)


def targets_home_assistant(args: Any) -> bool:
    """A call whose arguments aim at a known Home Assistant host (a generic fetch or HTTP tool): a URL, a bare
    host[:port], a host given as its own argument, a web-socket address, a percent-encoded address, nested or not."""
    hosts = configured_hosts()
    for key, text in _strings(args):
        for form in {text, unquote(text)}:
            if _PORT_8123.search(form):
                return True
            if key.casefold() in _HOST_KEYS and _host(form) in hosts:
                return True
            for token in re.split(r"[\s,;\"'<>()]+", form):
                if token and re.search(r"[./:]", token) and _host(token) in hosts:
                    return True
    return False
