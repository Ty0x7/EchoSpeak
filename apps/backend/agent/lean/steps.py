"""How a finished step reads in the chat.

Every tool row starts with a present-tense label from ``toolbox.describe_call``
("Searching “budget mic”"). When the tool finishes, the row switches to a
past-tense label (``done_label``: "Searched “budget mic”") and a one-line
summary of what came back (``summarize``: "14 results · read 2 pages",
"12 tests passed", "+24 lines"). Both are derived from the call and its
output, never from what the model claims, so they can be trusted at a glance.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlparse

# Present-tense openings from describe_call -> what they read as once done.
_PAST = (
    ("Asking you", "Asked you"),
    ("Shopping for", "Checked prices for"),
    ("Searching your documents", "Searched your documents"),
    ("Searching code", "Searched code"),
    ("Searching", "Searched"),
    ("Reading", "Read"),
    ("Writing", "Wrote"),
    ("Editing", "Edited"),
    ("Running", "Ran"),
    ("Calculating", "Calculated"),
    ("Finding", "Found"),
    ("Creating", "Created"),
    ("Updating", "Updated"),
    ("Deleting", "Deleted"),
    ("Listing", "Listed"),
    ("Moving", "Moved"),
    ("Copying", "Copied"),
    ("Saving", "Saved"),
    ("Recalling", "Recalled"),
    ("Asking", "Asked"),
    ("Starting", "Started"),
    ("Checking", "Checked"),
    ("Stopping", "Stopped"),
    ("Posting on", "Posted on"),
    ("Answering", "Answered"),
    ("Closing", "Closed"),
    ("Looking at", "Looked at"),
)


def done_label(label: str) -> str:
    """'Searching “x”' -> 'Searched “x”'; labels without a known verb are kept."""
    for present, past in _PAST:
        if label.startswith(present):
            return past + label[len(present):]
    return label


def short_url(url: str, limit: int = 48) -> str:
    """'https://www.rtings.com/microphone/reviews/best' -> 'rtings.com/microphone/reviews/best'."""
    try:
        parsed = urlparse(str(url or "").strip())
    except ValueError:
        # "http://{host}:{int(ep[" (a model's half-written f-string) raised "Invalid IPv6 URL" here, inside the
        # progress label, and failed the whole turn before the tool ran (19 December 2026, five times in a row).
        return str(url or "")[:limit]
    host = (parsed.netloc or "").removeprefix("www.")
    if not host:
        return str(url or "")[:limit]
    path = parsed.path.rstrip("/")
    text = host + (path if path else "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _plural(n: int, one: str, many: str = "") -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _first_line(text: str, limit: int = 90) -> str:
    for line in str(text or "").splitlines():
        line = line.strip(" -:\t")
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


_EXIT = re.compile(r"\[exit code (-?\d+)|exit(?:code)?[=: ]+(-?\d+)", re.IGNORECASE)
# Only a test runner's own summary line is a test count (16 December: curl's "port 34514 failed" was shown as
# "Tests: 34,514 failed"). The last summary in the output wins.
_COUNT_WORD = r"(?:passed|failed|errors?|skipped|deselected|xfailed|xpassed|warnings?|rerun)"
_SUMMARY_LINES = (
    re.compile(r"(?m)^\s*Tests:\s+(.*\d+ (?:passed|failed)\b.*)$"),                                   # jest
    re.compile(r"(?m)^\s*Tests\s+(.*\d+ (?:passed|failed)\b.*)$"),                                    # vitest
    re.compile(rf"(?m)^[=\s]*((?:\d+ {_COUNT_WORD},?\s*)+)(?:in [\d.]+\s*s\b[^=\n]*)?[=\s]*$"),        # pytest
)
_MOCHA = re.compile(r"(?m)^\s*(\d+) (passing|failing)\b")
_CARGO = re.compile(r"test result: \w+\. (\d+) passed; (\d+) failed")
_GO = re.compile(r"(?m)^\s*--- (PASS|FAIL): ")


def _test_counts(output: str) -> tuple[Optional[int], Optional[int]]:
    """(passed, failed) from a test runner's summary; None for what it didn't say."""
    def num(word: str, line: str) -> Optional[int]:
        found = re.search(rf"(\d+) {word}\b", line)
        return int(found.group(1)) if found else None

    for pattern in _SUMMARY_LINES:
        found = pattern.findall(output)
        if found:
            return num("passed", found[-1]), num("failed", found[-1])
    mocha = {kind: int(n) for n, kind in _MOCHA.findall(output)}
    if mocha:
        return mocha.get("passing"), mocha.get("failing")
    cargo = _CARGO.findall(output)
    if cargo:
        return sum(int(p) for p, _ in cargo), sum(int(f) for _, f in cargo)
    go = _GO.findall(output)
    if go:
        return go.count("PASS"), go.count("FAIL")
    return None, None


_WHERE = re.compile(r"\A\[[^\]\n]*· (sandbox|this PC) ·")


def where_tag(name: str, output: str) -> str:
    """Where a terminal command ran, from its result header: "in sandbox", "on this PC", or "" (not run / not a command)."""
    if name not in {"terminal", "terminal_run"}:
        return ""
    found = _WHERE.match((output or "").lstrip())
    return "" if not found else ("on this PC" if found.group(1) == "this PC" else "in sandbox")


def _terminal_summary(output: str) -> str:
    passed, failed = _test_counts(output)
    if passed is not None or failed is not None:
        parts = []
        if passed is not None:
            parts.append(f"{passed:,} passed")
        if failed is not None:
            parts.append(f"{failed:,} failed")
        return "Tests: " + ", ".join(parts)
    if "still running" in output or "started in the background" in output:
        return "Still running in the background"
    match = _EXIT.search(output)
    code = int(next(g for g in match.groups() if g is not None)) if match else None
    tail = ""
    for line in reversed([line.strip() for line in output.splitlines() if line.strip()]):
        if not line.startswith("[") and not line.lower().startswith("hint:"):
            tail = line[:80]
            break
    if code is None:
        return tail
    return ("Done" if code == 0 else f"Exit code {code}") + (f" · {tail}" if tail else "")


def _lines(text: Any) -> int:
    value = str(text or "")
    return value.count("\n") + 1 if value else 0


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def _page_text(output: str) -> str:
    """Drop the metadata lines safe_web_fetch puts around the page text."""
    kept = [line for line in output.splitlines() if not re.match(r"^\s*(source_id|url|final_url|title|content_type|"
                                                                 r"retrieved_at|status|links?)\s*[=:]", line, re.IGNORECASE)]
    return "\n".join(kept)


# The page reader's refusals (agent/safe_web_retrieval.py), in the words the user sees on the step. Session 1b, left
# open: a blocked local address showed only "Failed: execution_status=error" while the model was told why.
_FETCH_ERROR = re.compile(r"(?m)^\s*safe_fetch_error=([A-Za-z_]+):\s*(.+?)\s*$")
_FETCH_REASONS = {
    "destination_not_public": "this PC and local network addresses are never read by the web reader",
    "port_not_allowed": "the web reader opens only standard web ports (80 and 443)",
    "scheme_not_allowed": "the web reader opens only http and https links",
    "dns_failed": "that address couldn't be looked up (it may not exist, or this PC may be offline)",
}


def _local_url(url: str) -> bool:
    """Whether a link points at this PC or the local network (by its host as written)."""
    import ipaddress
    from urllib.parse import urlsplit
    try:
        host = (urlsplit(url).hostname or "").strip("[]").lower()
    except ValueError:
        return False
    if host in {"localhost", ""} or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa")):
        return bool(host)
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified


def task_list_label(output: str) -> str:
    """The checklist's tool row (design spec §3.8): "Planned 8 steps", "Step 3 done · 3 of 8"."""
    text = str(output or "")
    if planned := re.match(r"Checklist saved \((\d+) steps\)", text):
        return f"Planned {planned.group(1)} steps"
    ticks = re.findall(r"Step (\d+) done \((\d+) of (\d+)\)", text)
    if ticks:
        n, done, total = ticks[-1]
        return f"Step {n} done · {done} of {total}"
    if changed := re.match(r"Plan changed: (\d+) steps left", text):
        return f"Plan changed · {changed.group(1)} steps left"
    if text.startswith("Kept."):
        return "Kept a note"
    return _first_line(text, 80)


def summarize(name: str, args: dict[str, Any], ok: bool, output: str, meta: dict[str, Any] | None = None) -> str:
    """One short line about what the step produced, or why it failed."""
    output = str(output or "")
    meta = meta or {}
    if not ok:
        refused = _FETCH_ERROR.search(output) if name == "safe_web_fetch" else None
        if refused:
            code = refused.group(1)
            if code in {"port_not_allowed", "invalid_url"} and _local_url(str(args.get("url") or "")):
                code = "destination_not_public"   # 127.0.0.1:8099 fails the port rule first; "local" is the reason
            return f"Failed: {_FETCH_REASONS.get(code) or _first_line(refused.group(2), 80)}"
        if name == "safe_web_fetch":           # its status lines are for the model, not a reason
            output = "\n".join(line for line in output.splitlines()
                                if not line.strip().startswith(("execution_status=", "result_state=")))
        reason = _first_line(output.removeprefix("Error:").strip(), 80)
        return f"Failed: {reason}" if reason else "Failed"
    if name == "ask_user":
        return f"You chose: {_first_line(output.removeprefix('The user answered:').strip(), 80)}"
    if name == "task_list":
        return task_list_label(output)
    if name == "web_search":
        results = int(meta.get("results") or 0)
        pages = int(meta.get("pages") or 0)
        if not results:
            return "Search isn't working" if output.startswith("Web search failed") else "No results"
        return _plural(results, "result") + (f" · read {_plural(pages, 'page')}" if pages else "")
    if name == "safe_web_fetch":
        words = int(meta.get("words") or _words(_page_text(output)))
        return f"Read {_plural(words, 'word')}" if words else "Read the page"
    if name in {"terminal", "terminal_run"}:
        return _terminal_summary(output)
    if name == "file_write":
        return f"+{_plural(_lines(args.get('content') or args.get('text')), 'line')}"
    if name == "file_edit":
        added = _lines(args.get("new_text") or args.get("new_string"))
        removed = _lines(args.get("old_text") or args.get("old_string"))
        return f"+{added} −{removed} lines"
    if name == "file_read":
        return _plural(_lines(output), "line")
    if name == "file_list":
        entries = [line for line in output.splitlines() if line.strip() and not line.startswith(("[", "Folder", "Directory"))]
        return _plural(len(entries), "item")
    if name in {"file_search", "file_find"}:
        hits = [line for line in output.splitlines() if line.strip() and not line.lower().startswith(("no ", "found "))]
        return _plural(len(hits), "match", "matches") if hits else "No matches"
    if name == "product_search":
        products = int(meta.get("products") or 0)
        return _plural(products, "product") if products else _first_line(output, 60)
    if name in {"image_search", "video_search"}:
        found = int(meta.get("items") or 0)
        return _plural(found, "image" if name == "image_search" else "video") if found else ""
    if name == "memory_search":
        found = sum(1 for line in output.splitlines() if line.startswith("- "))
        return _plural(found, "memory", "memories") if found else "Nothing saved about that"
    if name == "memory_save":
        return "Already remembered" if output.startswith("Already") else "Saved"
    if name in {"create_artifact", "update_artifact"}:
        return "Saved to Artifacts"
    return ""


def widget_counts(widgets: list[dict[str, Any]] | None) -> dict[str, int]:
    """Counts the summary can use from a tool's cards (products, images, videos)."""
    counts: dict[str, int] = {}
    for widget in widgets or []:
        kind = str(widget.get("type") or "")
        data = widget.get("data") or {}
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list):
            if kind == "product_carousel":
                counts["products"] = counts.get("products", 0) + len(items)
            elif kind == "media":
                counts["items"] = counts.get("items", 0) + len(items)
    return counts


# Questions where reading a couple of sources (not just snippets) makes the answer trustworthy.
_READ_WORTHY = re.compile(
    r"(?i)\b(best|vs\.?|versus|compare|comparison|review|reviews|price|prices|pricing|cheapest|"
    r"worth it|top \d+|which (?:one|is better)|recommend\w*|latest|release date)\b"
)


def default_reads(query: str) -> int:
    """How many top results web_search reads when the model didn't say: 2 for comparisons, prices, 'best X'."""
    return 2 if _READ_WORTHY.search(query or "") else 0


_RESULT_URL = re.compile(r"^\s*URL:\s*(\S+)", re.MULTILINE)


def result_urls(search_output: str) -> list[str]:
    """Result links in web_search's own order, without duplicates."""
    return list(dict.fromkeys(_RESULT_URL.findall(search_output or "")))


_RESULT_BLOCK = re.compile(r"^\d+\.\s.*?(?=^\d+\.\s|\Z)", re.MULTILINE | re.DOTALL)


def result_blocks(search_output: str) -> list[tuple[str, str]]:
    """(url, the result's title, snippet and extract) per web_search result, in ranked order."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for block in _RESULT_BLOCK.findall(search_output or ""):
        match = _RESULT_URL.search(block)
        if match and match.group(1) not in seen:
            seen.add(match.group(1))
            out.append((match.group(1), block))
    return out


def page_problem(fetch_output: str) -> str:
    """Why a safe_web_fetch result can't serve as evidence, or "" when it can."""
    text = fetch_output or ""
    if "safe_fetch_error=" in text:
        return text.split("safe_fetch_error=", 1)[1].split("\n", 1)[0][:160]
    match = re.search(r"^quality=(\{.*\})$", text, re.MULTILINE)
    if not match:
        return ""
    try:
        import json
        quality = json.loads(match.group(1))
    except ValueError:
        return ""
    if quality.get("status", "ok") != "ok":
        return {"js_required": "needs JavaScript", "login_wall": "behind a sign-in", "blocked": "blocked automated access",
                "not_found": "page not found", "thin": "almost no text"}.get(quality["status"], quality["status"])
    if quality.get("relevance", 1.0) < 0.2:
        return "doesn't discuss the question"
    return ""
