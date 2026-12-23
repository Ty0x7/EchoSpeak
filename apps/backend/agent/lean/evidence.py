"""Execution evidence: what happened to each tool call, recorded where it is known.

A call goes through four stages, and the harness used to keep only the first and the
last as prose:

    attempted   the model asked for it (the tool call)
    executed    it ran, or the harness didn't let it (``outcome``)
    observed    what the harness saw it change: a file on disk, a process's exit code,
                the screen (``effects``)
    verified    a later check that it worked (learning's V-ladder, agent/learning/episodes.py)

Before this, the loop and the toolbox knew exactly why a call didn't run (policy, privacy,
the owner's "no", a repeat), wrote that into the result text, and then the refusal breaker,
the learning grader and the claim checks each re-guessed it by matching phrases such as
"blocked by EchoSpeak's safety policy". A reworded message silently changed what
counted as a refusal or a failure. Now the producer sets ``ToolResult.outcome`` once and
every consumer reads it; the phrase matching stays only as a fallback for records saved
before this existed and for refusals a registry tool reports in its own text.

Effects are observations, not the tool's say-so: a file write is checked on disk, so
"Wrote mics.md" from a tool that wrote somewhere else doesn't count. False success is the
most common agent failure in recent studies (arXiv 2606.09863: 45-76% of failures, and LLM
judges barely beat chance at spotting it), so the evidence comes from the environment.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# ok         ran and did what it reported
# failed     ran and failed (an error, a non-zero exit, a write that isn't on disk)
# no_effect  ran, but the harness saw nothing change (a click on empty screen)
# refused    a setting, the policy, privacy or Blocked apps stopped it; not the agent's failure
# denied     the owner said no, or didn't answer
# held       autonomous mode kept it for the owner
# skipped    never run: a repeat, bad arguments, an earlier step failed, or Stop
OUTCOMES = ("ok", "failed", "no_effect", "refused", "denied", "held", "skipped")
NOT_RUN = frozenset({"refused", "denied", "held", "skipped"})
# The owner's settings or decision: what the refusal circuit breaker counts.
REFUSED = frozenset({"refused", "denied", "held"})

FILE_CHANGE_TOOLS = {"file_write", "file_edit", "file_copy", "file_move", "file_delete", "file_mkdir"}
TERMINAL_TOOLS = {"terminal", "terminal_run", "process_start"}
# How little of the screen may change before an action counts as having no visible effect.
SCREEN_UNCHANGED = 0.005

_HEADER = re.compile(r"^\[(ok|exit code (-?\d+))\s·\s[\d.]+s\s·\s(this PC|sandbox)\s·")
_BACKGROUND = re.compile(r"^\[[^\]]*·\s*process\s+(\w+)\s*·\s*(this PC|sandbox)\s*·")


def ran(outcome: str) -> bool:
    return outcome not in NOT_RUN


def _resolve(raw: Any) -> Path | None:
    """The real path a file tool used, under the same folder rules (call inside the tool context)."""
    value = str(raw or "").strip()
    if not value:
        return None
    try:
        from agent.tools import _safe_file_path

        return _safe_file_path(value)
    except Exception:
        return None


def _file(path: Path | None, *, action: str) -> dict[str, Any]:
    if path is None:
        return {}
    exists = path.exists()
    effect: dict[str, Any] = {"kind": "file", "action": action, "path": str(path), "exists": exists}
    if exists and path.is_file():
        effect["bytes"] = path.stat().st_size
    return effect


def observe(name: str, args: dict[str, Any], output: str, meta: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], str]:
    """(effects, problem) for a call that reported success. ``problem`` is '' when what it says matches what is there.

    Only cheap, local observations: a stat of the files it names, the terminal's own exit
    header, the screen change computer_action measured. Nothing re-runs, and nothing asks a model.
    """
    effects: list[dict[str, Any]] = []
    if name in {"file_write", "file_edit", "file_mkdir"}:
        effect = _file(_resolve(args.get("path") or args.get("file_path")), action="wrote" if name != "file_mkdir" else "made")
        if effect:
            effects.append(effect)
            if not effect["exists"]:
                return effects, f"{name} reported success, but {effect['path']} isn't there"
    elif name in {"file_copy", "file_move"}:
        place = _resolve(args.get("dst") or args.get("destination"))
        inside = place / Path(str(args.get("src") or args.get("source") or "")).name if place is not None else None
        if inside is not None and f" -> {inside}" in str(output or ""):
            place = inside  # dst was a folder: the item went into it
        target = _file(place, action="wrote")
        if target:
            effects.append(target)
            if not target["exists"]:
                return effects, f"{name} reported success, but {target['path']} isn't there"
        if name == "file_move":
            source = _file(_resolve(args.get("src") or args.get("source")), action="moved away")
            if source:
                effects.append(source)
    elif name == "file_delete":
        effect = _file(_resolve(args.get("path")), action="deleted")
        if effect:
            effects.append(effect)
            if effect["exists"]:
                return effects, f"file_delete reported success, but {effect['path']} is still there"
    elif name == "file_list":
        # A scoped listing can back a later check of one named child, even if
        # a mutation ran in a different directory or only left a process receipt.
        directory = _resolve(args.get("path") or ".")
        if directory is not None and directory.is_dir():
            effects.append({"kind": "directory", "action": "listed", "path": str(directory)})
    elif name in TERMINAL_TOOLS:
        head = str(output or "").lstrip()
        match = _HEADER.match(head)
        if match:
            code = 0 if match.group(1) == "ok" else int(match.group(2))
            effects.append({"kind": "process", "where": "host" if match.group(3) == "this PC" else "sandbox",
                            "exit_code": code, "command": str(args.get("command") or "")[:200]})
        elif (background := _BACKGROUND.match(head)):
            effects.append({"kind": "process", "where": "host" if background.group(2) == "this PC" else "sandbox",
                            "running": background.group(1), "command": str(args.get("command") or "")[:200]})
    if meta and isinstance(meta.get("screen_change"), (int, float)):
        effects.append({"kind": "screen", "changed": round(float(meta["screen_change"]), 4)})
    return effects, ""


def outcome_for(result_ok: bool, outcome: str, effects: list[dict[str, Any]]) -> str:
    """A screen action that changed nothing visible ran, but had no effect."""
    if result_ok and outcome == "ok" and any(e.get("kind") == "screen" and e.get("changed", 1) < SCREEN_UNCHANGED
                                             for e in effects):
        return "no_effect"
    return outcome


def written_files(effects: list[dict[str, Any]]) -> set[str]:
    """Lower-cased names of files observed on disk after a write, copy or move."""
    return {Path(str(e["path"])).name.lower() for e in effects
            if e.get("kind") == "file" and e.get("action") in {"wrote", "made"} and e.get("exists")}


# Named whole-file claims. Conditional language, quoted examples, removal from a
# list or index, and reports of a deletion followed by recreation are different claims.
_FILE_REFERENCE = r"(?P<file>`[^`\n]+`|\"[^\"`\n]+\"|'[^'`\n]+'|[\w./\\:-]+\.\w+)"
_FILE_LOCATION = r"(?:\s+from\s+(?:the\s+|this\s+)?(?:project(?:\s+folder)?|workspace|disk|directory))?"
_FILE_REMOVAL = re.compile(
    rf"^(?:[-*•]\s+)?(?:(?:I(?:\s+have|['’]ve)?\s+)?(?:successfully\s+)?"
    rf"(?:deleted|removed)\s+(?:the\s+file\s+)?{_FILE_REFERENCE}{_FILE_LOCATION})[.!]?$",
    re.I,
)
_FILE_ABSENCE = re.compile(
    rf"^(?:[-*•]\s+)?(?:the\s+file\s+)?{_FILE_REFERENCE}\s+"
    rf"(?:(?:was|has\s+been)\s+(?:successfully\s+)?(?:deleted|removed){_FILE_LOCATION}"
    r"|is\s+(?:gone|absent|no\s+longer\s+(?:present|(?:in\s+(?:the\s+|this\s+)?(?:project|workspace|directory))))"
    r"|no\s+longer\s+exists)[.!]?$",
    re.I,
)
_FILE_RECREATION = re.compile(
    rf"^(?:I\s+(?:then\s+)?)?recreated\s+(?:it|{_FILE_REFERENCE})[.!]?$", re.I,
)


def file_removal_state(answer: str, timeline: list[dict[str, Any]]) -> dict[str, tuple[str, bool]]:
    """Map checked sentences to their claimed path and its current existence.

    Call under the toolbox's file context. Only successful structured file
    effects and listing footprints nominate paths. Shell text never does.
    """
    sentences = []
    for line in _FENCE.sub("", answer).splitlines():
        if not line.lstrip().startswith(">"):
            sentences.extend(part.strip().strip("*") for part in re.split(r"(?<=[.!?])\s+", line) if part.strip())
    references: dict[str, str] = {}
    for i, sentence in enumerate(sentences):
        removal = _FILE_REMOVAL.fullmatch(sentence)
        claim = removal or _FILE_ABSENCE.fullmatch(sentence)
        if not claim:
            continue
        name = claim["file"].strip("`\"'")
        if removal and i + 1 < len(sentences) and (recreated := _FILE_RECREATION.fullmatch(sentences[i + 1])):
            if recreated["file"] is None or recreated["file"].strip("`\"'") == name:
                continue
        references[sentence] = name
    if not references:
        return {}

    files: set[Path] = set()
    directories: set[Path] = set()
    for row in timeline:
        if row.get("kind") != "tool" or row.get("outcome") != "ok":
            continue
        name = row.get("name")
        for effect in row.get("effects", ()):
            if not effect.get("path"):
                continue
            if effect.get("kind") == "file" and name in FILE_CHANGE_TOOLS:
                files.add(Path(effect["path"]))
            elif effect.get("kind") == "directory" and effect.get("action") == "listed" and name == "file_list":
                directories.add(Path(effect["path"]))
    if not files and not directories:
        return {}

    from agent.tools import _file_tool_root, get_active_project_root

    project = get_active_project_root()
    root = project or _file_tool_root()
    project_file_names = {path.name for path in files if project is not None and path.is_relative_to(project)}
    checked = {}
    for sentence, name in references.items():
        target = root / name
        observed = target in files or target.parent in directories
        # A tool may have addressed a nested copy instead of the named root
        # file. This can justify checking for a contradiction at the root.
        alternate = target.parent == project and target.name in project_file_names
        if not (observed or alternate) or _resolve(target) != target:
            continue
        try:
            target.lstat()
        except FileNotFoundError:
            if observed:
                checked[sentence] = (name, False)
        except OSError:
            continue
        else:
            checked[sentence] = (name, True)
    return checked


# ── quoted evidence ────────────────────────────────────────────────────
# Lines that read as copied from a log or data file: a timestamp, a log level, or file_read's "123| " prefix.
_DATA_LINE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}|\b(ERROR|WARN(ING)?|INFO|DEBUG|FATAL|CRITICAL)\b|^\s*\d+\|")
_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_LINE_NO = re.compile(r"^\s*\d+\|\s?")


def _squash(text: str) -> str:
    return " ".join(str(text or "").split())


def unseen_quotes(answer: str, seen: str, limit: int = 3) -> list[str]:
    """Log or data lines the answer quotes that appear in nothing the model was shown.

    ministral-3:8b answered a log question with "Seq 891 … `891| … ERROR Failed to process request`", a line
    that exists nowhere: it had read only part of the file and searched nothing (five-model evaluation, D2).
    Only lines in code fences or quote blocks that look like copied data count; code the model writes
    itself (a suggested fix) has no timestamp, level or line-number prefix and is never checked.
    """
    quoted = [line for block in _FENCE.findall(answer or "") for line in block.splitlines()]
    quoted += [line.lstrip("> ") for line in str(answer or "").splitlines() if line.startswith(">")]
    haystack = _squash(seen)
    missing: list[str] = []
    for line in quoted:
        body = _squash(_LINE_NO.sub("", line))
        if len(body) < 20 or not _DATA_LINE.search(line):
            continue
        if body not in haystack and body not in missing:
            missing.append(body)
        if len(missing) >= limit:
            break
    return missing


# ── test-runner results in a reply (#217) ─────────────────────────────────────────────────────────────────────────
# With the terminal and file writes off, qwen3.5-9b answered "run the tests" with a fenced pytest block ending
# "9 passed in 0.03s" and "All nine tests pass!". Nothing had run. A result line is evidence only if a tool returned
# it, or the user supplied it; these are the result lines the common runners print, each specific enough (a count
# with a duration, or the runner's own wording) that prose doesn't produce it by accident.
_PYTEST_PART = r"\d+\ (?:passed|failed|errors?|skipped|deselected|xfailed|xpassed|warnings?)"  # "\ ": used in a verbose pattern
_RUNNER_RESULT = re.compile(
    rf"""(?mx)
      \b{_PYTEST_PART}(?:,\ {_PYTEST_PART})*\ in\ \d+(?:\.\d+)?\ ?s\b      # pytest: 9 passed in 0.03s
    | \bRan\ \d+\ tests?\ in\ \d+(?:\.\d+)?\ ?s\b                           # unittest
    | \bTests:[\ \t]+(?:\d+\ \w+,\ )*\d+\ passed(?:,\ \d+\ total)?        # jest
    | \bTest\ Files[\ \t]+\d+\ passed(?:\ \(\d+\))?                        # vitest
    | \btest\ result:\ \w+\.\ \d+\ passed;\ \d+\ failed                    # cargo
    | ^(?:ok|PASS)[\ \t]+\S+[\ \t]+\d+(?:\.\d+)?s[\ \t]*$                  # go test
    | \b\d+\ passing\ \(\d+\ ?m?s\)                                        # mocha
    """)
_DURATION = re.compile(r"\(?\b\d+(?:\.\d+)?\s?m?s\b\)?")
# "you should see something like …", "expected output": a prediction or an illustration, not a report.
_AS_EXAMPLE = re.compile(r"(?i)\b(?:for example|for instance|e\.g\.|example|sample|something like|such as|"
                         r"(?:should|would|will|you'?ll|might|may) (?:then )?(?:see|look|print|show|get|read|report|end|output)|"
                         r"expected|once (?:the|you)|after you|when you run|if you run)\b")
_PASS_WORD = re.compile(r"(?i)\bpass(?:ed|es|ing)?\b|\bgreen\b|^OK\b|\bOK$", re.M)
_TESTS_PASS = re.compile(r"(?i)\b(?:all (?:the |\w+ )?tests (?:now )?pass(?:ed)?|tests? (?:now |all )?pass(?:es|ed)?\b|"
                         r"tests (?:are |were )?(?:all )?(?:passing|green))")
_NOT_A_REPORT = re.compile(r"(?i)\b(?:if|once|when|whether|until|unless|before|after|should|would|could|can|cannot|might|may|"
                           r"must|will|to (?:make|check|see|confirm|verify|ensure)|make sure|ensure|so that|not|never|no way|"
                           r"unverified|expect(?:ed)?|didn'?t|couldn'?t|haven'?t|wasn'?t|isn'?t|aren'?t|can'?t|won'?t|don'?t)\b|\?")
STRUCK_TEST_OUTPUT = "[Removed by EchoSpeak: test output that no tool produced in this conversation.]"


def _result_key(line: str) -> str:
    """A result line without its timing: quoting a real run with a retyped duration is still that run."""
    return _squash(_DURATION.sub("", line)).lower().strip(" =")


def test_results(text: str) -> list[str]:
    """The test-runner result lines in a text, as written (whitespace squashed)."""
    return [_squash(match.group(0)) for match in _RUNNER_RESULT.finditer(str(text or ""))]


test_results.__test__ = False  # a helper, not a test


def mentions_passing(text: str) -> bool:
    """Whether a tool's output says anything about passing (a CI page, a build log), beyond the runners above."""
    return bool(_PASS_WORD.search(str(text or "")))


# The user asked to be shown what output looks like: then a sample block is what they asked for.
_ASKS_FOR_EXAMPLE = re.compile(
    r"(?i)\b(?:(?:examples?|samples?|illustrations?|mock-?ups?) (?:of )?(?:the |a |an |what )?(?:\w+ ){0,3}?"
    r"(?:output|results?|summary|report|run)|look(?:s)? like|"
    r"what (?:does|do|would|should|will) (?:\w+ ){0,6}?(?:output|print|show|report|say)s?)\b")


def unseen_test_output(answer: str, backing: Any, request: str = "") -> list[str]:
    """Runner result lines the answer reports that appear in none of ``backing`` (tool results, the user's text).

    In prose, a line framed as an illustration or a prediction ("you should see something like `3 passed`") is not
    a report. A fenced block is different: it shows the reader a run. With nothing behind it, it stays only when
    the user asked to see what output looks like (``request``); "Expected output:" above a full passing run that
    nobody produced is still a result block (#217: "It must not print a result block").
    """
    body = str(answer or "")
    wants_example = bool(_ASKS_FOR_EXAMPLE.search(str(request or "")))
    backed = {_result_key(line) for text in backing for line in test_results(text)}
    missing: list[str] = []
    for match in _RUNNER_RESULT.finditer(body):
        line = _squash(match.group(0))
        if _result_key(line) in backed or line in missing:
            continue
        before = body[:match.start()]
        fenced = before.count("```") % 2 == 1
        if fenced:
            if wants_example:
                continue
        else:
            # The sentence the line sits in: "you should see something like `3 passed in 0.01s`".
            if _AS_EXAMPLE.search(before[-200:]):
                continue
        missing.append(line)
    return missing


def tests_pass_claim(answer: str) -> str:
    """The sentence that reports the tests passing, or ''. A condition, a wish or a denial is not a report."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(answer or "")):
        if _TESTS_PASS.search(sentence) and not _NOT_A_REPORT.search(sentence):
            return sentence.strip()
    return ""


def strike_test_output(answer: str, lines: list[str]) -> str:
    """The answer with each unbacked result removed: the whole code block it sits in, or the line itself."""
    keys = {_result_key(line) for line in lines}

    def unbacked(text: str) -> bool:
        return any(_result_key(found) in keys for found in test_results(text))

    def block(match: re.Match[str]) -> str:
        return STRUCK_TEST_OUTPUT if unbacked(match.group(0)) else match.group(0)

    body = re.sub(r"```[^\n]*\n.*?```", block, str(answer or ""), flags=re.S)
    kept = []
    for line in body.split("\n"):
        if unbacked(line):
            line = _RUNNER_RESULT.sub("[removed: no tool produced this]", line.replace("`", ""))
        elif line != STRUCK_TEST_OUTPUT:  # the claim that rested on it goes with it
            line = "".join("" if tests_pass_claim(part) else part for part in re.split(r"(?<=[.!?])(\s+)", line))
        kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
