"""Chat's execution layer over the shared Lean loop (docs/research/chat-orchestration.md).

The loop itself is the documented agent-runner cycle (call the model, run the tools it
asks for, return their outputs, repeat until it answers), and Chat keeps it. What a
general-purpose assistant adds around that cycle, and what this module supplies:

- **Evidence ledger.** Every tool result is recorded as evidence: searches and the URLs
  they returned, pages actually opened, files read, memory looked up. This is EchoSpeak's
  equivalent of the Responses API's search actions (search / open_page) and its source list.
- **Citation provenance.** Before an answer is accepted, the links in it are checked against
  that ledger (plus sources read earlier in this chat and links the user gave). A link to a
  page nothing retrieved is a likely fabrication; an answer built on pages it read but cites
  none of them is ungrounded. Either gets one correction request, like an output guardrail.
  Links in an answer that used no research are left alone (and traced as unverified).
- **A budget that still answers.** Chat gets a step budget sized to its model profile, and
  running out produces a final answer from what was found (the runner's max-turns fallback),
  never "press Continue".
- **Model profile.** Small local models (about 9B parameters or fewer) get a compact prompt
  and a smaller tool set up front; larger and API models get the full Chat instructions.
  The selected model is never changed.
- **Run trace.** One record per Chat turn: profile, context sections and sizes, tools offered,
  each call and outcome, evidence, the citation audit, stop reason and token usage. No
  reasoning text and no prompt bodies (the Agents SDK's sensitive-data default, inverted).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

# Step budgets. A step is one model call plus the tools it asked for (several can run at once,
# and web_search can open pages in the same step), so 10 steps covers several searches,
# reading and a synthesis; a small model gets less rope.
BUDGETS = {"full": 10, "compact": 6}
# Steps a turn gains for the work it does in a connected app: one per call, at most this many. The research budget
# keeps a small model from searching in circles, but a request that is itself app work ("create the account, verify
# the email, sign in") spent it all: a clean X1 comparison (18 November 2026) ended 6 of 9 failures at the 6-step
# limit, mid-task, with "Now let me verify the email" delivered as the answer.
APP_STEPS = 4
GRACE_PROMPT = ("[EchoSpeak]: This answer's research budget is used up. Answer the user now, without tools, "
                "using only what you found. Cite the pages you read with inline links, and say plainly what you "
                "couldn't confirm.")
SMALL_MODEL_BILLIONS = 9.0
_SIZE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d)?)\s*b(?![a-z0-9])", re.I)
# A mixture-of-experts name's active count: the "A3B" of "Qwen4-35B-A3B", the "a3b" of "qwen3-30b-a3b".
_ACTIVE_SIZE = re.compile(r"(?<![a-z0-9.])a(\d{1,3}(?:\.\d)?)\s*b(?![a-z0-9])", re.I)
_LINK = re.compile(r"\[([^\]]{1,300})\]\((https?://[^)\s]+)\)|(?<![(\[<])\b(https?://[^\s)<>\]]+)")
_URL = re.compile(r"https?://[^\s)<>\]\"'`]+")
_TRACKING = re.compile(r"^(utm_[a-z]+|fbclid|gclid|ref|ref_src)$", re.I)
SELF_REPO = "https://github.com/Ty0x7/EchoSpeak"
SELF_RELEASES = f"{SELF_REPO}/releases"
_SELF = re.compile(r"(?i)\becho ?speak\b")
# Not a bare "version": "what version is this?" is about the running app, which the prompt already states.
# Fetching the releases page for it cost two calls and 20 seconds (live audit replay, 17 November 2026).
_SELF_UPDATES = re.compile(r"(?i)\b(latest|newest|recent|new|updates?|changes?|changelog|releases?|pull requests?|prs?|what'?s new)\b")
# A page that covers less than this share of the question's terms doesn't support an answer to it.
_SELF_UPDATE_REQUEST = re.compile(
    r"(?i)^\s*(?:please\s+)?(?:what(?:['’]s| is| are)|when(?:['’]s| was| is)|any|has|did|"
    r"check|show(?: me)?|tell me|look up|find|list|summarize|give me)\b"
)
_RELEASE_TOPIC = re.compile(r"(?i)\b(?:releases?|changelog)\b")
_OWN_RELEASE_TOPIC = re.compile(
    r"(?i)\becho ?speak(?:['’]s)?\s+(?:(?:current|latest|newest|recent|published|last)\s+)*(?:releases?|changelog)\b"
    r"|\b(?:releases?(?: history| notes)?|changelog)\s+(?:of|for|from|in)\s+echo ?speak\b"
)
_COMBINED_REQUEST = re.compile(r"(?i)[;\r\n]|[.!?]\s+\S|\b(?:and|then|compare|compared|comparing|versus|vs)\b")
_RELEASE_ACCESS_ERROR = re.compile(r"(?m)^safe_fetch_error=http_error:[^\n]*\bHTTP (401|403|404)\b")
_RELEASE_READER = re.compile(r"(?i)^(?:github_)?(?:get|list|fetch|read|search)[_a-z0-9]*release")
RELEVANT = 0.34
SEARCH_TOOLS = {"web_search", "image_search", "video_search", "product_search"}
PAGE_TOOLS = {"safe_web_fetch", "youtube_transcript"}
FILE_TOOLS = {"file_read", "file_search", "file_find", "file_list", "document_search", "agent_sessions"}
MEMORY_TOOLS = {"memory_search", "chat_search"}
# Work in the attached project. Once a turn does any of it, the turn is engineering and the research
# step budget no longer applies (ChatRun.step_limit); a turn that only looks things up keeps it.
PROJECT_TOOLS = FILE_TOOLS | {"terminal", "process_output", "process_stop", "file_write", "file_edit", "file_delete",
                              "file_move", "file_copy", "checkpoint_undo", "set_objective", "project_status"}
_YEAR = re.compile(r"(?<!\d)(20\d\d)(?!\d)")


def model_billions(model: str) -> Optional[float]:
    """Parameter count from a model id ("qwen3-4b", "gemma-3n-e4b", "llama-3.2-3b-instruct"), when it says.

    A mixture-of-experts name counts by its total: "Qwen4-35B-A3B" is 35, not its 3B active (#334). Lab, campaign
    c1: the same file served as full (`Qwen4-35B`) vs compact (`Qwen4-35B-A3B`) passed 18 vs 16 of 18 tasks, median
    16.4 vs 20.4 s per task. An active count is used only when the name gives no other size.
    """
    name = str(model or "").replace("_", "-")
    sizes = [float(m.group(1)) for m in _SIZE.finditer(_ACTIVE_SIZE.sub("-", name))]
    if not sizes:
        sizes = [float(m.group(1)) for m in _ACTIVE_SIZE.finditer(name)]
    return min(sizes) if sizes else None


def profile_for(model: str, *, local: bool) -> str:
    """"compact" for small local models (9B or fewer in total), "full" for everything else (API models, bigger
    or unknown sizes, mixture-of-experts models over 9B in total whatever their active count)."""
    size = model_billions(model)
    return "compact" if local and size is not None and size <= SMALL_MODEL_BILLIONS else "full"


def _host(url: str) -> str:
    """The link's host for a note; a malformed link (an unbalanced "[" raises "Invalid IPv6 URL") is shown as written."""
    try:
        return urlsplit(url).netloc or url
    except ValueError:
        return url[:60]


def normalize_url(url: str) -> str:
    """Comparable form: no fragment, no tracking parameters, no trailing slash, lower-case host."""
    try:
        parts = urlsplit(str(url or "").strip().rstrip(".,;:!?"))
    except ValueError:
        return ""
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    query = "&".join(p for p in parts.query.split("&") if p and not _TRACKING.match(p.split("=", 1)[0]))
    host = parts.netloc.lower().removeprefix("www.")
    return urlunsplit(("https", host, parts.path.rstrip("/") or "", query, ""))


CORPUS_LIMIT = 400_000
_FIGURE = re.compile(r"(?<![\w.])(?:[$€£¥]\s?)?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|percent\b|per cent\b|bps\b|[kKmMbBtT]\b|"
                     r"thousand\b|million\b|billion\b|trillion\b))?")


def _digits(value: str) -> str:
    return re.sub(r"[^\d.]", "", value.replace(",", "")).strip(".")


def unsupported_figures(text: str, corpus: list[str], user_message: str = "") -> list[str]:
    """Figures in the answer (money, percentages, decimals, large or scaled numbers) that appear in nothing retrieved.

    Years, list numbers and small counts aren't figures; numbers the user gave are theirs. A figure is
    supported when its digits occur in any retrieved text (a page or a search result).
    """
    haystack = re.sub(r"(?<=\d),(?=\d)", "", " ".join(corpus))
    given = {_digits(m.group(0)) for m in _FIGURE.finditer(user_message or "")}
    out: list[str] = []
    for match in _FIGURE.finditer(re.sub(r"\]\([^)]*\)", "]", text or "")):  # link targets aren't claims
        raw = match.group(0).strip()
        digits = _digits(raw)
        if not digits or digits in given:
            continue
        figure_like = (bool(re.search(r"[$€£¥%]|percent|per cent|bps|[kKmMbBtT]$|thousand|million|billion|trillion", raw))
                       or "." in digits or (len(digits) >= 4 and not re.fullmatch(r"(19|20)\d\d", digits)))
        if not figure_like:
            continue
        if digits not in haystack and raw not in out:
            out.append(raw)
    return out


def unlink(text: str, urls: set[str]) -> str:
    """The answer with links to these URLs turned into plain words (Markdown links keep their label)."""
    def markdown(match: re.Match) -> str:
        return match.group(1) if normalize_url(match.group(2)) in urls else match.group(0)

    out = re.sub(r"\[([^\]]{1,300})\]\((https?://[^)\s]+)\)", markdown, text or "")

    def bare(match: re.Match) -> str:
        url = match.group(0).rstrip(".,;:!?")
        return f"`{url}`" + match.group(0)[len(url):] if normalize_url(url) in urls else match.group(0)

    return re.sub(r"(?<![(\[<`])\bhttps?://[^\s)<>\]`]+", bare, out)


def _quality(block: str) -> dict[str, Any]:
    """The quality line safe_web_fetch adds (agent/source_router.py assess), or {} for older outputs."""
    import json
    match = re.search(r"^quality=(\{.*\})$", block or "", re.M)
    if not match:
        return {}
    try:
        return json.loads(match.group(1))
    except ValueError:
        return {}


def links_in(text: str) -> list[str]:
    """URLs the answer links to, Markdown links and bare URLs alike, in order."""
    found = []
    for match in _LINK.finditer(text or ""):
        # A bare URL ending a sentence keeps the sentence's full stop out of it.
        url = match.group(2) or (match.group(3) or "").rstrip(".,;:!?")
        if url and url not in found:
            found.append(url)
    return found


@dataclass
class Evidence:
    kind: str  # search | page | file | memory
    ref: str   # query, URL or path
    tool: str
    step: int
    ok: bool


@dataclass
class ChatRun:
    session_id: str
    model: str = ""
    provider: str = ""
    profile: str = "full"
    user_message: str = ""
    earlier_sources: list[dict[str, str]] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)   # URLs any result showed (search results, pages)
    read: set[str] = field(default_factory=set)   # URLs actually opened and read
    calls: list[dict[str, Any]] = field(default_factory=list)
    nudges: list[str] = field(default_factory=list)
    pages: dict[str, dict[str, Any]] = field(default_factory=dict)  # URL -> quality (status, relevance, age)
    corpus: list[str] = field(default_factory=list)  # text of what was retrieved this turn, for checking figures
    reviewed: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)
    audit: dict[str, Any] = field(default_factory=dict)
    started: float = field(default_factory=time.time)
    # Echo with a trusted project attached (docs/research/agent-first.md): the same evidence ledger,
    # citation review and research budget as any conversation, until the turn starts project work.
    engineering: bool = False       # engineering tools are offered this turn
    project_work: bool = False      # the turn has used one
    page_reads: dict[str, int] = field(default_factory=dict)
    advice: list[str] = field(default_factory=list)
    app_calls: int = 0              # calls to a connected app's own tools (mcp__…)

    @property
    def budget(self) -> int:
        return BUDGETS.get(self.profile, BUDGETS["full"])

    @property
    def ceiling(self) -> int:
        """The most steps a conversation turn can reach: the research budget plus the connected-app allowance."""
        return self.budget + APP_STEPS

    def chat_steps(self) -> int:
        """Chat's step limit right now (LeanTurn.step_limit): the research budget, plus one step for each connected-app
        call so far (up to APP_STEPS). Searching and reading never raise it."""
        return self.budget + min(self.app_calls, APP_STEPS)

    def step_limit(self) -> int:
        """The step limit for a turn that can also engineer (LeanTurn.step_limit): the research budget
        while it only looks things up, and no limit of its own (0) once it works in the project."""
        return 0 if self.project_work else self.budget

    # ── advice under a tool result ───────────────────────────────────────
    def advise(self, name: str, args: dict[str, Any], ok: bool) -> str:
        """A note EchoSpeak adds under one result (LeanTurn.result_note), or "".

        Two failures from one recorded answer (conversation audit, 16 November 2026): a search for
        "Edmonton Oilers next game 2024" asked in November 2026, and the same schedule page read three
        times. The clock is in the prompt, but a small model searches from its training year; the
        check is made here, where the query is known.
        """
        notes: list[str] = []
        if name in SEARCH_TOOLS:
            query = str(args.get("query") or args.get("q") or "")
            stale = stale_years(query, self.user_message)
            if stale:
                from datetime import datetime
                now = datetime.now().astimezone()
                notes.append(f"Today is {now.strftime('%B %d, %Y')}. This search asked for {', '.join(stale)}, which the "
                             "user did not mention. If they want what is current, these results are out of date: "
                             f"search again with {now.year} (or without a year) before you answer.")
        if name in PAGE_TOOLS:
            key = normalize_url(str(args.get("url") or args.get("video") or ""))
            if key:
                self.page_reads[key] = self.page_reads.get(key, 0) + 1
                if self.page_reads[key] == 2:
                    notes.append("You already read this page in this request; the text above is the same page. "
                                 "It won't change by reading it again: answer from it, or say what it doesn't show.")
        self.advice.extend(note[:200] for note in notes)
        return " ".join(notes)

    # ── evidence ─────────────────────────────────────────────────────────
    # ── deterministic retrieval of what the user pointed at ─────────────
    def wants_own_releases(self) -> bool:
        urls = [normalize_url(url).casefold() for url in _URL.findall(self.user_message)]
        if urls and urls != [normalize_url(SELF_RELEASES).casefold()]:
            return False
        request = _URL.sub("", self.user_message).strip()
        return bool(_SELF_UPDATE_REQUEST.match(request) and _RELEASE_TOPIC.search(request)
                    and (_OWN_RELEASE_TOPIC.search(request) or urls) and not _COMBINED_REQUEST.search(request)
                    and not re.search(r"(?i)\b(?:pull requests?|prs?)\b", request))

    @staticmethod
    def github_release_reader(entry: Any) -> bool:
        name = str(getattr(entry, "name", ""))
        server = str(getattr(entry, "mcp_server", "")).split(":")[-1] or name.partition("__")[2].partition("__")[0]
        return bool(getattr(entry, "origin", "") in {"connection", "mcp"} and not getattr(entry, "is_action", False)
                    and re.search(r"\bgithub\b", server.replace("_", " "), re.I)
                    and _RELEASE_READER.match(name.rsplit("__", 1)[-1]))

    def release_access_reply(self, _timeline: list[dict[str, Any]]) -> Optional[str]:
        """Answer from the failed authoritative fetch when the connection cannot read it."""
        for call in self.calls:
            if code := call.get("release_access_status"):
                from version import APP_VERSION

                return (f"GitHub returned HTTP {code} for EchoSpeak’s release history with the current access. "
                        f"I couldn’t verify the remote releases. The running EchoSpeak version is {APP_VERSION}.")
        return None

    def prefetch(self) -> list[tuple[str, dict[str, Any]]]:
        """Addresses the user gave are read before the model's first call (LeanTurn.prefetch).

        A small model shouldn't have to notice a URL to read it. These go through the normal
        tool path (Chat's guard, policy, privacy mode, approvals, evidence), like any call.
        """
        from agent.search_rank import urls_in
        urls = urls_in(self.user_message)[:3]
        first = re.split(r"(?<=[.!?])\s+|\n", self.user_message.strip(), maxsplit=1)[0]
        if self.wants_own_releases():
            urls = [SELF_RELEASES]
        elif not urls and _SELF_UPDATE_REQUEST.match(first) and _SELF.search(first) and _SELF_UPDATES.search(first):
            # "What's new in EchoSpeak?": the app knows its own source. Other apps share the name, and a
            # web search for it found them (live test, 11.11.3).
            urls = [f"{SELF_REPO}/pulls", f"{SELF_REPO}/releases"]
        objective = re.sub(r"https?://\S+", " ", self.user_message).strip() or self.user_message
        return [("safe_web_fetch", {"url": url, "objective": objective[:300], "max_text_chars": 12000}) for url in urls]

    # ── evidence ─────────────────────────────────────────────────────────
    def _page(self, url: str, block: str, tool: str, step: int) -> None:
        """One opened page: usable evidence only when it loaded, has content and covers the question."""
        key = normalize_url(url)
        if not key:
            return
        quality = _quality(block)
        if "safe_fetch_error=" in block:
            quality = {"status": "error", "error": block.split("safe_fetch_error=", 1)[1].split("\n", 1)[0][:120]}
        self.pages[key] = quality
        usable = quality.get("status", "ok") == "ok"
        self.evidence.append(Evidence("page", key, tool, step, usable))
        if not usable:
            return
        self._keep(block)
        self.read.add(key)
        self.seen.add(key)
        if quality.get("source", "page") != "page":
            # An API listing (pull requests, releases…): each record's own URL is part of what was read.
            for item in _URL.findall(block):
                if item_key := normalize_url(item):
                    self.read.add(item_key)
                    self.pages.setdefault(item_key, {**quality, "listed_in": key})

    def observe(self, name: str, args: dict[str, Any], ok: bool, output: str, step: int,
                duration_ms: int = 0, meta: Optional[dict[str, Any]] = None) -> None:
        """Record one finished tool call (LeanTurn.tool_observer)."""
        from agent.lean.steps import result_urls
        meta = dict(meta or {})
        row: dict[str, Any] = {"tool": name, "ok": bool(ok), "step": step, "ms": int(duration_ms or 0)}
        text = str(output or "")
        if name in SEARCH_TOOLS:
            query = str(args.get("query") or args.get("q") or "")
            row["query"] = query[:200]
            self.evidence.append(Evidence("search", query[:200], name, step, ok))
            if ok:
                # Seen = the results' own links, not every URL that appears inside a page.
                head = text.split("\n## Pages read", 1)[0]
                self.seen.update(u for u in (normalize_url(x) for x in result_urls(head)) if u)
                self._keep(head)
                row["results"] = int(meta.get("results") or 0)
                # web_search(read=N) opens results in the same step; each page is headed "### <url>".
                for match in re.finditer(r"^### (https?://\S+)\n(.*?)(?=^### https?://|^## Not used|\Z)", text, re.M | re.S):
                    self._page(match.group(1), match.group(2), name, step)
                row["pages"] = int(meta.get("pages") or 0)
                row["skipped"] = int(meta.get("skipped") or 0)
        elif name in PAGE_TOOLS:
            url = str(args.get("url") or args.get("video") or "")
            row["url"] = normalize_url(url) or url[:200]
            if (name == "safe_web_fetch" and row["url"] == normalize_url(SELF_RELEASES)
                    and text.startswith("execution_status=error\nresult_state=insufficient_evidence\n")
                    and (error := _RELEASE_ACCESS_ERROR.search(text))):
                row["release_access_status"] = int(error[1])
            if ok:
                self._page(url, text, name, step)
                row["quality"] = self.pages.get(normalize_url(url), {}).get("status", "?")
            else:
                self.evidence.append(Evidence("page", row["url"], name, step, False))
        elif name == "research_notebook":
            if ok:
                self.seen.update(u for u in (normalize_url(x) for x in _URL.findall(text)) if u)
        elif name in FILE_TOOLS:
            path = str(args.get("path") or args.get("pattern") or args.get("query") or "")
            row["path"] = path[:200]
            self.evidence.append(Evidence("file", path[:200], name, step, ok))
            if ok and self.engineering:
                self._keep(text)  # a number quoted from a file the turn read is not an unverified figure
        elif name in MEMORY_TOOLS:
            row["query"] = str(args.get("query") or "")[:200]
            self.evidence.append(Evidence("memory", row["query"], name, step, ok))
        if name.startswith("mcp__"):
            self.app_calls += 1
        if name in PROJECT_TOOLS:
            self.project_work = True
            if ok and name in {"terminal", "process_output"}:
                self._keep(text)  # test counts and timings from a command's own output are evidence too
        self.calls.append(row)

    def _keep(self, text: str) -> None:
        if sum(len(t) for t in self.corpus) < CORPUS_LIMIT:
            self.corpus.append(str(text or "")[:60000])

    # ── review of the finished answer (no regeneration) ─────────────────
    def review(self, text: str) -> tuple[list[str], str]:
        """Check a finished answer against this turn's evidence (LeanTurn.answer_review).

        Returns notes to show under the answer and, when links must go, the same answer with them
        de-linked (their words stay). It never asks the model to rewrite: the 11.11.2/11.11.3 check
        did, which erased a streaming answer, started a second thinking phase and, because the
        request arrived as a user message, made the model apologise for criticism nobody gave.
        """
        audit = self.cite_audit(text)
        notes: list[str] = []
        replacement = ""
        bad = (audit["unknown"] + audit["unsupported"]) if self.researched else []
        if bad:
            replacement = unlink(text, set(bad))
            hosts = ", ".join(dict.fromkeys(_host(u) for u in bad))
            notes.append(f"Unverified links removed ({hosts}): they pointed to pages that weren't retrieved "
                         "or couldn't support the answer.")
        figures = unsupported_figures(replacement or text, self.corpus, self.user_message) if self.researched and self.corpus else []
        if figures:
            notes.append("Not found in the sources read: " + ", ".join(figures[:6]) + ". Treat these figures as unverified.")
        self.reviewed = {"links_removed": len(bad), "figures_unverified": figures[:12]}
        return notes, replacement

    def _known(self) -> set[str]:
        """Every URL this answer may honestly cite: retrieved now, read earlier in this chat, or given by the user."""
        known = set(self.seen) | set(self.read)
        known.update(normalize_url(s.get("url", "")) for s in self.earlier_sources)
        known.update(normalize_url(u) for u in _URL.findall(self.user_message or ""))
        known.discard("")
        return known

    @property
    def researched(self) -> bool:
        return any(e.kind in {"search", "page"} for e in self.evidence)

    # ── output check (an output guardrail with one correction) ──────────
    def check_answer(self, text: str) -> str:
        """The correction to ask for before accepting this answer, or "" to accept it. At most once."""
        result = self.cite_audit(text)
        if self.nudges or not self.researched:
            return ""
        if result["unknown"]:
            links = ", ".join(result["unknown"][:4])
            self.nudges.append("unknown_links")
            return ("[EchoSpeak]: These links in your answer weren't in any search result or page you retrieved: "
                    f"{links}. Link only pages from your results (prefer the ones you read), or remove those links. "
                    "Then give the full answer again.")
        if result["unsupported"]:
            links = ", ".join(result["unsupported"][:4])
            self.nudges.append("unsupported_links")
            return ("[EchoSpeak]: These pages you cite couldn't support the answer (they failed to load, were blocked or "
                    f"don't discuss the question): {links}. Cite only pages that actually say what you claim, or say the "
                    "point is unconfirmed. Then give the full answer again.")
        if self.supported_pages() and not result["cited"] and len(text) > 400:
            pages = ", ".join(self.supported_pages()[:4])
            self.nudges.append("uncited")
            return ("[EchoSpeak]: You read these pages but your answer cites none of them: "
                    f"{pages}. Add inline links to the ones that support your key claims, and say what they didn't "
                    "confirm. Then give the full answer again.")
        return ""

    def supported_pages(self) -> list[str]:
        """Pages read this turn that loaded, have content and cover the question."""
        return sorted(u for u in self.read if self.pages.get(u, {}).get("relevance", 1.0) >= RELEVANT
                      and not self.pages.get(u, {}).get("listed_in"))

    def cite_audit(self, text: str) -> dict[str, Any]:
        """Each cited link: supported (read, usable, on topic), seen only, unsupported (opened but no use), or unknown."""
        cited = [normalize_url(u) for u in links_in(text)]
        cited = [u for u in dict.fromkeys(cited) if u]
        known = self._known()
        earlier = {normalize_url(s.get("url", "")) for s in self.earlier_sources}
        given = {normalize_url(u) for u in _URL.findall(self.user_message or "")}

        def supports(url: str) -> bool:
            if url in earlier:
                return True
            quality = self.pages.get(url)
            return url in self.read and (quality is None or quality.get("relevance", 1.0) >= RELEVANT)

        unsupported = [u for u in cited if u in self.pages and not supports(u)]
        stale = [u for u in cited if self.pages.get(u, {}).get("age_days", 0) > 540]
        result = {
            "cited": cited,
            "supported": [u for u in cited if supports(u)],
            "read": [u for u in cited if u in self.read or u in earlier],
            "seen_only": [u for u in cited if u in self.seen and u not in self.read and u not in self.pages],
            "unsupported": unsupported,
            "stale": stale,
            "unknown": [u for u in cited if u not in known and u not in self.pages],
            "given": [u for u in cited if u in given],
            "research": self.researched,
        }
        self.audit = result
        return result

    # ── trace ────────────────────────────────────────────────────────────
    def trace(self, *, steps: int = 0, stop_reason: str = "", usage: Optional[dict[str, Any]] = None,
              answer: str = "") -> dict[str, Any]:
        """One run record for diagnostics. Refs (queries, URLs, paths) only; no prompts, replies or reasoning."""
        if answer:
            self.cite_audit(answer)
        kinds = [e.kind for e in self.evidence if e.ok]
        path = ("research" if kinds.count("search") + kinds.count("page") >= 3 else
                "search" if "search" in kinds or "page" in kinds else
                "files" if "file" in kinds else "memory" if "memory" in kinds else "direct")
        return {
            "version": 1,
            "path": path,
            "profile": self.profile,
            "model": self.model,
            "provider": self.provider,
            "budget": self.budget,
            "steps": steps,
            "stop_reason": stop_reason or "answered",
            "context": self.context,
            "calls": self.calls[:40],
            "evidence": {
                "searches": [e.ref for e in self.evidence if e.kind == "search"][:12],
                "pages_read": sorted(u for u in self.read if not self.pages.get(u, {}).get("listed_in"))[:20],
                "pages_rejected": {u: q.get("error") or q.get("status") if q.get("status", "ok") != "ok" else f"relevance {q.get('relevance')}"
                                   for u, q in list(self.pages.items())[:20]
                                   if q.get("status", "ok") != "ok" or q.get("relevance", 1.0) < RELEVANT},
                "results_seen": len(self.seen),
                "files": [e.ref for e in self.evidence if e.kind == "file"][:12],
                "memory_lookups": sum(1 for e in self.evidence if e.kind == "memory"),
                "earlier_sources": len(self.earlier_sources),
            },
            "citations": {key: (value[:20] if isinstance(value, list) else value) for key, value in self.audit.items()},
            "corrections": list(self.nudges),
            "advice": list(self.advice)[:8],
            "engineering": {"offered": self.engineering, "used": self.project_work},
            "review": dict(self.reviewed),
            "usage": {k: int(v) for k, v in dict(usage or {}).items() if isinstance(v, (int, float))},
            "seconds": round(time.time() - self.started, 2),
        }


def stale_years(query: str, user_message: str, *, this_year: Optional[int] = None) -> list[str]:
    """Past years in a search query that the user never asked about.

    A year the user wrote is theirs ("who won in 2019"). A past year the model added on its own is a
    stale assumption about what "now" is.
    """
    if this_year is None:
        from datetime import datetime
        this_year = datetime.now().year
    asked = set(_YEAR.findall(user_message or ""))
    years = [y for y in dict.fromkeys(_YEAR.findall(query or "")) if y not in asked]
    reached = [int(y) for y in _YEAR.findall(query or "")]
    # A season written "2025-26" ends in 2026.
    reached += [int(start[:2] + end) for start, end in re.findall(r"(?<!\d)(20\d\d)\s?[-–/]\s?(\d\d)(?!\d)", query or "")]
    if any(year >= this_year for year in reached):
        return []  # "2025-26 season", "2024 vs 2026": the query already reaches the present
    return [y for y in years if this_year - 6 <= int(y) < this_year]


def earlier_sources(session_id: str, limit: int = 8) -> list[dict[str, str]]:
    """Pages read earlier in this chat (the research notebook), for follow-ups that point back at them."""
    try:
        from agent.research_notebook import ResearchNotebook
        rows = ResearchNotebook().sources(session_id, limit=40)
    except Exception:
        return []
    out = []
    for row in rows:
        if not row.get("inspected"):
            continue
        out.append({"id": str(row.get("id") or ""), "url": str(row.get("url") or ""), "title": str(row.get("title") or "")[:140]})
        if len(out) >= limit:
            break
    return out


def earlier_sources_section(sources: list[dict[str, str]]) -> str:
    if not sources:
        return ""
    lines = ["## Pages read earlier in this chat",
             "You can cite these again, or reopen one with research_notebook (its id) instead of searching again."]
    lines += [f"- [{s['title'] or s['url']}]({s['url']}) ({s['id']})" for s in sources]
    return "\n".join(lines)
