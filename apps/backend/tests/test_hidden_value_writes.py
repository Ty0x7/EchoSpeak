"""The marker shown instead of a secret value is never written over the value (fake values throughout)."""

from __future__ import annotations

import subprocess

import pytest

from agent.lean import linux_sandbox as sb
from agent.lean import secret_files as f
from agent.lean.coding import coding_tools
from agent.lean.toolbox import Toolbox
from config import config

VALUES = "API_TOKEN=abcd1234efgh\nDEBUG=true\n"


@pytest.fixture()
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "enable_system_actions", True)
    for switch in ("allow_file_write", "allow_terminal_commands"):
        monkeypatch.setattr(config, switch, True)
    (tmp_path / ".env").write_text(VALUES, encoding="utf-8")
    (tmp_path / "settings.txt").symlink_to(".env")
    (tmp_path / "masks.py").write_text(f"HIDDEN = '{f.HIDDEN}'\nSIZE = 1\n", encoding="utf-8")
    return Toolbox(extra_tools=coding_tools(), session_id="t", project_root=str(tmp_path))


@pytest.mark.parametrize(("name", "args"), [
    ("file_write", {"path": ".env", "content": f"API_TOKEN={f.HIDDEN}\nDEBUG=false\n"}),
    ("file_write", {"path": "settings.txt", "content": f"API_TOKEN={f.HIDDEN}\nDEBUG=false\n"}),
    ("file_write", {"path": ".env.new", "content": f"API_TOKEN={f.HIDDEN}\n"}),
    ("file_write", {"path": "copy.txt", "content": f"API_TOKEN={f.HIDDEN}\n"}),
    ("file_write", {"path": "server.pem", "content": "-----BEGIN PRIVATE KEY-----\n[hidden: key material]\n"}),
    ("file_edit", {"path": ".env", "old_text": "DEBUG=true", "new_text": f"DEBUG=false\nAPI_TOKEN={f.HIDDEN}"}),
    ("file_write", {"path": "masks.py", "content": f"A = '{f.HIDDEN}'\nB = '{f.HIDDEN}'\n"}),
    ("terminal", {"command": f"cat > .env <<'EOF'\nAPI_TOKEN={f.HIDDEN}\nEOF"}),
    ("terminal", {"command": f"echo 'API_TOKEN={f.HIDDEN}' > .env"}),
    ("terminal", {"command": f"sed -i 's/^API_TOKEN=.*/API_TOKEN={f.HIDDEN}/' .env"}),
    ("terminal", {"command": f"python3 -c \"open('.env','w').write('API_TOKEN={f.HIDDEN}')\""}),
    ("process_start", {"command": f"printf '{f.HIDDEN}' | tee .env"}),
    ("terminal", {"command": r"sed -i 's/^API_TOKEN=.*/API_TOKEN=\[hidden: secret value\]/' .env"}),
    ("terminal", {"command": "cat .env | grep '[hidden: secret value]' > copy.txt"}),
    ("file_write", {"path": ".env", "content": "API_TOKEN=[Hidden: Secret Value]\n"}),
    ("file_write", {"path": ".env", "content": "API_TOKEN=[hidden]\n"}),
    ("file_edit", {"path": "settings.txt", "old_text": "DEBUG=true", "new_text": "API_TOKEN=[redacted secret]"}),
])
def test_a_marker_is_never_written_over_a_value(box, tmp_path, monkeypatch, name, args):
    ran = []
    monkeypatch.setattr(box, "_run", lambda *call: ran.append(call))
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    result = box.run(name, args)
    assert not ran and not result.ok and result.outcome == "refused"
    assert "real value would be lost" in result.output and "abcd1234efgh" not in result.output
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


@pytest.mark.parametrize(("name", "args"), [
    ("file_write", {"path": "notes.md", "content": "API_TOKEN is set in .env\n"}),
    ("file_write", {"path": ".env.example", "content": "API_TOKEN=\n"}),
    ("file_edit", {"path": ".env", "old_text": "DEBUG=true", "new_text": "DEBUG=false"}),
    ("file_edit", {"path": "masks.py", "old_text": f"HIDDEN = '{f.HIDDEN}'", "new_text": f"MARK = '{f.HIDDEN}'"}),
    ("file_write", {"path": "masks.py", "content": f"HIDDEN = '{f.HIDDEN}'\nSIZE = 2\n"}),
    ("file_search", {"path": ".", "query": f.HIDDEN}),
    ("terminal", {"command": f"grep -rn '{f.HIDDEN}' ."}),
    ("terminal", {"command": f"git commit -m 'Show {f.HIDDEN} for keys'"}),
    ("terminal", {"command": "echo hello > a.txt"}),
    ("terminal", {"command": f"cat .env | grep '{f.HIDDEN}'"}),
    ("terminal", {"command": f"grep -rn '{f.HIDDEN}' . 2>/dev/null | head -5"}),
    ("file_write", {"path": "page.md", "content": "A [hidden] menu and a [redacted secret]\n"}),
])
def test_other_writes_and_searches_are_not_refused(box, name, args):
    assert box._in_tool_context(lambda: f.refuse_marker_write(name, args)) == ""


def test_editing_around_a_hidden_value_works(box, tmp_path):
    result = box.run("file_edit", {"path": ".env", "old_text": "DEBUG=true", "new_text": "DEBUG=false"})
    assert result.ok and (tmp_path / ".env").read_text(encoding="utf-8") == VALUES.replace("true", "false")


# ── empty settings ──

@pytest.mark.parametrize("line", ["nextPublicSupabaseAnonKey=", "SupabaseServiceRoleKey=", "applicationBaseUrlPrefix="])
def test_an_empty_camel_case_setting_stays_readable(line):
    assert line in f.guard_output("file_read", {"path": ".env"}, f"Read\n1| {line}")
    assert line in f.guard_output("terminal", {"command": "cat .env"}, f"[ok]\n{line}")


@pytest.mark.parametrize("secret", ["c2VjcmV0dmFsdWVmb3J0ZXN0aW5nb25seQ==", "qLkNdGVzdHZhbHVlZmJ0ZXNaWGubHkxMjM0NTY=",
                                    "aGVsbG9Xb3JsZEZvb0JhclRlc3Q=", "nextPublicSupabaseAnonKey=="])
def test_a_padded_secret_is_still_hidden(secret):
    assert secret[:12] not in f.guard_output("file_read", {"path": ".env"}, f"Read\n1| {secret}")


# ── one linked file inside a real credential folder ──

@pytest.fixture()
def home(tmp_path):
    home = tmp_path / "home"
    for folder in (".aws", ".ssh", ".password-store/work", ".docker/cli-plugins", "dotfiles", "project"):
        (home / folder).mkdir(parents=True)
    for name in ("aws", "key", "mail.gpg", "tool", "vimrc", "notes"):
        (home / "dotfiles" / name).write_text("SECRET" if name != "vimrc" else "set nu", encoding="utf-8")
    (home / "dotfiles" / "tool").chmod(0o755)
    (home / ".aws" / "credentials").symlink_to(home / "dotfiles" / "aws")
    (home / ".ssh" / "id_ed25519").symlink_to("../dotfiles/key")
    (home / ".password-store" / "work" / "mail.gpg").symlink_to(home / "dotfiles" / "mail.gpg")
    (home / ".docker" / "cli-plugins" / "compose").symlink_to(home / "dotfiles" / "tool")
    (home / ".ssh" / "gone").symlink_to("missing")
    (home / ".ssh" / "loop").symlink_to("loop")
    (home / ".ssh" / "null").symlink_to("/dev/null")
    return home


def _emptied(home):
    args = sb.wrap(["true"], cwd=home, writable=[home], home=home)
    return {args[i + 2] for i, arg in enumerate(args) if arg == "--ro-bind" and args[i + 1] == "/dev/null"}


def test_a_linked_file_in_a_credential_folder_is_hidden_where_it_is(home):
    assert _emptied(home) == {str(home / "dotfiles" / name) for name in ("aws", "key", "mail.gpg")}


def test_linked_files_without_credentials_stay_readable(home):
    (home / ".config" / "gh").mkdir(parents=True)
    for link in (".ssh/config", ".ssh/known_hosts", ".ssh/authorized_keys", ".ssh/id_ed25519.pub", ".config/gh/config.yml",
                 ".config/gh/hosts.yml"):
        (home / "dotfiles" / link.replace("/", "_")).write_text("text", encoding="utf-8")
        (home / link).symlink_to(home / "dotfiles" / link.replace("/", "_"))
    names = {name.rsplit("/", 1)[-1] for name in _emptied(home)}
    assert names == {"aws", "key", "mail.gpg", ".config_gh_hosts.yml"}


def test_a_credential_folder_that_links_to_the_home_folder_hides_nothing_in_it(home):
    (home / ".kube").symlink_to(home)
    (home / ".azure").symlink_to("/")
    (home / "notes.txt").symlink_to(home / "dotfiles" / "notes")
    assert str(home / "dotfiles" / "notes") not in _emptied(home)


def test_a_link_from_another_program_s_folder_hides_nothing(home):
    (home / ".claude").mkdir()
    (home / ".claude" / "CLAUDE.md").symlink_to(home / "dotfiles" / "notes")
    assert str(home / "dotfiles" / "notes") not in _emptied(home)


@pytest.mark.skipif(not sb.available()[0], reason="bubblewrap can't create a sandbox on this machine")
def test_live_a_linked_file_cannot_be_read_and_the_rest_can(home):
    script = ("cat .aws/credentials .ssh/id_ed25519 .password-store/work/mail.gpg dotfiles/aws dotfiles/key dotfiles/mail.gpg; "
              "cat dotfiles/vimrc")
    done = subprocess.run(sb.wrap(["sh", "-c", script], cwd=home, writable=[home], home=home),
                          capture_output=True, text=True, timeout=20)
    assert done.stdout == "set nu", done.stderr
