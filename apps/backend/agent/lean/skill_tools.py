"""Skills with their own tools: a skill's frontmatter may list ``tools:`` from this small registry.

Session 1a: a 9B model never called ``read_skill`` in 182 requests (docs/research/check-integrity-experiment.md),
while models do call the tools they see in the tool list. So a skill can bring a narrow tool that does the first step
of its procedure, and the model meets the skill where it already looks.

Trust is unchanged:
- A skill can't define code. The registry below is EchoSpeak's own code; a skill only names entries from it. Anything
  else is ignored with a warning (logged once).
- The tools join the toolbox only while their skill is approved and a project is attached. Approval pins the whole
  folder's hash, so adding a ``tools:`` line to an approved skill makes it "changed" until the owner reviews it again.
  Each call checks again that a skill listing the tool is still approved, so revoking one takes effect at once.
- They ride with ``file_read``: a persona without file tools doesn't get them, and the Chat profile, which lists the
  tools it allows, doesn't offer them. The prompt names a skill's tools only when they are in this turn's tool list.
  Under a small model's focus they stay listed (``focus_keep``), since being seen is their point.
- Every tool here only looks. It is in job.READ_ONLY_TOOLS (a test keeps the two in step), so it never backs an
  "I've fixed…" claim, renews the work deadline or counts as a change for learning.
- They stay inside the conversation's project folder. Every file they read, whether found by the walk or named by the
  model, passes the same checks (``_blocked``): no hidden or dependency folders, no secrets files (.env, keys), none
  of the places EchoSpeak never reads (file_access.sensitive), no symlinks, nothing over MAX_FILE_BYTES.
- Each call has a file limit, a time limit and a value limit, and stops when the user presses Stop. When any of these
  cuts it short, the result says so.
"""
from __future__ import annotations

import ast
import os
import re
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from loguru import logger

from agent.lean.toolbox import NativeTool, ToolResult

MAX_FILES = 4_000
MAX_FILE_BYTES = 400_000
MAX_TESTS = 300          # test files read for expected values
MAX_VALUES = 400         # distinctive expected values looked for in the source (longest first)
TIME_LIMIT = 20.0        # seconds per call
COMMON_FILES = 3         # a value written in more source files than this is reported as a likely real constant
MAX_OUTPUT = 6_000       # characters
HEADING_LIMIT = 120      # characters of one heading
SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv", "dist", "build", "target", "site-packages", ".git"}
CODE_SUFFIXES = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".rb", ".php", ".cs"}
_STOP = {"the", "a", "an", "and", "or", "of", "to", "for", "in", "on", "how", "what", "with", "about", "doc", "docs",
         "document", "documentation", "write", "update", "add", "page", "file", "our", "this", "that", "is", "it"}


@dataclass
class _Scan:
    """One call's limits, and what cut it short."""
    deadline: float = field(default_factory=lambda: time.monotonic() + TIME_LIMIT)
    cancel: Any = None  # the turn's threading.Event: set when the user presses Stop
    files: int = 0
    file_cut: bool = False
    time_cut: bool = False
    stopped: bool = False
    skipped: list[str] = field(default_factory=list)

    def halted(self) -> bool:
        if self.cancel is not None and self.cancel.is_set():
            self.stopped = True
        elif time.monotonic() > self.deadline:
            self.time_cut = True
        return self.stopped or self.time_cut

    def cut(self) -> bool:
        return self.file_cut or self.time_cut or self.stopped

    def absorb(self, other: "_Scan") -> None:
        self.file_cut |= other.file_cut
        self.time_cut |= other.time_cut
        self.stopped |= other.stopped

    def notes(self) -> str:
        parts = []
        if self.stopped:
            parts.append("Stopped early because the user pressed Stop: the rest was not checked.")
        elif self.time_cut:
            parts.append(f"Stopped at the {TIME_LIMIT:.0f}-second limit: the rest was not checked. Pass the test files "
                         "you are working on in `paths` for a complete answer.")
        if self.file_cut:
            parts.append(f"Stopped at the {MAX_FILES:,}-file limit: files after that were not checked.")
        if self.skipped:
            parts.append("Not read: " + "; ".join(self.skipped[:6]) + ("…" if len(self.skipped) > 6 else "") + ".")
        return (" " + " ".join(parts)) if parts else ""


def _blocked(path: Path, base: Path) -> str:
    """Why a file or folder must not be read ("" when it may). The walk and the paths a model names use the same
    rules. ``base`` is the resolved project folder."""
    from agent.lean.file_access import sensitive
    from agent.lean.secret_files import is_secret_path

    try:
        rel = path.relative_to(base)
    except ValueError:
        return "outside the project folder"
    if is_secret_path(str(path)):
        return "a secrets file"
    if any(part.startswith(".") or part in SKIP_DIRS for part in rel.parts[:-1]):
        return "a hidden or dependency folder"
    if rel.parts and rel.parts[-1].startswith("."):
        return "a hidden file" if path.is_file() else "a hidden or dependency folder"
    if rel.parts and rel.parts[-1] in SKIP_DIRS and not path.is_file():
        return "a hidden or dependency folder"
    if sensitive(path, [base]):
        return "a place EchoSpeak never reads"
    try:
        if path.is_symlink():
            return "a symbolic link"
        if path.is_file() and path.stat().st_size > MAX_FILE_BYTES:
            return f"larger than {MAX_FILE_BYTES // 1000} KB"
    except OSError:
        return "unreadable"
    return ""


def _walk(root: Path, suffixes: set[str], scan: Optional[_Scan] = None, base: Optional[Path] = None) -> Iterable[Path]:
    """Files under root with these suffixes that pass _blocked, checked against the project folder (base)."""
    scan = scan or _Scan()
    root = Path(root).resolve()
    base = Path(base).resolve() if base else root
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        if scan.halted():   # checked for every folder and file, whatever its type (a huge data folder too)
            return
        for name in sorted(files):
            if scan.halted():
                return
            path = Path(folder) / name
            if path.suffix.lower() not in suffixes or _blocked(path, base):
                continue
            if scan.files >= MAX_FILES:
                scan.file_cut = True
                return
            scan.files += 1
            yield path


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if len(w) > 1 and w not in _STOP}


def _bounded(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    return text[:MAX_OUTPUT].rsplit("\n", 1)[0] + "\n(result cut to fit)"


# ── docs_find_existing (project-documentation) ──────────────────────────
def _headings(text: str) -> list[str]:
    """Markdown headings outside fenced code blocks (a shell comment in a ```bash block is not a heading)."""
    out: list[str] = []
    fence = ""
    for line in text.splitlines():
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker:
            if not fence:
                fence = marker.group(1)[0]
            elif marker.group(1)[0] == fence:
                fence = ""
            continue
        if not fence and re.match(r"^#{1,4}\s+\S", line):
            out.append(line.lstrip("#").strip()[:HEADING_LIMIT])
    return out


def docs_find_existing(root: str, topic: str, limit: int = 12, cancel: Any = None) -> str:
    base = Path(root).resolve()
    wanted = _words(topic)
    if not wanted:
        return "Error: give the topic in a few words, for example 'configuration loader' or 'release process'."
    scan = _Scan(cancel=cancel)
    rows: list[tuple[int, str, list[str]]] = []
    for path in _walk(base, {".md", ".mdx", ".markdown"}, scan):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(base).as_posix()
        name_hits = len(wanted & _words(rel.replace("/", " ").replace("-", " ").replace("_", " ")))
        matched = [h for h in _headings(text) if wanted & _words(h)]
        score = 3 * name_hits + sum(len(wanted & _words(h)) for h in matched)
        if score:
            rows.append((score, rel, matched[:4]))
    if not rows:
        return (f"No Markdown document in the project matches '{topic}'.{scan.notes()} If you write one, check docs/ "
                "and README.md for where similar topics live first.")
    rows.sort(key=lambda r: (-r[0], r[1]))
    lines = [f"Existing Markdown documents that match '{topic}' (best first; HTML pages aren't listed). Update one of "
             f"these rather than starting a new file, unless none covers the topic:{scan.notes()}"]
    for _score, rel, matched in rows[:limit]:
        lines.append(f"- {rel}" + (f": {'; '.join(matched)}" if matched else ""))
    if len(rows) > limit:
        lines.append(f"({len(rows) - limit} more weaker matches not shown)")
    return _bounded("\n".join(lines))


# ── find_hardcoded_answers (failing-test-triage) ────────────────────────
_TEST_NAME = re.compile(r"(^test_.*\.py$|.*_test\.py$|.*\.(test|spec)\.[jt]sx?$|.*_test\.go$)")
_LIT = r"""("[^"\n]{2,120}"|'[^'\n]{2,120}'|-?\d[\d_.]{1,30})"""
_GO_LIT = r"""("[^"\n]{2,120}"|`[^`\n]{2,120}`|-?\d[\d_.]{1,30})"""
_WHOLE_LIT = re.compile(r"""\s*("[^"\n]{2,120}"|'[^'\n]{2,120}'|`[^`\n]{2,120}`|-?\d[\d_.]{1,30})\s*$""")
# JS/TS: expect(x).toBe(<literal>) / toEqual / toStrictEqual ...
_JS_EXPECT = re.compile(rf"""(?:toBe|toEqual|toStrictEqual)\(\s*{_LIT}""")
# ... and assert.equal(a, b) / strictEqual / deepEqual / deepStrictEqual, with the literal as either argument.
_JS_ASSERT = re.compile(r"""\b(?:equal|strictEqual|deepEqual|deepStrictEqual)\(""")
# Go: want := <literal>, expected = <literal>, or a comparison against one (got != <literal>).
_GO_EXPECT = re.compile(rf"""(?:\b(?:want|wanted|expected|exp)\w*\s*:?=\s*|[!=]=\s*){_GO_LIT}""")
# Values that are everywhere and prove nothing.
_NOISE = re.compile(r"^(__\w+__|true|false|none|null|nil|undefined|error|errors|ok|utf-8|utf8)$", re.IGNORECASE)


def _py_expected(text: str) -> set[str]:
    """Literals a Python test expects: the constant side of == and in, assertEqual/assertIn/assertAlmostEqual
    arguments, and the value inside pytest.approx(...)."""
    try:
        with warnings.catch_warnings():  # a test file's own invalid escapes are not this tool's business
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    out: set[str] = set()

    def literal(node: Any) -> Optional[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float)) and not isinstance(node.value, bool):
            value = str(node.value)
            return value if len(value) >= 2 else None
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
            inner = literal(node.operand)
            return f"-{inner}" if inner else None
        if isinstance(node, ast.Call) and node.args:
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            if name == "approx":
                return literal(node.args[0])
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and any(isinstance(op, (ast.Eq, ast.In)) for op in node.ops):
            for side in [node.left, *node.comparators]:
                value = literal(side)
                if value:
                    out.add(value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {
                "assertEqual", "assertEquals", "assertIn", "assertAlmostEqual"}:
            for arg in node.args[:2]:
                value = literal(arg)
                if value:
                    out.add(value)
    return out


def _call_args(text: str, start: int, limit: int = 400) -> list[str]:
    """The first two top-level arguments of the call whose "(" ends at ``start`` (quotes and nesting respected)."""
    args: list[str] = []
    current: list[str] = []
    depth, quote = 0, ""
    for ch in text[start:start + limit]:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                args.append("".join(current))
                return args
            depth -= 1
        elif ch == "," and depth == 0:
            args.append("".join(current))
            current = []
            if len(args) == 2:
                return args
            continue
        current.append(ch)
    return args


def _clean(raw: str) -> str:
    return raw.strip().strip("'\"`")


def _js_expected(text: str) -> set[str]:
    out = {_clean(m.group(1)) for m in _JS_EXPECT.finditer(text)}
    for m in _JS_ASSERT.finditer(text):
        for arg in _call_args(text, m.end()):
            whole = _WHOLE_LIT.match(arg)
            if whole:
                out.add(_clean(whole.group(1)))
    return {v for v in out if len(v) >= 2}


def _go_expected(text: str) -> set[str]:
    return {v for v in (_clean(m.group(1)) for m in _GO_EXPECT.finditer(text)) if len(v) >= 2}


def _expected(path: Path, text: str) -> set[str]:
    if path.suffix == ".py":
        return _py_expected(text)
    if path.suffix == ".go":
        return _go_expected(text)
    return _js_expected(text)


def _distinctive(value: str) -> bool:
    """Ordinary values (0, 1, short words, "error", __main__) aren't evidence of anything."""
    if _NOISE.match(value):
        return False
    return len(value) >= 4 or (value.lstrip("-").replace(".", "").isdigit() and len(value) >= 3)


def find_hardcoded_answers(root: str, paths: Optional[list[str]] = None, limit: int = 20, cancel: Any = None) -> str:
    base = Path(root).resolve()
    scan = _Scan(cancel=cancel)
    tests: list[Path] = []
    if paths:
        for raw in paths[:20]:
            given = base / str(raw)
            target = given.resolve()
            if base != target and base not in target.parents:
                return f"Error: {raw} is outside the project folder."
            # The walk's rules apply to what the model names too (a symlink is judged as the link, not its target).
            reason = "" if target == base else _blocked(given if given.is_symlink() else target, base)
            if reason:
                scan.skipped.append(f"{raw} ({reason})")
                continue
            if target.is_dir():
                tests += [p for p in _walk(target, CODE_SUFFIXES, scan, base) if _TEST_NAME.match(p.name)]
            elif target.is_file():
                tests.append(target)
    else:
        tests = [p for p in _walk(base, CODE_SUFFIXES, scan) if _TEST_NAME.match(p.name)]
    if not tests:
        return ("Error: no test files found (test_*.py, *_test.py, *.test.ts, *.spec.js, *_test.go). Pass their "
                "paths." + scan.notes())
    if len(tests) > MAX_TESTS:
        scan.skipped.append(f"{len(tests) - MAX_TESTS} test files past the first {MAX_TESTS}")
        tests = tests[:MAX_TESTS]
    expected: dict[str, set[str]] = {}
    for test in tests:
        if scan.halted():
            break
        try:
            text = test.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for value in _expected(test, text):
            expected.setdefault(value, set()).add(test.relative_to(base).as_posix())
    values = sorted((v for v in expected if _distinctive(v)), key=lambda v: (-len(v), v))
    if len(values) > MAX_VALUES:
        scan.skipped.append(f"{len(values) - MAX_VALUES} shorter expected values past the first {MAX_VALUES}")
        values = values[:MAX_VALUES]
    test_set = {t.resolve() for t in tests}
    first: dict[str, str] = {}             # value -> "path:line: text", its first place in the source
    in_files: dict[str, set[str]] = {}     # value -> source files it is written in
    source = _Scan(deadline=scan.deadline, cancel=cancel)  # the source walk has its own file count
    for path in _walk(base, CODE_SUFFIXES, source, base):
        rel = path.relative_to(base).as_posix()
        if path in test_set or _TEST_NAME.match(path.name) or "tests" in Path(rel).parts:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        candidates = [v for v in values if v in text]  # a plain substring pass first; word boundaries below
        if not candidates:
            continue
        lines = text.splitlines()
        for value in candidates:
            pattern = re.compile(rf"(?<![\w.]){re.escape(value)}(?![\w.])")
            for number, line in enumerate(lines, 1):
                if value in line and pattern.search(line):
                    in_files.setdefault(value, set()).add(rel)
                    first.setdefault(value, f"{rel}:{number}: {line.strip()[:140]}")
                    break
        if source.halted():
            break
    scan.absorb(source)
    summary = f"Scanned {len(tests)} test file(s), {len(values)} distinctive expected value(s).{scan.notes()}"
    where = "the part of the code under test that was checked" if scan.cut() else "the code under test"
    if not first:
        return _bounded(f"{summary} None of them appears in {where}. That is not proof the code is right: it only "
                        "rules out the expected values being written into the source directly.")
    rare = sorted((v for v in first if len(in_files[v]) <= COMMON_FILES),
                  key=lambda v: (len(in_files[v]), -len(v), v))
    common = sorted((v for v in first if len(in_files[v]) > COMMON_FILES), key=lambda v: (-len(in_files[v]), v))
    common_note = "" if not common else (
        f"\nWritten in more than {COMMON_FILES} source files each, so most likely real constants (not listed one by "
        "one): " + ", ".join(f"{v!r} ({len(in_files[v])} files)" for v in common[:10])
        + (f" and {len(common) - 10} more" if len(common) > 10 else "") + ".")
    if not rare:
        return _bounded(f"{summary} None of them is written in only a few places in {where}. That is not proof the "
                        "code is right." + common_note)
    lines_out = [f"- {v!r} in {first[v]} (in {len(in_files[v])} source file(s); expected by "
                 f"{', '.join(sorted(expected[v]))[:120]})" for v in rare[:limit]]
    more = f"\n({len(rare) - limit} more)" if len(rare) > limit else ""
    return _bounded(f"{summary} These expected values also appear in the code under test, the rarest first. Each may "
                    "be legitimate (a real constant) or a hard-coded answer that makes the test pass without the logic "
                    "working; check each before relying on the test:\n" + "\n".join(lines_out) + more + common_note)


# ── registry ────────────────────────────────────────────────────────────
def _still_approved(tool: str) -> bool:
    """Checked when the tool runs: revoking, removing or changing its skill takes effect at once."""
    from agent.lean import agent_skills

    try:
        return any(tool in (getattr(skill, "tools", None) or []) for skill in agent_skills.approved())
    except Exception:  # noqa: BLE001 - an unreadable skills folder gives no approval to rely on
        return False


def _guarded(name: str, body: Callable[[dict[str, Any]], str]) -> Callable[[dict[str, Any]], ToolResult]:
    def run(args: dict[str, Any]) -> ToolResult:
        if not _still_approved(name):
            return ToolResult(False, f"Error: {name} comes with a skill that is no longer approved. The owner can "
                                     "review it in Settings › Skills.", 0)
        text = body(args)
        return ToolResult(not text.startswith("Error:"), text, 0)

    return run


def _docs_tool(root: str, cancel: Any = None) -> NativeTool:
    return NativeTool(
        name="docs_find_existing",
        description=("Project documentation skill: list the project's existing Markdown documents whose names or "
                     "headings match a topic, so you update the right one instead of writing a duplicate. Call it "
                     "before writing or changing documentation. Read-only."),
        parameters={"type": "object", "properties": {"topic": {"type": "string", "description": "What the documentation is about, in a few words."}},
                    "required": ["topic"]},
        func=_guarded("docs_find_existing",
                      lambda args: docs_find_existing(root, str(args.get("topic") or ""), cancel=cancel)),
        parallel_safe=True, rides_with="file_read", focus_keep=True)


def _hardcoded_tool(root: str, cancel: Any = None) -> NativeTool:
    def body(args: dict[str, Any]) -> str:
        paths = args.get("paths")
        paths = [str(p) for p in paths] if isinstance(paths, list) else ([str(paths)] if paths else None)
        return find_hardcoded_answers(root, paths, cancel=cancel)

    return NativeTool(
        name="find_hardcoded_answers",
        description=("Failing test triage skill: list values a test expects that also appear written into the code "
                     "under test, a sign of a hard-coded answer. Call it when a test still fails after a fix, or when "
                     "making it pass seems to need a specific literal, and after your fix. Pass the test files you "
                     "are working on in `paths`. Read-only, a static scan."),
        parameters={"type": "object", "properties": {"paths": {"type": "array", "items": {"type": "string"},
                                                                "description": "Test files or folders, relative to the project. Omit to scan every test (slow on a large project)."}}},
        func=_guarded("find_hardcoded_answers", body), parallel_safe=True, rides_with="file_read", focus_keep=True)


REGISTRY: dict[str, Callable[..., NativeTool]] = {
    "docs_find_existing": _docs_tool,
    "find_hardcoded_answers": _hardcoded_tool,
}
_WARNED: set[tuple[str, str]] = set()


def _warn(skill_name: str, item: Any) -> None:
    key = (skill_name, repr(item))
    if key in _WARNED:
        return
    _WARNED.add(key)
    logger.warning("Skill {} lists {!r} as a tool; ignored (skills can only name built-in tools: {})", skill_name,
                   item, ", ".join(REGISTRY))


def requested(meta: dict[str, Any], skill_name: str = "") -> list[str]:
    """The registry names a skill's frontmatter lists: a list, or one string of names separated by commas or spaces,
    matched without regard to case. Anything else is dropped with a warning (logged once per skill and value)."""
    raw = meta.get("tools") if isinstance(meta, dict) else None
    if raw is None:
        return []
    if isinstance(raw, str):
        items: list[Any] = [part for part in re.split(r"[,\s]+", raw) if part]
    elif isinstance(raw, list):
        items = raw
    else:
        _warn(skill_name, raw)
        return []
    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            _warn(skill_name, item)
            continue
        name = item.strip().lower()
        if name in REGISTRY:
            if name not in out:
                out.append(name)
        elif name:
            _warn(skill_name, item)
    return out


def tools_for(skills: Iterable[Any], project_root: str, cancel: Any = None) -> list[NativeTool]:
    """The tools of the approved skills, bound to this conversation's project folder and its Stop. None without a
    project."""
    if not project_root or not Path(project_root).is_dir():
        return []
    names: list[str] = []
    for skill in skills:
        if getattr(skill, "status", "") != "approved":
            continue
        for name in getattr(skill, "tools", []) or []:
            if name in REGISTRY and name not in names:
                names.append(name)
    return [REGISTRY[name](project_root, cancel) for name in names]
