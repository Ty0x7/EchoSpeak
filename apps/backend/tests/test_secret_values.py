"""Bare base64 secrets, two more secrets files, and credential folders that are links (fake values throughout)."""

from __future__ import annotations

import subprocess

import pytest

from agent.lean import linux_sandbox as sb
from agent.lean import secret_files as f

SECRETS = [
    "qL3kN0dGVzdHZhbHVlZm9ydGVzdGluZ29ubHkxMjM0NTY=",
    "c2VjcmV0dmFsdWVmb3J0ZXN0aW5nb25seQ==",
    "aB3_dGVzdHZhbHVl-mb3J0ZXN0aW5nMTIzNDU2Nzg5MDE=",
    "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3===",
    "\"c2VjcmV0dmFsdWVmb3J0ZXN0aW5nb25seQ==\"",
    "c2VjcmV0dmFsdWVmb3J0ZXN0aW5nb25seQ== # the old one",
]
# Settings with nothing after them, and lines that hold no secret: still shown.
SHOWN = [
    "TOKEN=", "NEXT_PUBLIC_SUPABASE_ANON_KEY=", "AWS_SECRET_ACCESS_KEY_PRODUCTION=", "next_public_service_url_v2=",
    "spring.datasource.hikari.connection-timeout=", "SOMEVERYLONGSETTINGNAME=", "DEBUG=true", "",
]


def _shown(path, content):
    read = f.guard_output("file_read", {"path": path}, f"Read 40 of 40 chars from {path}\n1| {content}")
    cat = f.guard_output("terminal", {"command": f"cat {path}"}, f"[ok · 0.1s · sandbox · /x]\n{content}")
    other = f.guard_output("terminal", {"command": f"python3 show.py {path}"}, f"[ok · 0.1s · sandbox · /x]\n{content}")
    grep = f.guard_output("terminal", {"command": "grep -rn . ."}, f"[ok · 0.1s · sandbox · /x]\n./{path}:1:{content}")
    return "\n".join([read, cat, other, grep])


@pytest.mark.parametrize("path", ["wg.key", "token.txt", ".env"])
@pytest.mark.parametrize("secret", SECRETS)
def test_a_bare_base64_secret_is_hidden(path, secret):
    out = _shown(path, secret)
    assert secret.strip('"')[:12] not in out and out.count(f.HIDDEN) == 4


@pytest.mark.parametrize("line", SHOWN)
def test_a_setting_with_no_value_stays_readable(line):
    out = _shown(".env", line)
    assert out.count(line) >= 4 and f.HIDDEN not in out


@pytest.mark.parametrize(("path", "content"), [
    ("package-lock.json", '      "integrity": "sha512-c2VjcmV0dmFsdWVmb3J0ZXN0aW5nb25seQ=="'),
    ("yarn.lock", "  integrity sha512-c2VjcmV0dmFsdWVmb3J0ZXN0aW5nb25seQ=="),
    ("go.sum", "example.com/x v1.0.0 h1:qL3kN0dGVzdHZhbHVlZm9ydGVzdGluZ29ubHkxMjM0NTY="),
    ("index.html", '<img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==">'),
    ("logo.b64", "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="),
])
def test_ordinary_base64_is_untouched(path, content):
    out = _shown(path, content)
    assert out.count(content) == 4 and f.HIDDEN not in out


def test_a_checksum_beside_a_secrets_file_stays_readable():
    line = "sha512-c2VjcmV0dmFsdWVmb3J0ZXN0aW5nb25seQ=="
    assert line in f.guard_output("terminal", {"command": "python3 check.py .env"}, f"[ok]\n{line}")


@pytest.mark.parametrize("name", [".envrc", ".dev.vars", ".dev.vars.production", "worker/.dev.vars"])
def test_direnv_and_worker_settings_are_secrets_files(name):
    assert f.is_secret_path(name)
    out = _shown(name, "export API_TOKEN=abcd1234efgh")
    assert "abcd1234efgh" not in out and "API_TOKEN" in out


@pytest.mark.parametrize("name", ["envrc.md", ".envrc.py.md", "dev.vars.ts", "vars.py", ".editorconfig"])
def test_files_with_similar_names_are_not(name):
    assert not f.is_secret_path(name)


# ── credential folders that are links ──

@pytest.fixture()
def home(tmp_path):
    """A home folder kept by a dotfile manager: the credentials are links into one folder."""
    home, kept = tmp_path / "home", tmp_path / "home" / "dotfiles"
    (kept / "ssh").mkdir(parents=True)
    (kept / "ssh" / "id_ed25519").write_text("PRIVATE KEY", encoding="utf-8")
    (kept / "netrc").write_text("machine x password y", encoding="utf-8")
    (kept / "config" / "gh").mkdir(parents=True)
    (kept / "config" / "gh" / "hosts.yml").write_text("oauth_token: y", encoding="utf-8")
    (kept / "vimrc").write_text("set nu", encoding="utf-8")
    (home / ".gnupg").mkdir()
    (home / ".gnupg" / "key").write_text("PRIVATE KEY", encoding="utf-8")
    (home / ".ssh").symlink_to("dotfiles/ssh")
    (home / ".netrc").symlink_to(kept / "netrc")
    (home / ".config").symlink_to(kept / "config")
    return home


def _targets(args, flag):
    return [args[i + (1 if flag == "--tmpfs" else 2)] for i, arg in enumerate(args) if arg == flag]


def test_linked_credentials_are_hidden_at_their_real_place(home):
    args = sb.wrap(["true"], cwd=home, writable=[home], home=home)
    assert {str(home / "dotfiles/ssh"), str(home / "dotfiles/config/gh"), str(home / ".gnupg")} <= set(_targets(args, "--tmpfs"))
    assert str(home / "dotfiles/netrc") in _targets(args, "--ro-bind")
    assert args.index(str(home / "dotfiles/ssh")) > args.index("--bind")  # over the writable folder, not under it


def test_nothing_is_mounted_through_a_link(home):
    """Some bubblewrap versions can't mount below a linked folder, and then no command starts at all."""
    (home / ".config" / "git").mkdir()
    (home / ".config" / "git" / "credentials").write_text("https://x:y@example.com", encoding="utf-8")
    args = sb.wrap(["true"], cwd=home, writable=[home], home=home)
    targets = _targets(args, "--tmpfs") + _targets(args, "--ro-bind")
    assert [path for path in targets if path.startswith(str(home / ".config"))] == []


def test_a_link_to_the_home_folder_or_above_hides_nothing_else(home):
    (home / ".aws").symlink_to(home)
    (home / ".azure").symlink_to("/")
    (home / ".kube").symlink_to("missing")
    (home / ".docker").symlink_to(".docker")
    hidden = _targets(sb.wrap(["true"], cwd=home, writable=[home], home=home), "--tmpfs")
    assert not {"/", str(home), str(home.parent)} & set(hidden)


def test_a_project_inside_a_linked_folder_stays_usable(home):
    project = home / "dotfiles" / "ssh" / "tool"
    project.mkdir()
    args = sb.wrap(["true"], cwd=project, writable=[project], home=home)
    last_bind = max(i for i, arg in enumerate(args) if arg == "--bind" and args[i + 1] == str(project))
    assert last_bind > args.index(str(home / "dotfiles/ssh"))


@pytest.mark.skipif(not sb.available()[0], reason="bubblewrap can't create a sandbox on this machine")
def test_live_linked_credentials_cannot_be_read(home):
    script = ("cat .ssh/id_ed25519 dotfiles/ssh/id_ed25519 .netrc dotfiles/netrc .config/gh/hosts.yml "
              "dotfiles/config/gh/hosts.yml .gnupg/key; cat dotfiles/vimrc")
    done = subprocess.run(sb.wrap(["sh", "-c", script], cwd=home, writable=[home], home=home),
                          capture_output=True, text=True, timeout=20)
    assert done.stdout == "set nu", done.stderr


def _config_absolute(home, outside):
    (home / ".config").symlink_to(home / "dotfiles")


def _config_relative(home, outside):
    (home / ".config").symlink_to("dotfiles")


def _config_outside(home, outside):
    (home / ".config").symlink_to(outside)


def _config_through_two_links(home, outside):
    (home / "second").symlink_to(outside)
    (home / ".config").symlink_to(home / "second")


def _config_dangling(home, outside):
    (home / ".config").symlink_to(home / "gone")
    (home / ".ssh").symlink_to("gone/ssh")


def _no_config(home, outside):
    pass


def _config_in_a_masked_folder(home, outside):
    (home / ".gnupg" / "gh").mkdir(parents=True)
    (home / ".gnupg" / "gh" / "hosts.yml").write_text("SECRET", encoding="utf-8")
    (home / ".config").symlink_to(home / ".gnupg")


def _unreadable(home, outside):
    (home / ".ssh").symlink_to(outside / "locked" / "ssh")


@pytest.mark.skipif(not sb.available()[0], reason="bubblewrap can't create a sandbox on this machine")
@pytest.mark.parametrize("layout", [
    _config_absolute, _config_relative, _config_outside, _config_through_two_links, _config_dangling, _no_config,
    _config_in_a_masked_folder, _unreadable])
def test_live_the_sandbox_starts_and_hides_credentials_however_they_are_linked(tmp_path, layout):
    home, outside = tmp_path / "home", tmp_path / "outside"
    for folder in (home / "dotfiles", outside):
        (folder / "gh").mkdir(parents=True)
        (folder / "gh" / "hosts.yml").write_text("SECRET", encoding="utf-8")
    (outside / "locked" / "ssh").mkdir(parents=True)
    layout(home, outside)
    (outside / "locked").chmod(0)
    linked = (home / ".config").resolve()
    try:
        script = f"cat .config/gh/hosts.yml .ssh/* {linked}/gh/hosts.yml; echo started"
        done = subprocess.run(sb.wrap(["sh", "-c", script], cwd=home, writable=[home], home=home),
                              capture_output=True, text=True, timeout=20)
    finally:
        (outside / "locked").chmod(0o700)
    assert done.stdout == "started\n", done.stderr
