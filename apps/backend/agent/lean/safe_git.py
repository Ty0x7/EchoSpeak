"""Run git on a folder the model can write to, without letting that folder run a program.

The backend runs on the host, with network and the whole home folder. A project folder is
writable from inside the sandbox, so anything git reads from it (``.git/config``,
``.gitattributes``, hooks, submodules) is untrusted. Git can run programs from that data:
filters, ``core.fsmonitor``, hooks (files and ``hook.<name>.command``), ``diff.external``,
textconv, gpg programs, ``remote.<x>.uploadpack`` (a partial clone fetches lazily), and any
``[include]`` pulls in yet another config file. A deny list can never be complete, and the
model can change the folder between our check and git's run. So:

1. **Linux: git runs inside bubblewrap.** No network, its own PID namespace, an empty home,
   no credentials in the environment, the project mounted read-only at its real path and
   nothing else of the user's files visible. If the sandbox cannot start the answer is
   ``None`` ("git info unavailable"); host git is never used on Linux.
2. **Everywhere (the floor, also used inside the sandbox):** only read-only subcommands are
   allowed, the environment is rebuilt, code-running settings are overridden on the command
   line, lazy fetching is off, and the repository's own config is read first without
   following includes. An include, a partial clone, a config hook, ``core.worktree`` or an
   unreadable config means git is not run at all.

``None`` always means "git information unavailable"; callers must say so, not "not a repository".
A few EchoSpeak-owned worktree paths need a write (``worktree add``, ``read-tree``); they ask
for it with ``writable=`` and then only those folders are mounted read-write.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional, Sequence

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROBE_RUN = subprocess.run   # the sandbox probe is not affected by code that wraps subprocess.run


class Unavailable(Exception):
    """Git cannot be run safely here. ``kind``: missing, timeout, sandbox, untrusted or refused."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(detail or kind)
        self.kind = kind

# Command-line values beat repository, global and system config.
_FIXED = (
    "core.fsmonitor=false", "core.hooksPath=/dev/null", "core.untrackedCache=false",
    "core.pager=cat", "core.editor=", "core.sshCommand=", "core.gitProxy=", "core.askPass=",
    "credential.helper=", "protocol.ext.allow=never", "protocol.allow=never",
    "status.submoduleSummary=false", "transfer.bundleURI=false", "log.showSignature=false",
    "gpg.program=", "gpg.ssh.program=", "gpg.x509.program=", "gpg.ssh.defaultKeyCommand=",
    "safe.bareRepository=explicit",
)

# Config variables that name a program (section -> last part). Blanked by name when found.
_PROGRAM_VARIABLES = {
    "filter": {"clean", "smudge", "process", "required"},
    "diff": {"command", "textconv"},
    "merge": {"driver", "recursivedriver"},
    "difftool": {"cmd"},
    "mergetool": {"cmd"},
    "credential": {"helper"},
}
# Settings after which git is not run at all.
_REFUSED = re.compile(
    r"^(include|includeif)\b"                 # another file we did not read
    r"|^hook\."                               # config hooks
    r"|^core\.worktree$"                      # points outside the project
    r"|^extensions\.partialclone$|^extensions\.worktreeconfig$"
    r"|\.(promisor|partialclonefilter|uploadpack|receivepack|vcs)$",
    re.I)
_SAFE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.@_/+:\-]*$")
_MAX_CONFIG = 256_000

# Read-only subcommands, with the options that would make them write or run something refused.
_READ_ONLY = {"status", "diff", "log", "show", "rev-parse", "rev-list", "ls-files", "ls-tree", "cat-file",
              "symbolic-ref", "for-each-ref", "merge-base", "describe", "name-rev", "diff-tree", "diff-index"}
_NEVER_ARGS = re.compile(r"^(--output(=|$)|--ext-diff$|--textconv$|--recurse-submodules|--open-files-in-pager|"
                         r"--exec-path|--upload-pack|--receive-pack|--git-dir|--work-tree|--no-index$|"
                         r"--config-env|--show-signature$|--paginate)")
_BRANCH_READ = {"--show-current", "--list", "-l", "-a", "-r", "-v", "--all", "--remotes"}


def _subcommand_allowed(words: Sequence[str], writable: bool) -> bool:
    """Only reads, plus (when the caller names folders to write) the two writes the worktree code needs."""
    if not words or words[0].startswith("-"):
        return False
    name, rest = words[0], list(words[1:])
    if any(_NEVER_ARGS.match(word) for word in rest):
        return False
    if name in _READ_ONLY:
        return True
    if name == "branch":
        return bool(rest) and all(word in _BRANCH_READ for word in rest)
    if name == "remote":
        return rest in ([], ["-v"]) or (rest[:1] == ["get-url"] and len(rest) == 2)
    if name == "config":
        return bool(rest) and rest[0] in {"--get", "--get-all", "--get-regexp", "--list", "-l"}
    if name == "clean":
        return any(word in {"-n", "--dry-run"} or re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", word) for word in rest)
    if writable:
        return name in {"read-tree", "worktree"}
    return False


def _find(program: str) -> Optional[str]:
    """The first executable on PATH (searched here so nothing that wraps shutil.which can swap it)."""
    names = (program + ".exe", program + ".cmd") if os.name == "nt" else (program,)
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        for name in names:
            candidate = os.path.join(folder or ".", name)
            if os.path.isabs(candidate) and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def _git_binary() -> Optional[str]:
    return _find("git")


_READY: dict[str, tuple[float, bool]] = {}


def _bwrap_ready(exe: str) -> bool:
    """Can bubblewrap start a sandbox here (user namespaces can be switched off)? Cached for five minutes."""
    now = time.monotonic()
    seen = _READY.get(exe)
    if seen and now - seen[0] < 300:
        return seen[1]
    try:
        ok = _PROBE_RUN([exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-all", "--die-with-parent",
                             "--", "/usr/bin/env", "true"],
                            capture_output=True, timeout=10, stdin=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    _READY[exe] = (now, ok)
    return ok


def _env() -> dict:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    if os.environ.get("GIT_CEILING_DIRECTORIES"):   # only ever narrows where git may look for a repository
        env["GIT_CEILING_DIRECTORIES"] = os.environ["GIT_CEILING_DIRECTORIES"]
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "GIT_ASKPASS": "",
        "GIT_EDITOR": "true", "GIT_CONFIG_COUNT": "0", "GIT_NO_LAZY_FETCH": "1",
    })
    return env


def _sandboxed() -> bool:
    """Linux always uses bubblewrap; other systems use the floor on the host."""
    return sys.platform.startswith("linux")


def _linked_gitdirs(repo: Path) -> Optional[list[Path]]:
    """Folders outside the project a linked worktree's `.git` file points at, or None if it is not trustworthy.

    Only a real handshake counts: the pointed-at folder must point back at this project's `.git` file.
    """
    dotgit = repo / ".git"
    if dotgit.is_dir() or not dotgit.exists():
        return []
    try:
        text = dotgit.read_text(encoding="utf-8", errors="replace").strip()
        if not text.startswith("gitdir:"):
            return None
        gitdir = Path(text[len("gitdir:"):].strip())
        gitdir = (gitdir if gitdir.is_absolute() else repo / gitdir).resolve(strict=True)
        back = Path((gitdir / "gitdir").read_text(encoding="utf-8").strip())
        if not (back.is_absolute() and back.resolve(strict=False) == dotgit.resolve()):
            return None
        common = (gitdir / "commondir").read_text(encoding="utf-8").strip()
        common_dir = (gitdir / common).resolve(strict=True)
    except (OSError, ValueError):
        return None
    return [common_dir, gitdir]


def _bwrap(binary: str, mount: Path, repo: Path, git_argv: list[str], env: dict, writable: Sequence[Path]) -> list[str]:
    exe = _find("bwrap")
    if not exe or not _bwrap_ready(exe):
        raise Unavailable("sandbox", "the Git sandbox could not start")
    extra = _linked_gitdirs(mount)
    if extra is None:
        raise Unavailable("untrusted", "the worktree link is not trusted")
    git_real = Path(binary).resolve()
    command = [exe, "--unshare-all", "--new-session", "--die-with-parent", "--cap-drop", "ALL", "--clearenv",
               "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--ro-bind", "/usr", "/usr"]
    for path in ("/bin", "/lib", "/lib64", "/sbin", "/etc/ld.so.cache"):
        command += ["--ro-bind-try", path, path]
    if not (git_real.is_relative_to("/usr") or git_real.is_relative_to("/bin")):
        command += ["--ro-bind", str(git_real.parent), str(git_real.parent)]
    write = {str(Path(p).resolve()) for p in writable}
    if write:
        # A write may only reach git folders that belong to this project (or to a folder the caller named).
        # A model-written link file must not steer it into another repository.
        for folder in extra:
            if not (folder.is_relative_to(mount) or any(folder.is_relative_to(w) for w in map(Path, write))):
                raise Unavailable("untrusted", f"the worktree link points outside the project ({folder})")
    for folder in [mount, *extra]:
        if str(folder) not in write:
            command += ["--ro-bind", str(folder), str(folder)]
    for folder in sorted(write):
        command += ["--bind", folder, folder]
    masks, masked = _mask_private(mount, write)
    command += masks
    for folder in sorted(write):       # a writable folder inside a masked one (the relay) is mounted again, last
        if any(Path(folder) == m or Path(folder).is_relative_to(m) for m in masked):
            command += ["--bind", folder, folder]
    sandbox_env = {key: value for key, value in env.items() if key.startswith("GIT_")}
    sandbox_env.update({"HOME": "/tmp", "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"})
    for key, value in sandbox_env.items():
        command += ["--setenv", key, value]
    return [*command, "--chdir", str(repo), "--", *git_argv]


def _mask_private(mount: Path, write: set) -> tuple[list[str], list[Path]]:
    """When the mounted folder holds the home folder's private places (the project IS the home folder, or
    contains them), hide them the way the terminal sandbox does: empty folders and empty credential files.
    EchoSpeak's own data folder is hidden too, as the terminal sandbox does."""
    from agent.lean.linux_sandbox import HIDDEN_DIRS, HIDDEN_FILES
    home = Path(os.path.expanduser("~")).resolve()
    args: list[str] = []
    masked: list[Path] = []
    candidates = [home / rel for rel in HIDDEN_DIRS]
    try:
        from config import DATA_DIR
        candidates.append(Path(DATA_DIR).resolve())
    except Exception:
        pass
    for path in candidates:
        if path.is_dir() and path.is_relative_to(mount) and str(path) not in write:
            args += ["--tmpfs", str(path)]
            masked.append(path)
    for rel in HIDDEN_FILES:
        path = home / rel
        if path.is_file() and path.is_relative_to(mount):
            args += ["--ro-bind", "/dev/null", str(path)]
    return args, masked


def _wrap(binary: str, mount: Path, repo: Path, git_argv: list[str], env: dict, writable: Sequence[Path]) -> list[str]:
    """The full command: bubblewrap on Linux, the plain git command elsewhere."""
    if _sandboxed():
        return _bwrap(binary, mount, repo, git_argv, env, writable)
    return git_argv


def _pre_args(blanks: Sequence[str] = ()) -> list[str]:
    return ["--no-optional-locks", *sum((["-c", item] for item in _FIXED), []), *blanks]


def _overrides(binary: str, mount: Path, repo: Path, env: dict, timeout: float) -> list[str]:
    """``-c`` arguments that blank every program setting in the repository's own config, or None to refuse."""
    inner = [binary, *_pre_args(), "-C", str(repo), "config", "--list", "-z", "--no-includes"]
    command = _wrap(binary, mount, repo, inner, env, ())
    try:
        listed = subprocess.run(command, capture_output=True, timeout=timeout, env=_host_env(env), cwd=_cwd(repo),
                                stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
    except FileNotFoundError:
        raise Unavailable("missing", "git was not found") from None
    except subprocess.TimeoutExpired:
        raise Unavailable("timeout", "reading the Git settings timed out") from None
    except (OSError, subprocess.SubprocessError):
        raise Unavailable("sandbox", "git could not start") from None
    if listed.returncode != 0 or len(listed.stdout) > _MAX_CONFIG:
        raise Unavailable("untrusted", "the Git settings could not be read safely")
    args: list[str] = []
    seen: set[str] = set()
    # `config --list -z` prints "key\nvalue" entries separated by NUL.
    for raw in listed.stdout.split(b"\0"):
        if not raw:
            continue
        key = raw.decode("utf-8", "replace").partition("\n")[0]
        if not key or _REFUSED.search(key):
            raise Unavailable("untrusted", key)
        pieces = key.split(".")
        if len(pieces) >= 3 and pieces[-1].lower() in _PROGRAM_VARIABLES.get(pieces[0].lower(), ()):
            if not _SAFE_KEY.match(key):
                raise Unavailable("untrusted", "an unusual setting name")
            if key not in seen:
                seen.add(key)
                args += ["-c", key + ("=false" if pieces[-1].lower() == "required" else "=")]
    return args


def _host_env(env: dict) -> dict:
    """What the launching process gets: on Linux bubblewrap rebuilds the child's environment itself."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin")} if _sandboxed() else env


def _cwd(repo: Path) -> Optional[str]:
    return None if _sandboxed() else str(repo)


def _mount_root(folder: Path) -> Path:
    """The folder to mount: the repository root that holds ``folder`` (never the home folder or above)."""
    home = Path(os.path.expanduser("~")).resolve()
    for candidate in [folder, *folder.parents]:
        if candidate == home or candidate in home.parents or candidate == Path(candidate.anchor):
            break
        if (candidate / ".git").exists():
            return candidate
    return folder


def plan(repo: str | os.PathLike, args: Sequence[str], timeout: float = 3.0,
         writable: Sequence[str | os.PathLike] = ()) -> tuple[list[str], dict, Optional[str]]:
    """(argv, env, cwd) for a safe ``git <args>`` run. Raises ``Unavailable`` when it cannot be made safe."""
    binary = _git_binary()
    folder = str(repo or "")
    if not binary:
        raise Unavailable("missing", "git was not found")
    if not folder or not Path(folder).is_dir():
        raise Unavailable("refused", "the folder does not exist")
    folder_path = Path(folder).resolve()
    paths = [Path(p) for p in writable]
    words = list(args)
    if not _subcommand_allowed(words, bool(paths)):
        raise Unavailable("refused", "that Git subcommand is not a permitted one")
    env = _env()
    mount = _mount_root(folder_path)
    blanks = _overrides(binary, mount, folder_path, env, timeout)
    words = _hardened(words)
    inner = [binary, *_pre_args(blanks), "-C", str(folder_path), *words]
    return _wrap(binary, mount, folder_path, inner, env, paths), _host_env(env), _cwd(folder_path)


def prepare(repo: str | os.PathLike, args: Sequence[str], timeout: float = 3.0,
            writable: Sequence[str | os.PathLike] = ()) -> Optional[tuple[list[str], dict, Optional[str]]]:
    try:
        return plan(repo, args, timeout, writable)
    except Unavailable:
        return None


def _hardened(words: list[str]) -> list[str]:
    name = words[0]
    extra = []
    if name in {"status", "diff"} and not any(w.startswith("--ignore-submodules") for w in words):
        extra.append("--ignore-submodules=all")
    if name in {"diff", "log", "show", "diff-tree", "diff-index"}:
        extra += ["--no-ext-diff", "--no-textconv"]
    return [name, *extra, *words[1:]]


def run_git(repo: str | os.PathLike, args: Sequence[str], timeout: float = 3.0,
            ) -> Optional["subprocess.CompletedProcess[str]"]:
    """Run read-only ``git <args>`` in ``repo`` with nothing in the folder able to run a program.

    Returns the finished process (check ``returncode`` yourself), or ``None`` when git information is
    unavailable: git missing, the sandbox cannot start, the folder's config is not trusted, the subcommand is
    not an allowed read, it timed out or could not start.
    """
    plan = prepare(repo, args, timeout)
    if plan is None:
        return None
    command, env, cwd = plan
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd,
                              stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                              creationflags=_CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None


# ---------------------------------------------------------------------------------------------------
# Writes (owner-confirmed add, commit, switch, push; EchoSpeak's own self-edit).
#
# Linux: add, commit, switch and reset run inside the write sandbox (``write_argv``): no network, the project
# read-write and nothing else writable, empty home, secret folders masked. The owner's name and email come from
# his global config, read on the host, and the project's config must pass the same refusal as a read. A push
# (``relay_push``) never lets anything the sandbox could write be read by host git as a repository: the sandbox
# only produces ONE file, a git bundle, in a folder that is its only writable place; after the sandbox is gone
# the host checks that it is one regular file, creates a NEW bare repository the sandbox never saw, fetches the
# bundle into it, checks the commit is the one the owner reviewed, and pushes THAT repository to the reviewed
# URL (https or ssh only).
#
# Elsewhere (and for anything the sandbox cannot do) there is a deny-list floor: the repository's own config
# is read first (never includes) and refused if it names anything that can run a program or steer a network
# call, and hooks, fsmonitor, filters and the ext:: transport are switched off on the command line.
# Known limit of the floor (TODO #455): a background process could change the config between check and run.
# ---------------------------------------------------------------------------------------------------
_HOST_WRITE_REFUSED = re.compile(
    r"^core\.(sshcommand|gitproxy|hookspath|fsmonitor|worktree|askpass|editor|pager)$"
    r"|^protocol\.(.*\.)?allow$|^credential\.(.*\.)?helper$|^gpg\.(.*\.)?program$|^gpg\.ssh\.defaultkeycommand$"
    r"|\.pushurl$|^url\..*\.(insteadof|pushinsteadof)$|^push\.recursesubmodules$|^submodule\.recurse$"
    r"|^http\.(.*\.)?(proxy|sslverify|sslcainfo|proxyauthmethod)$|^remote\..*\.proxy$|^core\.alternaterefscommand$"
    r"|^core\.alternaterefsprefixes$", re.I)
_HOST_WRITE_COMMANDS = {"add", "commit", "push", "switch", "reset"}
_HOST_FLAGS = ("core.hooksPath=/dev/null", "protocol.ext.allow=never", "core.fsmonitor=false",
               "core.untrackedCache=false", "transfer.bundleURI=false")
# For the host process that talks to the reviewed remote: no project-chosen proxy, TLS checked, no local transport.
_NETWORK_FLAGS = ("http.proxy=", "http.sslVerify=true", "protocol.file.allow=never", "protocol.ext.allow=never",
                  "core.hooksPath=/dev/null", "core.fsmonitor=false")


def host_write_argv(repo: str | os.PathLike, args: Sequence[str]) -> list[str]:
    """The argv for an owner-confirmed git write on the host, or ``Unavailable`` naming the setting to remove."""
    binary = _git_binary()
    if not binary:
        raise Unavailable("missing", "git was not found")
    folder = Path(str(repo)).resolve()
    words = list(args)
    if not words or words[0] not in _HOST_WRITE_COMMANDS or any(w.startswith("--output") for w in words[1:]):
        raise Unavailable("refused", "that Git command is not one Echo runs for you")
    env = _env()
    inner = [binary, "--no-optional-locks", "-C", str(folder), "config", "--local", "--list", "-z", "--no-includes"]
    try:
        listed = subprocess.run(inner, capture_output=True, timeout=10, env=env, cwd=str(folder),
                                stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
    except FileNotFoundError:
        raise Unavailable("missing", "git was not found") from None
    except subprocess.TimeoutExpired:
        raise Unavailable("timeout", "reading the Git settings timed out") from None
    except (OSError, subprocess.SubprocessError):
        raise Unavailable("sandbox", "git could not start") from None
    if listed.returncode != 0 or len(listed.stdout) > _MAX_CONFIG:
        raise Unavailable("untrusted", "the repository's Git settings could not be read")
    blanks: list[str] = []
    for raw in listed.stdout.split(b"\0"):
        if not raw:
            continue
        key = raw.decode("utf-8", "replace").partition("\n")[0]
        if _REFUSED.search(key) or _HOST_WRITE_REFUSED.search(key):
            raise Unavailable("untrusted", key)
        pieces = key.split(".")
        if len(pieces) >= 3 and pieces[-1].lower() in _PROGRAM_VARIABLES.get(pieces[0].lower(), ()):
            if not _SAFE_KEY.match(key):
                raise Unavailable("untrusted", key)
            blanks += ["-c", key + ("=false" if pieces[-1].lower() == "required" else "=")]
    flags = sum((["-c", item] for item in _HOST_FLAGS), [])
    if words[0] == "push":
        flags += sum((["-c", item] for item in _NETWORK_FLAGS), [])
        words = ["push", "--no-recurse-submodules", *words[1:]]
    elif words[0] == "switch":
        words = ["switch", "--no-recurse-submodules", *words[1:]]
    return [binary, "--no-optional-locks", *flags, *blanks, "-C", str(folder), *words]


def host_write_env() -> dict:
    """Environment for a host write: the owner's own (credentials, global config) plus no lazy fetch."""
    env = dict(os.environ)
    env["GIT_NO_LAZY_FETCH"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    for key in ("GIT_EXTERNAL_DIFF", "GIT_SSH_COMMAND", "GIT_SSH", "GIT_PROXY_COMMAND", "GIT_ASKPASS_OVERRIDE"):
        env.pop(key, None)
    return env


def describe(exc: "Unavailable") -> str:
    """A sentence the owner can act on."""
    if exc.kind == "untrusted":
        return (f"Git was not run: this project's own Git settings include \"{exc}\", which can run a program or "
                "redirect a network call. Remove that setting from the project's .git/config (or the file it "
                "includes) and try again.")
    if exc.kind == "missing":
        return "Git was not found. Install Git and reopen EchoSpeak."
    if exc.kind == "refused":
        return "Git was not run: that command is not one Echo runs for you."
    return f"Git was not run: {exc}."


_SANDBOX_WRITES = {"add", "commit", "switch", "reset"}


def _owner_identity() -> list[str]:
    """``-c user.name/email`` from the owner's GLOBAL git config (the sandbox cannot see it). Never the project's."""
    binary = _git_binary()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    out: list[str] = []
    for key in ("user.name", "user.email"):
        try:
            done = subprocess.run([binary, "config", "--global", "--get", key], capture_output=True, text=True,
                                  timeout=5, env=env, stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            continue
        value = done.stdout.strip() if done.returncode == 0 else ""
        if value:
            out += ["-c", f"{key}={value}"]
    return out


def sandbox_write_argv(repo: str | os.PathLike, args: Sequence[str]) -> list[str]:
    """argv that runs add/commit/switch/reset inside bubblewrap with the project (only) writable."""
    binary = _git_binary()
    if not binary:
        raise Unavailable("missing", "git was not found")
    folder = Path(str(repo)).resolve()
    if not folder.is_dir():
        raise Unavailable("refused", "the folder does not exist")
    words = list(args)
    if not words or words[0] not in _SANDBOX_WRITES or any(w.startswith("--output") for w in words[1:]):
        raise Unavailable("refused", "that Git command is not one Echo runs for you")
    if words[0] == "switch":
        words = ["switch", "--no-recurse-submodules", *words[1:]]
    mount = _mount_root(folder)
    # A hook, include, fsmonitor ... in the project's own config is refused before the owner's commit runs, not run
    # inside it. (File hooks are off anyway: core.hooksPath=/dev/null is on the command line.)
    blanks = _overrides(binary, mount, folder, _env(), 10)      # also blanks every filter command by name
    inner = [binary, "--no-optional-locks", *sum((["-c", item] for item in _FIXED), []), *blanks, *_owner_identity(),
             "-C", str(folder), *words]
    return _bwrap(binary, mount, folder, inner, _env(), [mount])


def write_argv(repo: str | os.PathLike, args: Sequence[str]) -> list[str]:
    """The argv for a git write: the write sandbox on Linux, the deny-list floor elsewhere."""
    if _sandboxed():
        return sandbox_write_argv(repo, args)
    return host_write_argv(repo, args)


_REVIEWED_URL = re.compile(r"^(https://[A-Za-z0-9.\-]+(:\d+)?/[A-Za-z0-9._~/\-]+|ssh://[A-Za-z0-9._\-]+@[A-Za-z0-9.\-]+(:\d+)?/[A-Za-z0-9._~/\-]+"
                           r"|[A-Za-z0-9._\-]+@[A-Za-z0-9.\-]+:[A-Za-z0-9._~/\-]+)$")
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,100}$")


def _push_env() -> dict:
    drop = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
            "GIT_CONFIG_PARAMETERS", "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_EXEC_PATH", "GIT_NAMESPACE",
            "GIT_EXTERNAL_DIFF", "GIT_CONFIG_COUNT"}
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in drop and not k.upper().startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"})
    return env


_BUNDLE_CAP = 2 * 1024 ** 3
_BUNDLE_NAME = "push.bundle"


def _relay_root() -> Path:
    """Where relay folders live: inside EchoSpeak's data folder, which the terminal sandbox hides, on disk."""
    from config import DATA_DIR
    return Path(DATA_DIR) / "git-relay"


def _trusted_dir(path: Path, private: bool) -> None:
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise Unavailable("untrusted", f"{path} is not a folder of yours")
    mode = stat.S_IMODE(info.st_mode)
    if (private and mode != 0o700) or (not private and mode & 0o022):
        raise Unavailable("untrusted", f"{path} has unsafe permissions")


def _scratch_folder(prefix: str) -> Path:
    """A fresh folder on disk (not tmpfs) under the relay root. Every level is checked: a real folder (no
    symlink), owned by the user, private (0700) for the ones we make."""
    base = _relay_root()
    _trusted_dir(base.parent, private=False)
    try:
        os.mkdir(base, 0o700)
    except FileExistsError:
        pass
    _trusted_dir(base, private=True)
    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))
    _trusted_dir(folder, private=True)
    return folder.resolve()


def _limit_file_size():
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (_BUNDLE_CAP, _BUNDLE_CAP))


def _checked_bundle(out: Path) -> Path:
    """The one file the sandbox may leave: a regular, unlinked, not-too-big bundle. Anything else is refused."""
    names = sorted(entry.name for entry in out.iterdir())
    if names != [_BUNDLE_NAME]:
        raise Unavailable("untrusted", "the sandbox left more than the bundle")
    bundle = out / _BUNDLE_NAME
    info = os.lstat(bundle)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Unavailable("untrusted", "the bundle is not a plain file")
    if info.st_size > _BUNDLE_CAP or info.st_size == 0:
        raise Unavailable("untrusted", "the bundle is empty or over 2 GB")
    return bundle


def relay_push(repo: str | os.PathLike, url: str, branch: str, timeout: float = 40.0, expected_head: str = "") -> str:
    """Push ``HEAD`` of ``repo`` to the reviewed ``url`` as ``branch``; return git's output.

    Linux: (1) the project's config passes the read refusal; (2) in the sandbox, ``git bundle create`` writes one
    file into a fresh folder that is the only writable place; (3) once the sandbox is gone, a NEW bare repository
    is created, the bundle is fetched into it and its commit must equal ``expected_head``; (4) the host pushes that
    repository to the reviewed address. Nothing the sandbox could write is ever read as a repository.
    Elsewhere: the deny-list floor with an explicit address and refspec.
    Raises ``Unavailable`` (setting named) or ``ValueError`` (git said no).
    """
    binary = _git_binary()
    if not binary:
        raise Unavailable("missing", "git was not found")
    if not _REVIEWED_URL.match(url or "") or url.lower().startswith(("file", "ext")):
        raise Unavailable("refused", f"the push address {url!r} is not an https or ssh address")
    if not _BRANCH.match(branch or "") or ".." in branch or branch.endswith("/"):
        raise Unavailable("refused", "the branch name is not valid")
    folder = Path(str(repo)).resolve()
    if not _sandboxed():
        argv = host_write_argv(folder, ["push", "--", url, f"HEAD:refs/heads/{branch}"])
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=host_write_env(),
                              cwd=str(folder), stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
        return _push_result(done)
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", expected_head or ""):
        raise Unavailable("refused", "the reviewed commit is not known")
    mount = _mount_root(folder)
    env = _env()
    _overrides(binary, mount, folder, env, 10)      # step 1: the project's own config must be clean
    out = _scratch_folder("relay-out-")
    fresh = None
    try:
        # step 2: the sandbox writes ONE file; the project is read-only, there is no network
        inner = [binary, "--no-optional-locks", *sum((["-c", item] for item in _FIXED), []), "-C", str(folder),
                 "bundle", "create", f"{out}/{_BUNDLE_NAME}", "HEAD"]
        command = _bwrap(binary, mount, folder, inner, env, [out])
        step = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=_host_env(env),
                              stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW, preexec_fn=_limit_file_size)
        if step.returncode:
            raise ValueError((step.stderr or step.stdout or "Preparing the push failed").strip()[:500])
        bundle = _checked_bundle(out)
        # step 3: a new repository the sandbox never saw
        fresh = _scratch_folder("relay-host-")
        init = subprocess.run([binary, "init", "--bare", "-q", "--template=", str(fresh)], capture_output=True,
                              text=True, timeout=10, env=env, stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
        if init.returncode:
            raise Unavailable("sandbox", "could not create the relay repository")
        base = [binary, "--git-dir", str(fresh), "-c", "core.hooksPath=/dev/null", "-c", "protocol.ext.allow=never",
                "-c", "core.fsmonitor=false", "-c", "transfer.fsckObjects=true"]
        bundle_env = {**env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        verify = subprocess.run([*base, "bundle", "verify", str(bundle)], capture_output=True, text=True,
                                timeout=timeout, env=bundle_env, cwd=str(fresh), stdin=subprocess.DEVNULL,
                                creationflags=_CREATE_NO_WINDOW)
        fetch = subprocess.run([*base, "fetch", "--no-tags", "--no-recurse-submodules", "--quiet", "--", str(bundle),
                                f"HEAD:refs/heads/{branch}"], capture_output=True, text=True, timeout=timeout,
                               env=bundle_env, cwd=str(fresh), stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
        if verify.returncode or fetch.returncode:
            raise ValueError(((fetch.stderr or verify.stderr) or "The prepared push did not verify").strip()[:500])
        tip = subprocess.run([*base, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}"], capture_output=True,
                             text=True, timeout=10, env=bundle_env, cwd=str(fresh), stdin=subprocess.DEVNULL,
                             creationflags=_CREATE_NO_WINDOW).stdout.strip()
        if tip != expected_head:
            raise Unavailable("untrusted", "the commit to push is not the one you reviewed")
        # step 4: push the fresh repository, exactly the reviewed address and refspec
        argv = [binary, "--git-dir", str(fresh), *sum((["-c", item] for item in _NETWORK_FLAGS), []),
                "push", "--no-recurse-submodules", "--", url, f"refs/heads/{branch}:refs/heads/{branch}"]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=_push_env(),
                              cwd=str(fresh), stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
        return _push_result(done)
    finally:
        shutil.rmtree(out, ignore_errors=True)
        if fresh is not None:
            shutil.rmtree(fresh, ignore_errors=True)


def _push_result(done: "subprocess.CompletedProcess[str]") -> str:
    text = ((done.stdout or "") + (done.stderr or "")).strip()
    if done.returncode:
        raise ValueError(text[:500] or "Push failed")
    return text
