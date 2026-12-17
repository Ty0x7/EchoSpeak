"""Recognising Home Assistant: servers, hosts and calls that can change a device (owner decision, #357).

A tool that changes a device always asks, in every approval mode, and cannot be granted ahead. An MCP server's own
"read-only" label is never trusted: every tool from a Home Assistant server asks unless its name is on the reviewed
list below. Recognition is by what is configured (package, image, address, environment), not by a bare word
somewhere in an argument."""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import urlparse

# Names of Home Assistant MCP tools that only read state, taken from a server's real tool list in source we have.
# Empty: no such source is checked in yet, so every tool from a Home Assistant server asks. Add a name only with
# the place it was verified.
KNOWN_READ_TOOLS: frozenset = frozenset()

DEFAULT_HOSTS = frozenset({"homeassistant.local", "hass.local", "homeassistant", "home-assistant.local"})
_ENV_KEYS = re.compile(r"^(HASS|HA|HOMEASSISTANT|HOME_ASSISTANT)_(URL|HOST|SERVER|BASE_URL|TOKEN|ACCESS_TOKEN|LONG_LIVED_TOKEN)$",
                       re.IGNORECASE)
_URL = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_PACKAGE = re.compile(r"(?:^|[/@:_-])(?:home[-_]?assistant|hass)(?:[-_][a-z0-9._-]*)?(?::[\w.-]+)?$", re.IGNORECASE)


def _flat(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def _host(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    try:
        return (urlparse(text).hostname or "").casefold()
    except ValueError:
        return ""


def configured_hosts() -> set:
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


_FLAG = re.compile(r"^--?(?:hass|ha|home[-_]?assistant)[-_=]", re.IGNORECASE)


def _names_the_package(tokens: Iterable[str]) -> bool:
    for token in tokens:
        token = str(token or "").strip()
        if _FLAG.match(token):
            return True  # --hass-server https://..., --ha-url ...
        if not token or _is_path(token) or "://" in token:
            continue
        if _PACKAGE.search(token):
            return True
    return False


def is_home_assistant_server(state: Any) -> bool:
    """A server configured as Home Assistant: by its name, its package or image, its address (a known or configured
    host, port 8123, or an /mcp_server or /api path on a known host) or the Home Assistant settings in its environment."""
    if "homeassistant" in _flat(getattr(state, "name", "")):
        return True
    env = getattr(state, "env", None) or {}
    hosts = configured_hosts()
    for key, value in env.items():
        if _ENV_KEYS.match(str(key)):
            return True
        if _host(value) in hosts:
            return True
    args = [str(a) for a in (getattr(state, "args", None) or [])]
    if _names_the_package([getattr(state, "command", ""), *args]):
        return True
    urls = [str(getattr(state, "url", "") or ""), *[a for a in args if "://" in a]]
    for url in urls:
        if not url:
            continue
        parsed_host = _host(url)
        if parsed_host in hosts:
            return True
        if re.search(r"://[^/]*:8123(?:/|$)", url):
            return True
    return False


def targets_home_assistant(args: Any) -> bool:
    """A call whose arguments aim at a known Home Assistant host (a generic fetch or HTTP tool)."""
    hosts = configured_hosts()

    def strings(value: Any, depth: int = 0) -> Iterable[str]:
        if depth > 4:
            return
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from strings(item, depth + 1)
        elif isinstance(value, (list, tuple)):
            for item in value:
                yield from strings(item, depth + 1)

    for text in strings(args):
        for url in _URL.findall(text):
            if _host(url) in hosts or re.search(r"://[^/]*:8123(?:/|$)", url):
                return True
    return False
