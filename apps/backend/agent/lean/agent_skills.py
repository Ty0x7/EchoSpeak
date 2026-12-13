"""Agent Skills: the open SKILL.md format, loaded the way other agents load it.

A skill is a folder with a SKILL.md file: YAML frontmatter (`name`,
`description`) and Markdown instructions, plus any files those instructions
mention. Agents see only each approved skill's name and description in their
prompt; `read_skill` loads the instructions (or one of the skill's files) when a
task needs them. That keeps many skills cheap in context.

Trust (OWASP ASI04, supply chain): a skill is offered to agents only after the
owner approved it, and approval pins a SHA-256 of the whole folder. Any change,
however small, turns it back into "changed since you approved it" until the
owner looks again. Skills never run anything by themselves: a script inside a
skill runs only through the terminal, under the usual approvals.

Skills come from: importing a folder or pasting a SKILL.md (Settings › Skills),
or turning a proven ("established") learning lesson into a draft skill.
"""

from __future__ import annotations
from agent.atomic_replace import replace as atomic_replace

import hashlib
import json
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from agent.lean.toolbox import NativeTool, ToolResult

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_FOLDER_BYTES = 2 * 1024 * 1024
MAX_FILES = 200
MAX_READ_CHARS = 60_000
TRUST_FILE = ".trust.json"

_lock = threading.Lock()


def skills_dir() -> Path:
    from config import DATA_DIR

    path = Path(DATA_DIR) / "agent-skills"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class AgentSkill:
    name: str
    description: str
    body: str
    folder: Path
    digest: str
    status: str  # approved | needs_review | changed | invalid
    problem: str = ""
    files: list[str] = field(default_factory=list)
    # Built-in tools this skill brings while approved (frontmatter `tools:`, agent/lean/skill_tools.py).
    tools: list[str] = field(default_factory=list)

    def public(self, *, with_body: bool = False) -> dict[str, Any]:
        data = {
            "name": self.name,
            "description": self.description,
            "status": self.status,
            "problem": self.problem,
            "files": list(self.files),
            "tools": list(self.tools),
            "digest": self.digest[:12],
        }
        if with_body:
            data["body"] = self.body
        return data


# ── parsing ──────────────────────────────────────────────────────────

def parse_skill_md(text: str) -> tuple[dict[str, Any], str, str]:
    """(frontmatter, body, problem). An empty problem means it's a valid SKILL.md."""
    import yaml

    text = str(text or "").replace("\r\n", "\n").lstrip("﻿")
    match = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not match:
        return {}, text.strip(), "SKILL.md must start with frontmatter between --- lines (name and description)."
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        return {}, match.group(2).strip(), f"The frontmatter isn't valid YAML: {exc}"
    if not isinstance(meta, dict):
        return {}, match.group(2).strip(), "The frontmatter must be a set of key: value lines."
    body = match.group(2).strip()
    name = str(meta.get("name") or "").strip()
    description = " ".join(str(meta.get("description") or "").split())
    if not name or len(name) > MAX_NAME or not NAME_RE.match(name):
        return meta, body, "The name must be lowercase letters, digits and single hyphens (up to 64 characters)."
    if not description:
        return meta, body, "The description is missing. It tells agents when to use the skill."
    if len(description) > MAX_DESCRIPTION:
        return meta, body, "The description is longer than 1,024 characters."
    if not body:
        return meta, body, "The skill has no instructions under the frontmatter."
    return meta, body, ""


def _folder_files(folder: Path) -> list[Path]:
    files = []
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Skills can't contain links ({path.name}).")
        if path.is_file() and path.name != TRUST_FILE:
            files.append(path)
    if len(files) > MAX_FILES:
        raise ValueError(f"A skill can have at most {MAX_FILES} files.")
    if sum(p.stat().st_size for p in files) > MAX_FOLDER_BYTES:
        raise ValueError("A skill folder can be at most 2 MB.")
    return files


def folder_digest(folder: Path) -> str:
    """SHA-256 over every file's relative path and bytes, in a stable order."""
    sha = hashlib.sha256()
    for path in _folder_files(folder):
        sha.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
        sha.update(path.read_bytes() + b"\0")
    return sha.hexdigest()


# ── trust ────────────────────────────────────────────────────────────

def _trust() -> dict[str, str]:
    path = skills_dir() / TRUST_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_trust(trust: dict[str, str]) -> None:
    path = skills_dir() / TRUST_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(trust, indent=2, sort_keys=True), encoding="utf-8")
    atomic_replace(tmp, path)


def load(folder: Path, trust: Optional[dict[str, str]] = None) -> AgentSkill:
    trust = _trust() if trust is None else trust
    name = folder.name
    try:
        files = _folder_files(folder)
        digest = folder_digest(folder)
    except (OSError, ValueError) as exc:
        return AgentSkill(name, "", "", folder, "", "invalid", str(exc))
    skill_md = folder / "SKILL.md"
    if not skill_md.is_file():
        return AgentSkill(name, "", "", folder, digest, "invalid", "The folder has no SKILL.md.")
    meta, body, problem = parse_skill_md(skill_md.read_text(encoding="utf-8", errors="replace"))
    description = " ".join(str(meta.get("description") or "").split())
    if not problem and str(meta.get("name")) != name:
        problem = f"The name in SKILL.md ({meta.get('name')}) doesn't match its folder ({name})."
    rel = [p.relative_to(folder).as_posix() for p in files if p.name != "SKILL.md"]
    if problem:
        return AgentSkill(name, description, body, folder, digest, "invalid", problem, rel)
    pinned = trust.get(name, "")
    status = "approved" if pinned == digest else "changed" if pinned else "needs_review"
    from agent.lean import skill_tools

    return AgentSkill(name, description, body, folder, digest, status, "", rel, skill_tools.requested(meta, name))


def list_skills() -> list[AgentSkill]:
    trust = _trust()
    return [load(path, trust) for path in sorted(skills_dir().iterdir()) if path.is_dir() and not path.name.startswith(".")]


def get(name: str) -> Optional[AgentSkill]:
    if not NAME_RE.match(str(name or "")):
        return None
    folder = skills_dir() / name
    return load(folder) if folder.is_dir() else None


def approved() -> list[AgentSkill]:
    return [skill for skill in list_skills() if skill.status == "approved"]


def approve(name: str, digest: str = "") -> AgentSkill:
    """Pin the skill as it is now. `digest` (from the review screen) must still match."""
    with _lock:
        skill = get(name)
        if skill is None:
            raise KeyError(name)
        if skill.status == "invalid":
            raise ValueError(skill.problem)
        if digest and not skill.digest.startswith(digest):
            raise ValueError("The skill changed while you were reviewing it. Review it again.")
        trust = _trust()
        trust[name] = skill.digest
        _save_trust(trust)
        return load(skill.folder, trust)


def remove(name: str) -> bool:
    with _lock:
        skill = get(name)
        if skill is None:
            return False
        shutil.rmtree(skill.folder)
        trust = _trust()
        if trust.pop(name, None) is not None:
            _save_trust(trust)
        return True


# ── adding skills ────────────────────────────────────────────────────

def _install(name: str, writer, *, overwrite: bool = True) -> AgentSkill:
    """Write a skill into a staging folder, then swap it in. It always needs review."""
    with _lock:
        root = skills_dir()
        if not overwrite and (root / name).exists():
            raise ValueError("This skill is already installed. Your existing files were kept.")
        staging = root / f".incoming-{name}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir()
        try:
            writer(staging)
            folder_digest(staging)  # size, file count and no links
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        target = root / name
        if target.exists():
            shutil.rmtree(target)
        for attempt in range(6):
            try:
                atomic_replace(staging, target)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(.05 * (attempt + 1))  # transient Windows scanner/sharing lock
    return load(target)


def import_text(skill_md: str) -> AgentSkill:
    meta, _body, problem = parse_skill_md(skill_md)
    if problem:
        raise ValueError(problem)
    name = str(meta["name"])
    return _install(name, lambda folder: (folder / "SKILL.md").write_text(skill_md.replace("\r\n", "\n"), encoding="utf-8"))


def import_documentation_skill() -> AgentSkill:
    """Explicit owner action; never replace a user's existing skill or approve it."""
    name = "project-documentation"
    if get(name) is not None:
        raise ValueError("This skill is already installed. Your existing files were kept.")
    bundled = bundled_dir() / name
    source = Path(__file__).resolve().parents[4] / ".agents/skills" / name
    return import_folder(str(bundled if bundled.is_dir() else source), overwrite=False)


def bundled_dir() -> Path:
    """Skills that ship with EchoSpeak (apps/backend/resources/agent-skills, packaged as resources/agent-skills)."""
    return Path(__file__).resolve().parents[2] / "resources" / "agent-skills"


def skill_sources(project_root: str = "") -> list[tuple[Path, str]]:
    """Folders of skill folders to offer, with a label: EchoSpeak's own, then where agents keep them.

    The same places Claude Code and Codex read (~/.claude/skills, ~/.codex/skills, ~/.agents/skills,
    and a project's .agents/skills), plus ~/.echospeak/skills (agent/home.py). Nothing here is
    used directly: a skill is copied in and approved like any import.
    """
    from agent import home

    user = Path.home()
    sources = [(bundled_dir(), "Comes with EchoSpeak"),
               # A source checkout keeps project-documentation in the repo's .agents/skills (the installer bundles it).
               (Path(__file__).resolve().parents[4] / ".agents" / "skills", "Comes with EchoSpeak"),
               (home.skills_dir(), str(home.skills_dir())),
               (user / ".agents" / "skills", str(user / ".agents" / "skills")),
               (user / ".claude" / "skills", str(user / ".claude" / "skills")),
               (user / ".codex" / "skills", str(user / ".codex" / "skills"))]
    if project_root:
        sources.append((Path(project_root) / ".agents" / "skills", str(Path(project_root) / ".agents" / "skills")))
    return sources


def available(project_root: str = "") -> list[dict[str, str]]:
    """Skills found in those folders that aren't installed yet: name, description, where, and the folder to import."""
    installed = {skill.name for skill in list_skills()}
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for root, label in skill_sources(project_root):
        try:
            folders = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            continue
        for folder in folders[:50]:
            try:
                meta, _body, problem = parse_skill_md((folder / "SKILL.md").read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            name = str(meta.get("name") or "")
            if problem or name in installed or name in seen:
                continue
            seen.add(name)
            found.append({"name": name, "description": str(meta.get("description") or "")[:300],
                          "source": label, "path": str(folder)})
    return found


def import_folder(source: str, *, overwrite: bool = True) -> AgentSkill:
    src = Path(str(source or "")).expanduser()
    if not src.is_dir():
        raise ValueError("That folder doesn't exist.")
    if not (src / "SKILL.md").is_file():
        raise ValueError("That folder has no SKILL.md.")
    meta, _body, problem = parse_skill_md((src / "SKILL.md").read_text(encoding="utf-8", errors="replace"))
    if problem:
        raise ValueError(problem)
    for path in src.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Skills can't contain links ({path.name}).")

    def copy(folder: Path) -> None:
        for path in src.rglob("*"):
            if path.is_file() and path.name != TRUST_FILE:
                dest = folder / path.relative_to(src)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)

    return _install(str(meta["name"]), copy, overwrite=overwrite)


def skill_from_lesson(lesson: Any, name: str = "") -> AgentSkill:
    """Draft a skill from a proven lesson. It still needs the owner's approval."""
    if str(getattr(lesson, "status", "")) != "established":
        raise ValueError("Only established lessons (proven by results) can become skills.")
    title = " ".join(str(getattr(lesson, "title", "") or "").split())
    text = str(getattr(lesson, "text", "") or "").strip()
    slug = name or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:MAX_NAME].strip("-") or "lesson"
    if not NAME_RE.match(slug):
        raise ValueError("Pick a name with lowercase letters, digits and hyphens.")
    task_kind = str(getattr(lesson, "task_kind", "") or "").strip()
    avoid = str(getattr(lesson, "kind", "do")) == "avoid"
    description = (f"{'What to avoid' if avoid else 'How to approach'} {task_kind or 'tasks like this'}: {title}")[:MAX_DESCRIPTION]
    skill_md = (
        f"---\nname: {slug}\ndescription: {json.dumps(description)}\n---\n\n"
        f"# {title}\n\n{text}\n\n"
        f"_Made from a lesson EchoSpeak learned and proved on {getattr(lesson, 'wins', 0)} tasks._\n"
    )
    return import_text(skill_md)


MAX_PROPOSED_CHARS = 20_000


def propose(args: dict[str, Any]) -> str:
    """An agent drafts a skill from work that worked. It waits for the owner's review like any import.

    Agents learn procedures the hard way (how a launcher's menus go, which keys a game wants);
    a draft skill keeps that for next time without letting an agent give itself instructions:
    nothing it writes is read back until the owner approves it in Settings › Skills.
    """
    name = str(args.get("name") or "").strip().lower()
    description = " ".join(str(args.get("description") or "").split())
    instructions = str(args.get("instructions") or "").replace("\r\n", "\n").strip()
    if not NAME_RE.match(name) or len(name) > MAX_NAME:
        return "Error: name must be lowercase letters, digits and hyphens, e.g. minecraft-new-world."
    if not description:
        return "Error: description is missing: one sentence on when to use the skill."
    if not instructions:
        return "Error: instructions are missing: the steps that worked, as Markdown."
    if len(instructions) > MAX_PROPOSED_CHARS:
        return f"Error: instructions are too long ({len(instructions)} characters); keep them under {MAX_PROPOSED_CHARS}."
    existing = get(name)
    if existing is not None and existing.status != "needs_review":
        return (f"Error: a skill named {name} is already installed. Pick another name; the user can change "
                "existing skills in Settings › Skills.")
    skill_md = (f"---\nname: {name}\ndescription: {json.dumps(description[:MAX_DESCRIPTION])}\n---\n\n"
                f"{instructions}\n\n_Drafted by an EchoSpeak agent from a task it completed._\n")
    try:
        import_text(skill_md)
    except ValueError as exc:
        return f"Error: {exc}"
    return (f"Saved {name} as a draft skill. It isn't active yet: the user reviews and approves it in Settings › "
            "Skills. Tell them it's waiting there.")


def propose_skill_tool() -> NativeTool:
    return NativeTool(
        name="propose_skill",
        description=("Draft a skill (reusable instructions) from something you just worked out and that worked, such "
                     "as how to drive a particular app or game, or a multi-step routine the user will ask for again. "
                     "Offer it first and save it when the user agrees. Write only steps that worked, not guesses. "
                     "It stays a draft until the user approves it in Settings › Skills."),
        parameters={"type": "object", "properties": {
            "name": {"type": "string", "description": "Lowercase-with-hyphens, e.g. minecraft-new-world."},
            "description": {"type": "string", "description": "One sentence: what it does and when to use it."},
            "instructions": {"type": "string", "description": "Markdown steps: what to look for on screen, what to "
                             "click or press, how to check each step worked, and what to do when it doesn't."},
        }, "required": ["name", "description", "instructions"]},
        func=propose,
    )


# ── what agents see ──────────────────────────────────────────────────

def matching_skill(goal: str, skills: list[AgentSkill]) -> str:
    """Select one approved workflow on a clear title or description match; abstain on ties."""
    stop = {"this", "that", "when", "with", "from", "into", "your", "user", "task",
            "project", "review", "request", "using", "please", "should", "before", "after"}
    def words(text: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]+", text.lower()))
    tokens = words(goal)
    if re.search(r"\b[\w-]+\.\w+\b", goal):
        tokens.add("file")
    scores = []
    for skill in skills:
        if skill.status != "approved":
            continue
        title = words(skill.name)
        overlap = {w for w in tokens & words(skill.description) if len(w) >= 4} - stop
        if title <= tokens or len(overlap) >= 2:
            scores.append(((title <= tokens, len(overlap)), skill.name))
    scores.sort(reverse=True)
    return scores[0][1] if scores and (len(scores) == 1 or scores[0][0] > scores[1][0]) else ""


def prompt_section(skills: Optional[list[AgentSkill]] = None, *, compact: bool = False,
                   offered: Optional[set[str]] = None) -> str:
    """The Skills section of the prompt. ``offered``: this turn's tool names; a skill's own tools are named only when
    they are among them (no project, the Chat profile or a persona without file tools leaves them out)."""
    skills = approved() if skills is None else skills
    if not skills:
        return ""
    lines = [
        "## Skills",
        "Approved instructions for specific kinds of tasks. When a task matches one, call read_skill with its name "
        "first and follow it within your available permissions. Files a skill mentions can be read with read_skill(name, file).",
    ]
    for skill in skills[:40]:
        line = f"- {skill.name}: {skill.description[:160] if compact else skill.description}"
        tools = [name for name in skill.tools if offered is None or name in offered]
        if tools:
            # Its own tools (agent/lean/skill_tools.py), when this turn offers them: naming them ties them to the skill.
            line += f" Its tools: {', '.join(tools)}."
        lines.append(line)
    return "\n".join(lines)


def read_skill(args: dict[str, Any]) -> str:
    skill = get(str(args.get("name") or "").strip())
    return _skill_text(args, skill)


def _skill_text(args: dict[str, Any], skill: Optional[AgentSkill]) -> str:
    name = str(args.get("name") or "").strip()
    if skill is None or skill.status != "approved":
        names = ", ".join(s.name for s in approved()) or "none"
        return f"Error: no approved skill named '{name}'. Approved skills: {names}."
    wanted = str(args.get("file") or "").strip().replace("\\", "/")
    if not wanted:
        return f"# Skill: {skill.name}\n\n{skill.body[:MAX_READ_CHARS]}"
    target = (skill.folder / wanted).resolve()
    if skill.folder.resolve() not in target.parents or not target.is_file() or target.name == TRUST_FILE:
        return f"Error: '{wanted}' isn't a file in the {skill.name} skill. Files: {', '.join(skill.files) or 'none'}."
    data = target.read_bytes()
    if b"\0" in data[:4096]:
        return f"Error: '{wanted}' is a binary file; read_skill only returns text."
    return data.decode("utf-8", errors="replace")[:MAX_READ_CHARS]


def read_skill_tool() -> NativeTool:
    def load(args: dict[str, Any]) -> ToolResult:
        skill = get(str(args.get("name") or "").strip())
        text = _skill_text(args, skill)
        ok = skill is not None and skill.status == "approved" and not text.startswith("Error:")
        return ToolResult(ok, text, 0, meta={"skill_name": skill.name, "skill_digest": skill.digest} if ok else {})

    return NativeTool(
        name="read_skill",
        description=("Load an approved skill's instructions (or one of its files) before doing a task it covers. "
                     "Skills are listed in the system prompt under 'Skills'."),
        parameters={"type": "object", "properties": {
            "name": {"type": "string", "description": "The skill's name, exactly as listed."},
            "file": {"type": "string", "description": "Optional: a file inside the skill, e.g. reference.md."},
        }, "required": ["name"]},
        func=load,
        parallel_safe=True,
        always=True,
    )
