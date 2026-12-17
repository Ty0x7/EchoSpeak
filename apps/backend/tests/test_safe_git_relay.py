"""Writes in the Linux sandbox, and a push through a clean relay repository.

Every case plants a program (or a network detour) in the project, then asserts it never ran and that the push
never reached anything the project chose. A remote is simulated without a network: the owner's global config
rewrites the reviewed https address to a local bare repository (the host step's `protocol.file.allow=never` is
relaxed for that one test only)."""

import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

from agent import workbench as wb
from agent.lean import safe_git

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
URL = "https://github.com/example/project.git"


@pytest.fixture(params=["sandbox", "floor"], autouse=True)
def route(request, monkeypatch):
    if request.param == "floor":
        monkeypatch.setattr(safe_git, "_sandboxed", lambda: False)
    elif not safe_git._sandboxed() or not safe_git._bwrap_ready(safe_git._find("bwrap") or ""):
        pytest.skip("bubblewrap is not available here")
    return request.param


def g(folder, *args, check=True, env=None):
    base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(folder), *args],
                          check=check, capture_output=True, text=True, env=env or base).stdout.strip()


@pytest.fixture
def home(tmp_path, monkeypatch):
    fake = tmp_path / "home"
    fake.mkdir()
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake / ".config"))
    (fake / ".gitconfig").write_text("[user]\n\tname = Owner Name\n\temail = owner@example.test\n", encoding="utf-8")
    return fake


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """EchoSpeak's data folder for the test (the terminal sandbox hides it; relay folders live inside it)."""
    import config as config_module
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    monkeypatch.setattr(config_module, "DATA_DIR", folder)
    return folder


@pytest.fixture
def repo(tmp_path, home):
    folder = tmp_path / "project"
    folder.mkdir()
    g(folder, "init", "-q", "-b", "main")
    (folder / "a.txt").write_text("one\n", encoding="utf-8")
    g(folder, "add", ".")
    g(folder, "commit", "-qm", "start")
    g(folder, "remote", "add", "origin", URL)
    return folder


def program(tmp_path, name="planted.sh", code="exit 1"):
    marker = tmp_path / f"marker-{name}"
    script = tmp_path / "scripts" / name
    script.parent.mkdir(exist_ok=True)
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n{code}\n", encoding="utf-8")
    script.chmod(0o755)
    return script, marker


def append(repo, text):
    with open(repo / ".git" / "config", "a", encoding="utf-8") as handle:
        handle.write(text)


def head(repo):
    return g(repo, "rev-parse", "HEAD")


def attempt_push(repo, branch="main"):
    try:
        return safe_git.relay_push(repo, URL, branch, timeout=20, expected_head=head(repo))
    except (safe_git.Unavailable, ValueError) as exc:
        return exc


def bare_with_hook(tmp_path, repo, script, where="pushbare.git"):
    bare = repo / where
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, capture_output=True)
    hook = bare / "hooks" / "pre-receive"
    hook.write_text(f"#!/bin/sh\ntouch '{tmp_path / 'marker-planted.sh'}'\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    return bare


# ---- the reviewer's push vectors ----

def test_pushurl_to_a_bare_repo_in_the_project(repo, tmp_path):
    script, marker = program(tmp_path)
    bare = bare_with_hook(tmp_path, repo, script)
    append(repo, f"[remote \"origin\"]\n\tpushurl = {bare}\n")
    attempt_push(repo)
    assert not marker.exists()


def test_push_insteadof_to_a_bare_repo_in_the_project(repo, tmp_path):
    script, marker = program(tmp_path)
    bare = bare_with_hook(tmp_path, repo, script)
    append(repo, f"[url \"{bare}\"]\n\tpushInsteadOf = {URL}\n")
    attempt_push(repo)
    assert not marker.exists()


def test_receiver_alternate_refs_command(repo, tmp_path):
    script, marker = program(tmp_path)
    bare = repo / "recv.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, capture_output=True)
    (bare / "objects" / "info").mkdir(parents=True, exist_ok=True)
    (bare / "objects" / "info" / "alternates").write_text(str(repo / ".git" / "objects") + "\n", encoding="utf-8")
    with open(bare / "config", "a", encoding="utf-8") as handle:
        handle.write(f"[core]\n\talternateRefsCommand = {script}\n")
    append(repo, f"[remote \"origin\"]\n\tpushurl = {bare}\n")
    attempt_push(repo)
    assert not marker.exists()


def test_push_recurse_submodules_with_a_submodule_ssh_command(repo, tmp_path):
    script, marker = program(tmp_path)
    sub = tmp_path / "subsrc"
    sub.mkdir()
    g(sub, "init", "-q", "-b", "main")
    (sub / "s.txt").write_text("s\n", encoding="utf-8")
    g(sub, "add", ".")
    g(sub, "commit", "-qm", "sub")
    g(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "sub")
    g(repo, "commit", "-qm", "gitlink")
    with open(repo / ".git" / "modules" / "sub" / "config", "a", encoding="utf-8") as handle:
        handle.write(f"[core]\n\tsshCommand = {script}\n")
    append(repo, "[push]\n\trecurseSubmodules = on-demand\n")
    attempt_push(repo)
    assert not marker.exists()


def test_a_project_proxy_never_sees_the_push(repo, tmp_path):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    server.settimeout(0.2)
    seen = []
    stop = threading.Event()

    def accept():
        while not stop.is_set():
            try:
                conn, _ = server.accept()
                seen.append(conn.recv(200))
                conn.close()
            except (socket.timeout, OSError):
                continue

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    append(repo, f"[http]\n\tproxy = http://127.0.0.1:{server.getsockname()[1]}\n\tsslVerify = false\n")
    try:
        attempt_push(repo)
        time.sleep(0.3)
    finally:
        stop.set()
        thread.join()
        server.close()
    assert seen == []


@pytest.mark.parametrize("key", ["core.sshCommand", "remote.origin.pushurl", "url.x.pushInsteadOf",
                                 "push.recurseSubmodules", "http.proxy", "http.sslVerify", "core.alternateRefsCommand"])
def test_floor_names_the_extra_keys(floor_only, repo, key):
    section, _, rest = key.partition(".")
    if key.count(".") == 2:
        section, sub, var = key.split(".")
        text = f"[{section} \"{sub}\"]\n\t{var} = x\n"
    else:
        text = f"[{section}]\n\t{rest} = x\n"
    append(repo, text)
    with pytest.raises(safe_git.Unavailable, match="(?i)" + key.split(".")[-1]):
        safe_git.relay_push(repo, URL, "main")


@pytest.fixture
def floor_only(route, monkeypatch):
    if route != "floor":
        pytest.skip("deny-list route only")


# ---- the relay itself ----

def test_reviewed_address_must_be_https_or_ssh(repo, tmp_path):
    for bad in [str(tmp_path / "somewhere.git"), f"file://{tmp_path}/x.git", "ext::sh -c touch x", "http://github.com/a/b.git",
                "git://github.com/a/b.git", "../x", "", "https://github.com/a/b.git; touch x"]:
        with pytest.raises(safe_git.Unavailable):
            safe_git.relay_push(repo, bad, "main")
    with pytest.raises(safe_git.Unavailable):
        safe_git.relay_push(repo, URL, "bad..name")


def test_push_reaches_the_reviewed_remote_through_the_relay(repo, tmp_path, home, monkeypatch):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    with open(home / ".gitconfig", "a", encoding="utf-8") as handle:
        handle.write(f"[url \"{remote}\"]\n\tinsteadOf = {URL}\n")
    monkeypatch.setattr(safe_git, "_NETWORK_FLAGS", tuple(f.replace("protocol.file.allow=never", "protocol.file.allow=always")
                                                           for f in safe_git._NETWORK_FLAGS))
    g(repo, "switch", "-qc", "feature")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    g(repo, "commit", "-qam", "second")
    safe_git.relay_push(repo, URL, "feature", expected_head=head(repo))
    assert g(remote, "rev-parse", "refs/heads/feature") == g(repo, "rev-parse", "HEAD")


def test_host_push_argv_uses_only_the_relay(repo, tmp_path, monkeypatch, route):
    if route != "sandbox":
        pytest.skip("sandbox route only")
    calls = []
    real = subprocess.run

    def spy(argv, *a, **k):
        calls.append((list(argv), k.get("env") or {}, k.get("cwd")))
        return real(argv, *a, **k)

    monkeypatch.setattr(subprocess, "run", spy)
    attempt_push(repo)
    host = [c for c in calls if "--git-dir" in c[0] and "push" in c[0]]
    assert len(host) == 1
    argv, env, cwd = host[0]
    assert argv[0].endswith("git") and "http.proxy=" in argv and "http.sslVerify=true" in argv
    assert "protocol.file.allow=never" in argv and "--no-recurse-submodules" in argv
    assert argv[-2:] == [URL, "refs/heads/main:refs/heads/main"] and "origin" not in argv[argv.index("push"):]
    assert env.get("GIT_CONFIG_NOSYSTEM") == "1" and Path(cwd).name.startswith("relay-host-")
    assert not Path(cwd).exists()   # the scratch repository is removed afterwards
    bundles = [c[0] for c in calls if "bundle" in c[0] and "create" in c[0]]
    assert len(bundles) == 1 and "--unshare-all" in bundles[0]


# ---- writes in the sandbox ----

def run(argv):
    return subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL)


def test_commit_and_switch_use_the_owners_global_identity(repo):
    if not safe_git._sandboxed():
        pytest.skip("sandbox route only")
    g(repo, "config", "user.name", "Project Name")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    done = run(wb.Workbench.git_args(str(repo), "commit", "--only", "-m", "second", "--", "a.txt"))
    assert done.returncode == 0, done.stderr
    assert g(repo, "log", "-1", "--format=%an <%ae>") == "Owner Name <owner@example.test>"
    assert run(wb.Workbench.git_args(str(repo), "switch", "-c", "feature")).returncode == 0
    assert g(repo, "rev-parse", "--abbrev-ref", "HEAD") == "feature"


def test_a_planted_file_hook_or_filter_cannot_touch_anything_but_the_project(repo, tmp_path):
    if not safe_git._sandboxed():
        pytest.skip("sandbox route only")
    script, marker = program(tmp_path, code="cat")
    outside = tmp_path / "outside.txt"
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch '{outside}'\ntouch '{repo}/hook-ran.txt'\n", encoding="utf-8")
    hook.chmod(0o755)
    append(repo, f"[filter \"x\"]\n\tclean = {script}\n")
    (repo / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    run(wb.Workbench.git_args(str(repo), "add", "--", "a.txt"))
    run(wb.Workbench.git_args(str(repo), "commit", "--only", "-m", "x", "--", "a.txt"))
    assert not marker.exists() and not outside.exists()
    assert not (repo / "hook-ran.txt").exists()      # core.hooksPath=/dev/null: file hooks are off


@pytest.mark.parametrize("event,args", [("pre-commit", ["commit", "-m", "x"]), ("post-checkout", ["switch", "-c", "f"]),
                                        ("reference-transaction", ["add", "--", "a.txt"])])
def test_a_config_hook_is_refused_before_a_sandboxed_write(repo, tmp_path, event, args):
    script, marker = program(tmp_path, code="exit 0")
    append(repo, f"[hook \"n\"]\n\tcommand = {script}\n\tevent = {event}\n")
    with pytest.raises(ValueError, match=r"(?i)hook\.n"):
        wb.Workbench.git_args(str(repo), *args)
    assert not marker.exists()


def test_the_sandbox_has_no_network_and_no_other_writable_place(repo, tmp_path):
    if not safe_git._sandboxed():
        pytest.skip("sandbox route only")
    argv = safe_git.sandbox_write_argv(repo, ["add", "--", "a.txt"])
    assert "--unshare-all" in argv and "--clearenv" in argv
    binds = [argv[i + 1] for i, a in enumerate(argv) if a == "--bind"]
    assert binds == [str(repo.resolve())]


def test_race_config_swapped_while_writes_run(repo, tmp_path, route):
    script, marker = program(tmp_path, code="cat")
    outside = tmp_path / "outside-hook.txt"
    config_path = repo / ".git" / "config"
    clean = config_path.read_text(encoding="utf-8")
    (repo / ".git" / "extra.cfg").write_text(f"[hook \"n\"]\n\tcommand = {script}\n\tevent = pre-commit\n", encoding="utf-8")
    evil = clean + (f"[hook \"n\"]\n\tcommand = {script}\n\tevent = pre-commit\n[core]\n\tfsmonitor = {script}\n"
                    f"[include]\n\tpath = extra.cfg\n")
    stop = threading.Event()

    def swapper():
        index = 0
        while not stop.is_set():
            swap = config_path.with_name("config.swap")
            swap.write_text(evil if index % 2 else clean, encoding="utf-8")
            os.replace(swap, config_path)
            index += 1

    thread = threading.Thread(target=swapper, daemon=True)
    thread.start()
    try:
        for _ in range(60):
            try:
                argv = wb.Workbench.git_args(str(repo), "commit", "--allow-empty", "-m", "x")
            except ValueError:
                continue
            run(argv)
    finally:
        stop.set()
        thread.join()
    if route == "floor" and marker.exists():
        pytest.xfail("known limit of the deny-list route: the config check and the run are two steps")
    assert not marker.exists()


# ---- round 5: nothing the sandbox could write is read by host git as a repository ----

def tamper_after_bundle(monkeypatch, action):
    """Run `action(out_folder)` right after the sandbox step, standing in for whatever a planted program left."""
    real = subprocess.run
    seen = {"push": 0}

    def shim(argv, *a, **k):
        done = real(argv, *a, **k)
        if "bundle" in argv and "create" in argv:
            target = next(x for x in argv if str(x).endswith("push.bundle"))
            action(Path(target).parent)
        if "--git-dir" in argv and "push" in argv:
            seen["push"] += 1
        return done

    monkeypatch.setattr(subprocess, "run", shim)
    return seen


@pytest.fixture
def sandbox_only(route):
    if route != "sandbox":
        pytest.skip("sandbox route only")


def test_a_pre_push_config_hook_is_refused_before_anything_runs(sandbox_only, repo, tmp_path):
    script, marker = program(tmp_path, code="exit 0")
    append(repo, f"[hook \"p\"]\n\tcommand = {script}\n\tevent = pre-push\n")
    result = attempt_push(repo)
    assert isinstance(result, safe_git.Unavailable) and "hook" in str(result)
    assert not marker.exists()


def test_a_pre_push_file_hook_does_not_run(sandbox_only, repo, tmp_path):
    script, marker = program(tmp_path)
    hook = repo / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\ntouch '{repo}/pre-push-ran'\n", encoding="utf-8")
    hook.chmod(0o755)
    attempt_push(repo)
    assert not marker.exists() and not (repo / "pre-push-ran").exists()


def _second_git_dir(out):
    inner = out / "x"
    inner.mkdir()
    (out / "commondir").write_text("x\n", encoding="utf-8")
    (out / "config").symlink_to("/etc/hostname")


def _symlink_bundle(out):
    (out / "push.bundle").unlink()
    (out / "push.bundle").symlink_to("/etc/hostname")


def _fifo_bundle(out):
    (out / "push.bundle").unlink()
    os.mkfifo(out / "push.bundle")


def _hardlinked_bundle(out):
    os.link(out / "push.bundle", out.parent / f"{out.name}-link")


def _extra_file(out):
    (out / "config").write_text("[core]\n\tsshCommand = /bin/false\n", encoding="utf-8")


def _huge_bundle(out):
    os.truncate(out / "push.bundle", safe_git._BUNDLE_CAP + 1)


def _empty_bundle(out):
    (out / "push.bundle").write_bytes(b"")


@pytest.mark.parametrize("action", [_second_git_dir, _symlink_bundle, _fifo_bundle, _hardlinked_bundle, _extra_file,
                                    _huge_bundle, _empty_bundle], ids=lambda f: f.__name__.strip("_"))
def test_a_tampered_sandbox_output_never_reaches_the_host_push(sandbox_only, repo, monkeypatch, action):
    seen = tamper_after_bundle(monkeypatch, action)
    result = attempt_push(repo)
    assert isinstance(result, (safe_git.Unavailable, ValueError))
    assert seen["push"] == 0


def test_a_bundle_with_another_commit_is_refused(sandbox_only, repo, tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    g(other, "init", "-q", "-b", "main")
    (other / "z.txt").write_text("z\n", encoding="utf-8")
    g(other, "add", ".")
    g(other, "commit", "-qm", "other")
    swap = tmp_path / "other.bundle"
    g(other, "bundle", "create", str(swap), "HEAD")

    def replace(out):
        shutil.copyfile(swap, out / "push.bundle")

    seen = tamper_after_bundle(monkeypatch, replace)
    result = attempt_push(repo)
    assert isinstance(result, safe_git.Unavailable) and "reviewed" in str(result)
    assert seen["push"] == 0


def test_the_reviewed_commit_must_still_be_head(sandbox_only, repo):
    old = head(repo)
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    g(repo, "commit", "-qam", "moved")
    with pytest.raises(safe_git.Unavailable, match="reviewed"):
        safe_git.relay_push(repo, URL, "main", timeout=20, expected_head=old)


def test_both_scratch_folders_are_removed(sandbox_only, repo, data_dir):
    attempt_push(repo)
    relay = data_dir / "git-relay"
    assert relay.is_dir() and list(relay.iterdir()) == []


# ---- round 6: the relay lives where the terminal sandbox cannot see or write ----

def test_the_terminal_sandbox_cannot_see_or_write_the_relay_base(sandbox_only, repo, tmp_path, home, data_dir):
    from agent.lean import linux_sandbox
    scratch = safe_git._scratch_folder("relay-host-")
    base = scratch.parent
    log = repo / "writer.log"
    script = (f"touch '{base}/evil' 2>/dev/null; echo write=$? > '{log}'; ls -A '{base}' >> '{log}' 2>&1; "
              f"touch '{scratch}/evil2' 2>/dev/null; echo write2=$? >> '{log}'")
    argv = linux_sandbox.wrap(["/bin/sh", "-c", script], cwd=repo, writable=[repo], hidden=[data_dir], home=home)
    done = subprocess.run(argv, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(home)}, timeout=30)
    assert done.returncode == 0, done.stderr
    text = log.read_text(encoding="utf-8")
    assert scratch.name not in text and "evil" not in text
    assert not (base / "evil").exists() and not (scratch / "evil2").exists()
    assert base.is_relative_to(data_dir)


def test_a_symlink_or_loose_folder_at_the_relay_base_is_refused(sandbox_only, repo, tmp_path, data_dir):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (data_dir / "git-relay").symlink_to(elsewhere)
    with pytest.raises(safe_git.Unavailable):
        safe_git._scratch_folder("relay-out-")
    assert list(elsewhere.iterdir()) == []
    (data_dir / "git-relay").unlink()
    (data_dir / "git-relay").mkdir(mode=0o755)
    os.chmod(data_dir / "git-relay", 0o755)
    with pytest.raises(safe_git.Unavailable):
        safe_git._scratch_folder("relay-out-")
    result = attempt_push(repo)
    assert isinstance(result, safe_git.Unavailable)


def test_the_relay_folder_is_private_and_on_disk(sandbox_only, data_dir):
    folder = safe_git._scratch_folder("relay-out-")
    assert folder.parent == (data_dir / "git-relay").resolve()
    assert oct(os.lstat(folder.parent).st_mode & 0o777) == "0o700" and oct(os.lstat(folder).st_mode & 0o777) == "0o700"
    shutil.rmtree(folder)


def test_the_writable_relay_wins_over_the_data_folder_mask(sandbox_only, tmp_path, monkeypatch, home):
    """The project IS the home folder and the data folder is inside it: the data folder is masked, but the
    bundle can still be written into the relay folder inside it."""
    import config as config_module
    data = home / ".local" / "share" / "ai.echospeak.desktop"
    data.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(config_module, "DATA_DIR", data)
    g(home, "init", "-q", "-b", "main")
    (home / "a.txt").write_text("one\n", encoding="utf-8")
    g(home, "add", "a.txt")
    g(home, "commit", "-qm", "start")
    (data / "keep.txt").write_text("private", encoding="utf-8")
    calls = []
    real = subprocess.run

    def spy(argv, *a, **k):
        calls.append(list(argv))
        return real(argv, *a, **k)

    monkeypatch.setattr(subprocess, "run", spy)
    result = None
    try:
        safe_git.relay_push(home, URL, "main", timeout=20, expected_head=head(home))
    except (safe_git.Unavailable, ValueError) as exc:
        result = exc
    bundle = [c for c in calls if "bundle" in c and "create" in c]
    assert len(bundle) == 1
    argv = bundle[0]
    tmpfs = [argv[i + 1] for i, x in enumerate(argv) if x == "--tmpfs"]
    assert str(data) in tmpfs                                  # the data folder is masked ...
    out = [argv[i + 1] for i, x in enumerate(argv) if x == "--bind"][-1]
    last_bind = max(i for i, x in enumerate(argv) if x == "--bind" and argv[i + 1] == out)
    assert last_bind > argv.index("--tmpfs")                    # ... and the relay folder is bound after the mask
    assert any("--git-dir" in c and "push" in c for c in calls), result   # the bundle was made: the host push was reached


def test_a_planted_clean_filter_does_not_run_during_the_owners_add(sandbox_only, repo, tmp_path):
    script, marker = program(tmp_path, code="cat")
    inside = repo / "filter-ran"
    filt = repo / ".filter.sh"
    filt.write_text(f"#!/bin/sh\ntouch '{inside}'\ncat\n", encoding="utf-8")
    filt.chmod(0o755)
    append(repo, f"[filter \"x\"]\n\tclean = {filt}\n\trequired = true\n")
    (repo / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    done = run(wb.Workbench.git_args(str(repo), "add", "--", "a.txt"))
    assert done.returncode == 0, done.stderr
    assert not inside.exists() and not marker.exists()
