"""#325: the secret mask reads every output format a secrets file comes back in.

Found by the independent reviewer of #324's fix (session s12, 13 December 2026): the mask knew the call read a secrets
file, but its line parsing missed the format, so the values came back in clear text. The worst case was on by
default: file_search with the path of .env printed `.env:2: TOKEN=…`.

The native tools run for real, through Toolbox.run, on a synthetic project. self_read and self_grep read EchoSpeak's
own source, so their rows use the exact formats they print (agent/tools.py: "{n:4d}: " and `rg -n --no-heading -C 2`).
"""
from __future__ import annotations

import pytest

from agent.lean.coding import coding_tools
from agent.lean.secret_files import HIDDEN, guard_output
from agent.lean.toolbox import Toolbox

TOKEN = "tok_live_5d8e1b7c3a"
KEY = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7"


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "config").mkdir(parents=True)
    (root / ".env").write_text(f"# local settings\nSECRET_TOKEN={TOKEN}\nDEBUG=true\n")
    (root / "config" / "secrets.yaml").write_text(f"database:\n  api_key: {TOKEN}\n")
    (root / "id_rsa").write_text(f"-----BEGIN RSA PRIVATE KEY-----\n{KEY}\n-----END RSA PRIVATE KEY-----\n")
    (root / "settings.txt").symlink_to(root / ".env")
    (root / "README.md").write_text("Set SECRET_TOKEN in .env; see config/.\n")
    return root


@pytest.fixture
def box(project):
    return Toolbox(toolsets=["core"], extra_tools=coding_tools(), session_id="mask", project_root=str(project))


@pytest.mark.parametrize("args", [
    {"path": ".env", "pattern": "TOKEN"},                    # the search root is the secrets file itself
    {"path": ".env", "pattern": "."},
    {"path": ".", "pattern": "TOKEN"},                       # a folder search: .env was masked, its link not
    {"path": ".", "pattern": "api_key"},                     # a `key: value` secrets file in a folder search
    {"path": "config/secrets.yaml", "pattern": "."},          # masked before, by the whole-text mask
    {"path": ".", "pattern": "[A-Za-z0-9]{20}"},             # key material in a folder search
    {"path": "id_rsa", "pattern": "."},                       # masked before, by the whole-text mask
    {"path": "settings.txt", "pattern": "TOKEN"},            # a link to .env (masked before: lines say .env)
])
def test_file_search_never_shows_a_secret_value(box, args):
    result = box.run("file_search", args)
    assert result.ok and "Matches in" in result.output, result.output
    assert TOKEN not in result.output and KEY not in result.output, result.output


def test_a_folder_search_keeps_names_and_ordinary_lines(box):
    out = box.run("file_search", {"path": ".", "pattern": "TOKEN|api_key|DEBUG"}).output
    assert f"SECRET_TOKEN={HIDDEN}" in out and f"api_key: {HIDDEN}" in out
    assert "DEBUG=true" in out                                   # a flag, as the whole-file mask keeps it
    assert "README.md:1: Set SECRET_TOKEN in .env; see config/." in out


def test_a_link_with_an_ordinary_name_is_read_as_the_secrets_file_it_points_at(box):
    out = box.run("file_read", {"path": "settings.txt"}).output
    assert TOKEN not in out and "SECRET_TOKEN=" in out
    assert "Set SECRET_TOKEN in .env; see config/." in box.run("file_read", {"path": "README.md"}).output  # as it is


@pytest.mark.parametrize(("name", "args", "output"), [
    # self_read: "{n:4d}: line" under a "=== path ===" header.
    ("self_read", {"file_path": "agent/.env"},
     f"=== agent/.env (lines 1-2 of 2) ===\n   1: # local\n   2: SECRET_TOKEN={TOKEN}"),
    ("self_read", {"file_path": "agent/secrets.yaml"},
     f"=== agent/secrets.yaml (lines 1-2 of 2) ===\n   1: database:\n   2:   api_key: {TOKEN}"),
    # self_grep on one file: rg prints "N:line", and "N-line" for the context lines.
    ("self_grep", {"path": "/src/agent/.env", "pattern": "TOKEN"}, f"1-# local\n2:SECRET_TOKEN={TOKEN}\n3-DEBUG=true"),
    # self_grep on a folder: "path:N:line", "path-N-line" for context, "--" between groups.
    ("self_grep", {"path": "/src/agent", "pattern": "api_key"},
     f"/src/agent/notes.md-4-see below\n/src/agent/secrets.yaml:2:  api_key: {TOKEN}\n--\n/src/agent/x.py:9:api_key = cfg()"),
    ("self_grep", {"path": "/src/agent", "pattern": "TOKEN"},
     f"/src/agent/prod-1-secrets.yaml:3:token: {TOKEN}\n/src/agent/prod-1-secrets.yaml-4-other: {TOKEN}"),
])
def test_line_numbered_and_rg_formats_are_masked(name, args, output):
    out = guard_output(name, args, output)
    assert TOKEN not in out, out
    if name == "self_grep" and args["path"] == "/src/agent" and args["pattern"] == "api_key":
        assert "/src/agent/x.py:9:api_key = cfg()" in out and "/src/agent/notes.md-4-see below" in out and "--" in out


def test_a_search_hit_on_key_material_is_hidden_whole():
    out = guard_output("file_search", {"path": ".", "pattern": "."},
                       f"Matches in /p:\nid_rsa:1: -----BEGIN RSA PRIVATE KEY-----\nid_rsa:2: {KEY}\nnotes.md:1: {KEY}")
    assert f"id_rsa:2: {HIDDEN}" in out and "id_rsa:1: -----BEGIN RSA PRIVATE KEY-----" in out
    assert f"notes.md:1: {KEY}" in out                        # the same text in an ordinary file is left alone
