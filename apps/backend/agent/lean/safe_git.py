"""Run git on a folder the model can write to, without letting that folder run a program.

The backend runs on the host, with network and the whole home folder. A project folder is
writable from inside the sandbox, so anything git reads from it (``.git/config``,
``.gitattributes``, hooks) is untrusted. Git can run programs from that data: filters
(``filter.<name>.clean/smudge/process``), ``core.fsmonitor``, hooks, ``diff.external`` and
``diff.<name>.textconv/command``, and any ``[include]`` pulls in yet another config file.

``run_git`` is the one way the backend runs git on such a folder:

- the environment is rebuilt: no system or global config, no ``GIT_*`` variables from outside;
- code-running settings are overridden on the command line (which beats every config file);
- the repository's own config is read first *without following includes*. Any include, or a
  setting we cannot override safely, means git is not run at all and the caller gets ``None``;
- stdin is closed and there is a timeout.

``None`` always means "no git information"; callers must treat it like "not a repository".
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Sequence

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Fixed overrides. Command-line values beat repository, global and system config.
_FIXED = (
    "core.fsmonitor=false", "core.hooksPath=/dev/null", "core.untrackedCache=false",
    "core.pager=cat", "core.editor=", "core.sshCommand=", "core.gitProxy=", "core.askPass=",
    "diff.external=", "credential.helper=", "protocol.ext.allow=never",
    "status.submoduleSummary=false", "transfer.bundleURI=false",
)

# Config variables that name a program. Found in the repository's own config they are blanked.
_PROGRAM_VARIABLES = {
    "filter": {"clean", "smudge", "process"},
    "diff": {"command", "textconv"},
    "merge": {"driver", "recursivedriver"},
    "difftool": {"cmd"},
    "mergetool": {"cmd"},
    "remote": {"vcs", "uploadpack", "receivepack"},
    "gpg": {"program"},
    "credential": {"helper"},
}
# An include pulls in a file we did not read, so nothing after it can be trusted: refuse.
_REFUSED = re.compile(r"^(include|includeif)\b", re.I)
_SAFE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.@_/+:\-]*$")
_MAX_CONFIG = 256_000


def _git_binary() -> Optional[str]:
    return shutil.which("git")


def _env() -> dict:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "GIT_ASKPASS": "",
        "GIT_EDITOR": "true", "GIT_CONFIG_COUNT": "0",
    })
    env.pop("GIT_EXTERNAL_DIFF", None)
    return env


def _overrides(binary: str, repo: str, env: dict, timeout: float) -> Optional[list[str]]:
    """``-c`` arguments that blank every program setting in the repository's own config, or None to refuse."""
    base = [binary, *sum((["-c", item] for item in _FIXED), []), "-C", repo]
    try:
        listed = subprocess.run([*base, "config", "--list", "-z", "--no-includes"],
                                capture_output=True, timeout=timeout, env=env, cwd=repo,
                                stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    if listed.returncode != 0 or len(listed.stdout) > _MAX_CONFIG:
        return None
    args: list[str] = []
    seen: set[str] = set()
    # `config --list -z` prints "key\nvalue" entries separated by NUL.
    for raw in listed.stdout.split(b"\0"):
        if not raw:
            continue
        key = raw.decode("utf-8", "replace").partition("\n")[0]
        if not key or _REFUSED.search(key):
            return None
        pieces = key.split(".")
        if len(pieces) >= 3 and pieces[-1].lower() in _PROGRAM_VARIABLES.get(pieces[0].lower(), ()):
            if not _SAFE_KEY.match(key):
                return None
            if key not in seen:
                seen.add(key)
                args += ["-c", key + "="]
    return args


def run_git(repo: str | os.PathLike, args: Sequence[str], timeout: float = 3.0,
            ) -> Optional["subprocess.CompletedProcess[str]"]:
    """Run ``git <args>`` in ``repo`` with nothing in the folder able to run a program.

    Returns the finished process (check ``returncode`` yourself), or ``None`` when git is missing, the
    folder is not safe to ask, it timed out or could not start.
    """
    binary = _git_binary()
    folder = str(repo or "")
    if not binary or not folder or not Path(folder).is_dir():
        return None
    env = _env()
    blanks = _overrides(binary, folder, env, timeout)
    if blanks is None:
        return None
    command = [binary, "--no-optional-locks", *sum((["-c", item] for item in _FIXED), []), *blanks, "-C", folder]
    words = list(args)
    if words and words[0] in {"status", "diff"} and not any(word.startswith("--ignore-submodules") for word in words):
        words.insert(1, "--ignore-submodules=all")
    try:
        return subprocess.run([*command, *words], capture_output=True, text=True, timeout=timeout, env=env,
                              cwd=folder, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                              creationflags=_CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
