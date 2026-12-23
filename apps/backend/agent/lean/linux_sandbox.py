"""Linux sandbox for terminal commands: bubblewrap (bwrap). No daemon, no root, runs as you.

Docker was the sandbox on Windows. On Linux it needs the ``docker`` group (root-equivalent:
anyone in it can mount the whole disk into a container) and its root container writes files
into the project as root. bwrap uses unprivileged user namespaces instead, the way Claude
Code and Codex sandbox commands on Linux, and the project keeps its real paths.

What a sandboxed command gets (each point checked on the owner's machine; see
docs/research/provider-and-isolation.md):

- Files: the whole system is read-only. Only the session's workspace folders, a private
  /tmp and the package caches (~/.cache, ~/.npm) are writable.
- Credentials: credential folders and files in your home (ssh, gpg, cloud CLIs, keyrings,
  browser profiles) and EchoSpeak's own data folder are hidden.
- Services on this PC: /run is empty in there, because a read-only mount doesn't stop a command from
  connecting to a socket file (D-Bus, Docker, virtual machines, ssh-agent, keyring, Wayland). Only the
  name server file, USB drives and NixOS's programs are put back (``RUN_KEEP``).
- Network: none unless the command asked and was allowed. A chat's commands share one network of
  their own with only a loopback device (``network_holder``), so a dev server one command starts
  answers on 127.0.0.1 to the next one. That network has no route to this PC's ports or the internet.
- Processes: its own PID namespace (it can't see or signal your programs), a new session
  (no typing into your terminal), no new privileges (sudo and setuid don't work) and no
  capabilities.

What it doesn't do: a service that keeps its socket file outside /run and /tmp can still be reached, and
with ``network`` so can one on an abstract socket; other files in your home stay readable (as in Claude
Code's and Codex's defaults), it's no defense against kernel bugs, and commands you approve to run outside
it aren't confined. When the sandbox can't start, commands are refused or ask; they never silently run
unconfined.
"""

from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable, Mapping, Optional

# Home-relative folders that hold credentials or another program's private state.
HIDDEN_DIRS = (
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".config/gcloud", ".config/gh", ".config/hub",
    ".local/share/keyrings", ".password-store", ".mozilla", ".config/chromium", ".config/google-chrome",
    ".config/BraveSoftware", ".config/Code/User/globalStorage", ".claude", ".codex", ".config/echospeak",
    ".local/share/ai.echospeak.desktop", ".config/rclone", ".terraform.d", ".vault-token.d",
)
# Home-relative credential files (replaced by an empty file).
HIDDEN_FILES = (".netrc", ".git-credentials", ".pgpass", ".pypirc", ".npmrc", ".vault-token", ".claude.json")
# The hidden folders whose own entries are credentials: a link in one leads to a credential kept somewhere else.
CREDENTIAL_DIRS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".config/gcloud", ".config/gh", ".config/hub",
                   ".local/share/keyrings", ".password-store", ".config/rclone", ".vault-token.d")
# Files in those folders that hold no credential. Emptying one that is kept in a dotfiles project breaks git there.
_NO_CREDENTIAL = frozenset({"config", "known_hosts", "known_hosts.old", "authorized_keys", "allowed_signers"})
# Package caches: writable so installs and builds work. Nothing here runs by itself.
CACHE_DIRS = (".cache", ".npm")
# Variables that point a command at a socket outside the sandbox.
_SOCKET_VARS = ("DBUS_SESSION_BUS_ADDRESS", "SSH_AUTH_SOCK", "GPG_AGENT_INFO", "WAYLAND_DISPLAY", "DISPLAY",
                "XDG_RUNTIME_DIR", "DOCKER_HOST")

# Where services keep their sockets, and what a command needs from there: USB drives, and on NixOS every program.
RUN_DIR = Path("/run")
RUN_KEEP = ("media", "current-system", "opengl-driver", "opengl-driver-32")
RESOLV_CONF = Path("/etc/resolv.conf")

_CHECK: dict[str, object] = {"at": 0.0, "ok": False, "detail": "not checked"}


def bwrap_path() -> Optional[str]:
    return shutil.which("bwrap") if os.name == "posix" else None


def available(max_age: float = 300.0) -> tuple[bool, str]:
    """Can bwrap start a sandbox here? Distros can turn off unprivileged user namespaces
    (Ubuntu's AppArmor rule, a sysctl), so it is tried, not assumed. Cached."""
    now = time.monotonic()
    if now - float(_CHECK["at"]) <= max_age and _CHECK["at"]:
        return bool(_CHECK["ok"]), str(_CHECK["detail"])
    exe = bwrap_path()
    if not exe:
        ok, detail = False, "bubblewrap (bwrap) isn't installed"
    else:
        try:
            proc = subprocess.run([exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                                   "--unshare-pid", "--unshare-net", "--die-with-parent", "--", "true"],
                                  capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
            ok = proc.returncode == 0
            detail = "ready" if ok else f"bwrap can't create a sandbox here: {(proc.stderr or '').strip()[-300:]}"
        except (OSError, subprocess.TimeoutExpired) as exc:
            ok, detail = False, f"bwrap failed to start: {exc}"
    _CHECK.update(at=now, ok=ok, detail=detail)
    return ok, detail


def _existing(paths: Iterable[Path]) -> list[Path]:
    out: list[Path] = []
    for path in paths:
        try:
            if path.exists() and not path.is_symlink():
                out.append(path)
        except OSError:
            continue
    return out


def _linked(home: Path) -> list[Path]:
    """Where credentials reached through a link really are (a dotfile manager keeps ~/.ssh in its own folder). The
    link can't be mounted over, and the files would stay readable at their real place. Never the home folder itself
    or a folder that contains it."""
    out: list[Path] = []
    for rel in (*HIDDEN_DIRS, *HIDDEN_FILES):
        try:
            target = (home / rel).resolve()
        except (OSError, RuntimeError):  # a link to itself
            continue
        if target != home / rel and not _inside(home, target) and target not in out:
            out.append(target)
    for rel in CREDENTIAL_DIRS:
        try:
            folder = (home / rel).resolve()
        except (OSError, RuntimeError):
            continue
        if not _inside(home, folder):  # a link to the home folder or above: not a credential folder
            out += [target for target in _linked_files(folder) if target not in out]
    return out


def _holds_no_credential(path: Path) -> bool:
    folder = path.parent.name
    return (folder == ".ssh" and (path.name in _NO_CREDENTIAL or path.suffix == ".pub")
            or folder == "gh" and path.name == "config.yml")


def _linked_files(folder: Path) -> list[Path]:
    """The files that links inside a credential folder lead to: `~/.aws/credentials` kept in a dotfiles folder. Only the
    user's own files that aren't programs, so a link to an installed tool hides nothing."""
    found: list[Path] = []
    seen = 0
    for current, _dirs, names in os.walk(folder):
        for name in names:
            seen += 1
            if seen > 5000:  # this runs before every command
                return found
            path = Path(current, name)
            if not path.is_symlink() or _holds_no_credential(path):
                continue
            try:
                target = path.resolve()
                info = target.stat()
            except (OSError, RuntimeError):
                continue
            if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o111 and not _inside(
                    target, folder):
                found.append(target)
    return found


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _hidden_run() -> list[str]:
    """An empty /run with the few things commands need put back, read-only."""
    args = ["--tmpfs", str(RUN_DIR)]
    for name in RUN_KEEP:
        args += ["--ro-bind-try", str(RUN_DIR / name), str(RUN_DIR / name)]
    # /etc/resolv.conf is usually a link into /run (systemd-resolved, NetworkManager). The file alone is put back, at
    # the place where the link enters /run: the folder beside it holds the resolver's own socket.
    try:
        real, link = RESOLV_CONF.resolve(strict=True), RESOLV_CONF
        for _ in range(16):
            link = link.parent.resolve() / link.name
            if _inside(link, RUN_DIR):
                return [*args, "--ro-bind-try", str(real), str(link)]
            if not link.is_symlink():
                break
            link = link.parent / os.readlink(link)
    except (OSError, RuntimeError):
        pass  # no name server file: nothing to put back
    return args


def network_holder(info_fd: int) -> list[str]:
    """A process that only holds a loopback-only network (and the user namespace that owns it) for a chat.

    Commands join it through namespace files opened once from it (``wrap(..., netns=(user_fd, net_fd))``).
    bwrap writes the holder's pid and network namespace to ``info_fd``. No ``--die-with-parent``: that ties
    bwrap to the thread that started it, and a tool call's pool thread ends with its batch. Instead it waits on
    its stdin, a pipe whose only write end the backend keeps: it ends when the terminal closes that pipe, or
    when the backend dies (crash included) and the kernel closes it."""
    return [bwrap_path() or "bwrap", "--unshare-user", "--unshare-net", "--ro-bind", "/", "/", "--dev", "/dev",
            "--proc", "/proc", "--info-fd", str(info_fd), "--", "sh", "-c", "read -r _; exit 0"]


_CLOSER = "import os, sys\nfor fd in sys.argv[1:3]: os.close(int(fd))\nos.execvp(sys.argv[3], sys.argv[3:])"


def _fd_closer() -> list[str]:
    """The command that closes two descriptors (its first two arguments) and then runs the rest.

    From source, the backend's Python does it. The packaged backend is a PyInstaller program that can't run
    ``python -c``, so it does it behind its own ``--sandbox-close-fds`` flag (apps/desktop/backend/echospeak_backend.py),
    the way it already runs ``--workbench-shell``."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--sandbox-close-fds"]
    return [sys.executable, "-I", "-S", "-c", _CLOSER]


def wrap(argv: list[str], *, cwd: Path, writable: Iterable[Path], network: bool = False,
         hidden: Iterable[Path] = (), home: Optional[Path] = None,
         netns: Optional[tuple[int, int]] = None) -> list[str]:
    """The bwrap command line that runs ``argv`` confined as described in the module docstring.

    Order matters, because bwrap applies mounts in order:
    1. the read-only system, with /tmp and /run emptied;
    2. the writable folders;
    3. the hidden ones, so a workspace set to your home folder still can't read ~/.ssh;
    4. workspaces that lie inside a hidden folder are mounted again, so they stay usable
       (EchoSpeak's own data folder holds the projects in tests).

    Without ``network``, the command gets a network of its own, or with ``netns`` it joins the chat's
    shared loopback-only network: open descriptors of a ``network_holder``'s network namespace and the user
    namespace that owns it, passed to the child under the same numbers. Descriptors, not a pid, so a reused
    pid can't redirect it. In that user namespace you are uid 0, so the sandbox maps your own uid back.
    """
    exe = bwrap_path() or "bwrap"
    home = (home or Path.home()).resolve()
    roots = _existing(Path(p).resolve() for p in writable if str(p))
    # The whole computer as the workspace is mounted first: mounted later, it would bring back /run, /tmp and /proc.
    whole = "--bind" if Path("/") in roots else "--ro-bind"
    roots = [root for root in roots if root != Path("/")]
    args = [exe, whole, "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", *_hidden_run()]
    for path in _existing(home / rel for rel in CACHE_DIRS):
        args += ["--bind", str(path), str(path)]
    for root in roots:
        args += ["--bind", str(root), str(root)]
    hide_dirs = [home / rel for rel in HIDDEN_DIRS] + [Path(p).resolve() for p in hidden if str(p)]
    # At their real place: not every bubblewrap can mount below a linked folder (~/.config kept somewhere else).
    masked = [path.resolve() for path in _existing(hide_dirs) if path.is_dir()]
    for path in masked:
        args += ["--tmpfs", str(path)]
    for path in _existing(home / rel for rel in HIDDEN_FILES):
        if path.is_file():
            args += ["--ro-bind", "/dev/null", str(path.resolve())]
    for path in _existing(_linked(home)):  # what you can't read, the sandbox can't either
        if path.is_dir():
            masked.append(path)
            args += ["--tmpfs", str(path)]
        elif path.is_file():
            args += ["--ro-bind", "/dev/null", str(path)]
    for root in roots:
        if any(_inside(root, path) for path in masked):
            args += ["--bind", str(root), str(root)]
    args += ["--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try"]
    if not network and not netns:
        args.append("--unshare-net")
    if netns and not network:
        args += ["--unshare-user", "--uid", str(os.getuid()), "--gid", str(os.getgid())]
    args += ["--new-session", "--die-with-parent", "--cap-drop", "ALL", "--chdir", str(cwd), "--", *argv]
    if netns and not network:
        user_fd, net_fd = (int(fd) for fd in netns)
        # nsenter needs the two descriptors; the sandboxed command must not inherit them, so they are closed before
        # bwrap runs (security review of #414). Not with `exec 41>&-` in sh: POSIX sh only redirects descriptors
        # 0-9, and dash (Ubuntu's sh) runs "41" as a command instead (#426). The backend's own program closes them.
        closer = " ".join(shlex.quote(part) for part in _fd_closer())
        script = f'exec {closer} {user_fd} {net_fd} "$@"'
        args = [shutil.which("nsenter") or "nsenter", f"--user=/proc/self/fd/{user_fd}",
                f"--net=/proc/self/fd/{net_fd}", "--preserve-credentials", "/bin/sh", "-c", script, "sh", *args]
    return args


def sandbox_env(env: Mapping[str, str]) -> dict[str, str]:
    """The child environment without pointers to sockets the sandbox hides."""
    return {key: value for key, value in env.items() if key not in _SOCKET_VARS}

def python_fixture(root: Path, python_args: list[str], *, timeout: float) -> subprocess.CompletedProcess[str]:
    """Run an evaluation fixture with a disposable filesystem and no network."""
    supported, detail = available()
    if not supported:
        raise RuntimeError(f"Independent fixture execution unavailable: {detail}")

    # The backend venv and its base interpreter can live outside the system library directories.
    # Bind those exact trusted directories without mounting their parent directories.
    prefix = Path(sys.prefix).resolve()
    executable = prefix / "bin" / Path(sys.executable).name
    base_prefix = Path(sys.base_prefix).resolve()
    interpreters = {prefix, base_prefix}
    base_alias = Path(sys._base_executable).parent.parent
    if Path("/") in interpreters:
        raise RuntimeError("Independent fixture execution requires an isolated Python installation")
    command = [bwrap_path() or "bwrap", "--unshare-all", "--new-session", "--die-with-parent",
               "--cap-drop", "ALL", "--clearenv", "--dev", "/dev", "--proc", "/proc",
               "--tmpfs", "/tmp", "--ro-bind", "/usr", "/usr"]
    # /etc/alternatives: on Debian and Ubuntu, /usr/bin/awk and other commands are links through it; without it
    # they are dead links in here (issue #426). It holds only links, read-only.
    for path in ("/bin", "/lib", "/lib64", "/etc/ld.so.cache", "/etc/alternatives"):
        command.extend(("--ro-bind-try", path, path))
    for directory in sorted(interpreters):
        if not directory.is_relative_to("/usr"):
            command.extend(("--ro-bind", str(directory), str(directory)))
    if base_alias != base_prefix and base_alias.resolve() == base_prefix:
        command.extend(("--ro-bind", str(base_prefix), str(base_alias)))
    command.extend(("--bind", str(root), "/fixture", "--chdir", "/fixture",
                    "--setenv", "HOME", "/fixture", "--setenv", "PATH", "/usr/bin:/bin",
                    "--setenv", "PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1",
                    "--", str(executable), *python_args))
    proc = subprocess.run(command, env={}, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, errors="replace", timeout=timeout)
    if proc.returncode and proc.stderr.startswith("bwrap:"):
        raise RuntimeError(f"Independent fixture sandbox failed: {proc.stderr.splitlines()[0]}")
    return proc
