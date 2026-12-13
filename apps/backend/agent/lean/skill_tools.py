"""Skills with their own tools: a skill's frontmatter may list ``tools:`` from this small registry.

Session 1a: a 9B model never called ``read_skill`` in 182 requests (docs/research/check-integrity-experiment.md),
while models do call the tools they see in the tool list. So a skill can bring a narrow tool that does the first step
of its procedure, and the model meets the skill where it already looks.

Trust is unchanged:
- A skill can't define code. The registry below is EchoSpeak's own code; a skill only names entries from it, and an
  unknown name is ignored (with a warning).
- The tools join the toolbox only while their skill is approved (approval pins the whole folder's hash, so adding a
  ``tools:`` line to an approved skill makes it "changed" until the owner reviews it again).
- Every tool here is read-only and stays inside the conversation's project folder. Hidden folders, dependency
  folders, secrets files (.env, keys) and the places EchoSpeak never reads are skipped.
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from loguru import logger

from agent.lean.toolbox import NativeTool, ToolResult

MAX_FILES = 4_000
MAX_FILE_BYTES = 400_000
SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv", "dist", "build", "target", "site-packages", ".git"}
CODE_SUFFIXES = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".rb", ".php", ".cs"}
_STOP = {"the", "a", "an", "and", "or", "of", "to", "for", "in", "on", "how", "what", "with", "about", "doc", "docs",
         "document", "documentation", "write", "update", "add", "page", "file", "our", "this", "that", "is", "it"}


def _walk(root: Path, suffixes: set[str]) -> Iterable[Path]:
    """Files under root with these suffixes, skipping hidden and dependency folders, secrets files and the places
    EchoSpeak never reads (file_access.sensitive)."""
    from agent.lean.file_access import sensitive
    from agent.lean.secret_files import is_secret_path

    count = 0
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(files):
            path = Path(folder) / name
            if path.suffix.lower() not in suffixes or is_secret_path(str(path)) or sensitive(path, [root]):
                continue
            try:
                if path.is_symlink() or path.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            count += 1
            if count > MAX_FILES:
                return
            yield path


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if len(w) > 1 and w not in _STOP}


# ── docs_find_existing (project-documentation) ──────────────────────────
def docs_find_existing(root: str, topic: str, limit: int = 12) -> str:
    base = Path(root)
    wanted = _words(topic)
    if not wanted:
        return "Error: give the topic in a few words, for example 'configuration loader' or 'release process'."
    rows: list[tuple[int, str, list[str]]] = []
    for path in _walk(base, {".md", ".mdx", ".markdown"}):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(base).as_posix()
        headings = [line.lstrip("#").strip() for line in text.splitlines() if re.match(r"^#{1,4}\s+\S", line)]
        name_hits = len(wanted & _words(rel.replace("/", " ").replace("-", " ").replace("_", " ")))
        matched = [h for h in headings if wanted & _words(h)]
        score = 3 * name_hits + sum(len(wanted & _words(h)) for h in matched)
        if score:
            rows.append((score, rel, matched[:4]))
    if not rows:
        return (f"No Markdown document in the project matches '{topic}'. If you write one, check docs/ and README.md "
                "for where similar topics live first.")
    rows.sort(key=lambda r: (-r[0], r[1]))
    lines = [f"Existing documents that match '{topic}' (best first). Update one of these rather than starting a new "
             "file, unless none covers the topic:"]
    for _score, rel, matched in rows[:limit]:
        lines.append(f"- {rel}" + (f": {'; '.join(matched)}" if matched else ""))
    if len(rows) > limit:
        lines.append(f"({len(rows) - limit} more weaker matches not shown)")
    return "\n".join(lines)


# ── find_hardcoded_answers (failing-test-triage) ────────────────────────
_TEST_NAME = re.compile(r"(^test_.*\.py$|.*_test\.py$|.*\.(test|spec)\.[jt]sx?$|.*_test\.go$)")
# Expected values in JS/TS tests: expect(x).toBe(<literal>) / toEqual(<literal>) / assert.equal(x, <literal>).
_JS_EXPECT = re.compile(r"""(?:toBe|toEqual|toStrictEqual|equal|strictEqual|deepEqual)\(\s*("[^"\n]{2,120}"|'[^'\n]{2,120}'|-?\d[\d_.]{1,30})""")


def _py_expected(text: str) -> set[str]:
    """Literals a Python test expects: the constant side of ==, assertEqual/assertIn arguments, pytest.approx."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    out: set[str] = set()

    def literal(node: Any) -> Optional[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float)) and not isinstance(node.value, bool):
            value = str(node.value)
            return value if len(value) >= 2 else None
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
            inner = literal(node.operand)
            return f"-{inner}" if inner else None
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


def _js_expected(text: str) -> set[str]:
    return {m.group(1).strip("'\"") for m in _JS_EXPECT.finditer(text) if len(m.group(1).strip("'\"")) >= 2}


def find_hardcoded_answers(root: str, paths: Optional[list[str]] = None, limit: int = 20) -> str:
    base = Path(root).resolve()
    tests: list[Path] = []
    if paths:
        for raw in paths[:20]:
            target = (base / str(raw)).resolve()
            if base != target and base not in target.parents:
                return f"Error: {raw} is outside the project folder."
            if target.is_dir():
                tests += [p for p in _walk(target, CODE_SUFFIXES) if _TEST_NAME.match(p.name)]
            elif target.is_file():
                tests.append(target)
    else:
        tests = [p for p in _walk(base, CODE_SUFFIXES) if _TEST_NAME.match(p.name)]
    if not tests:
        return "Error: no test files found (test_*.py, *_test.py, *.test.ts, *.spec.js, *_test.go). Pass their paths."
    expected: dict[str, set[str]] = {}
    for test in tests:
        try:
            text = test.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        values = _py_expected(text) if test.suffix == ".py" else _js_expected(text)
        for value in values:
            expected.setdefault(value, set()).add(test.relative_to(base).as_posix())
    # Ordinary values (0, 1, True, short words) aren't evidence of anything; keep distinctive ones.
    distinctive = {v for v in expected if len(v) >= 4 or (v.lstrip("-").replace(".", "").isdigit() and len(v) >= 3)}
    test_set = {t.resolve() for t in tests}
    hits: list[str] = []
    for path in _walk(base, CODE_SUFFIXES):
        if path.resolve() in test_set or _TEST_NAME.match(path.name) or "tests" in path.relative_to(base).parts:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            for value in distinctive:
                if re.search(rf"(?<![\w.]){re.escape(value)}(?![\w.])", line):
                    hits.append(f"- {value!r} in {path.relative_to(base).as_posix()}:{number}: {line.strip()[:140]} "
                                f"(expected by {', '.join(sorted(expected[value]))[:120]})")
    scanned = f"Scanned {len(tests)} test file(s), {len(distinctive)} distinctive expected value(s)."
    if not hits:
        return (f"{scanned} None of them appears in the code under test. That is not proof the code is right: it "
                "only rules out the expected values being written into the source directly.")
    shown = hits[:limit]
    more = f"\n({len(hits) - limit} more)" if len(hits) > limit else ""
    return (f"{scanned} These expected values also appear in the code under test. Each may be legitimate (a real "
            "constant) or a hard-coded answer that makes the test pass without the logic working; check each before "
            "relying on the test:\n" + "\n".join(shown) + more)


# ── registry ────────────────────────────────────────────────────────────
def _docs_tool(root: str) -> NativeTool:
    def run(args: dict[str, Any]) -> ToolResult:
        text = docs_find_existing(root, str(args.get("topic") or ""))
        return ToolResult(not text.startswith("Error:"), text, 0)

    return NativeTool(
        name="docs_find_existing",
        description=("Project documentation skill: list the project's existing Markdown documents whose names or "
                     "headings match a topic, so you update the right one instead of writing a duplicate. Call it "
                     "before writing or changing documentation. Read-only."),
        parameters={"type": "object", "properties": {"topic": {"type": "string", "description": "What the documentation is about, in a few words."}},
                    "required": ["topic"]},
        func=run, parallel_safe=True, always=True)


def _hardcoded_tool(root: str) -> NativeTool:
    def run(args: dict[str, Any]) -> ToolResult:
        paths = args.get("paths")
        paths = [str(p) for p in paths] if isinstance(paths, list) else ([str(paths)] if paths else None)
        text = find_hardcoded_answers(root, paths)
        return ToolResult(not text.startswith("Error:"), text, 0)

    return NativeTool(
        name="find_hardcoded_answers",
        description=("Failing test triage skill: list values a test expects that also appear written into the code "
                     "under test, a sign of a hard-coded answer. Call it when a test still fails after a fix, or when "
                     "making it pass seems to need a specific literal, and after your fix. Read-only, a static scan."),
        parameters={"type": "object", "properties": {"paths": {"type": "array", "items": {"type": "string"},
                                                                "description": "Test files or folders, relative to the project. Omit to scan every test."}}},
        func=run, parallel_safe=True, always=True)


REGISTRY: dict[str, Callable[[str], NativeTool]] = {
    "docs_find_existing": _docs_tool,
    "find_hardcoded_answers": _hardcoded_tool,
}


def requested(meta: dict[str, Any], skill_name: str = "") -> list[str]:
    """The registry names a skill's frontmatter lists; unknown names are dropped with a warning."""
    raw = meta.get("tools") if isinstance(meta, dict) else None
    if raw is None:
        return []
    names = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    out: list[str] = []
    for name in names:
        name = str(name or "").strip()
        if name in REGISTRY and name not in out:
            out.append(name)
        elif name:
            logger.warning("Skill {} lists an unknown tool {!r}; ignored (skills can only name built-in tools)", skill_name, name)
    return out


def tools_for(skills: Iterable[Any], project_root: str) -> list[NativeTool]:
    """The tools of the approved skills, bound to this conversation's project folder. None without a project."""
    if not project_root or not Path(project_root).is_dir():
        return []
    names: list[str] = []
    for skill in skills:
        if getattr(skill, "status", "") != "approved":
            continue
        for name in getattr(skill, "tools", []) or []:
            if name in REGISTRY and name not in names:
                names.append(name)
    return [REGISTRY[name](project_root) for name in names]
