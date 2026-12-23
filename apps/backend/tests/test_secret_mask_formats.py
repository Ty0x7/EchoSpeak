"""#325: the secret mask reads every output format a secrets file comes back in.

Found by the independent reviewer of #324's fix (session s12, 13 December 2026): the mask knew the call read a secrets
file, but its line parsing missed the format, so the values came back in clear text. The worst case was on by
default: file_search with the path of .env printed `.env:2: TOKEN=…`.

The native tools run for real, through Toolbox.run, on a synthetic project. self_read and self_grep read EchoSpeak's
own source, so their rows use the exact formats they print (agent/tools.py: "{n:4d}: " and `rg -n --no-heading -C 2`).
"""
from __future__ import annotations

import shutil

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


# ── Review of c14742d (request changes) ──────────────────────────────────────────────────────────────────────────

@pytest.fixture
def named_project(tmp_path):
    """Secrets files in formats that aren't assignments. The folder name is neutral, so nothing here passes because a
    whole search was hidden (finding 1 hid every line of a project called token-service)."""
    root = tmp_path / "svc"
    root.mkdir()
    (root / ".env").write_text(f"# OLD_TOKEN={TOKEN}\nSECRET_TOKEN={TOKEN}\n")
    (root / ".npmrc").write_text(f"//registry.npmjs.org/:_authToken={TOKEN}\n")
    (root / ".netrc").write_text(f"machine github.com login bot password {TOKEN}\n")
    (root / "keys.secrets.yaml").write_text(f"keys:\n  - {TOKEN}\nnote: |\n  {TOKEN}\n")
    (root / "settings-2").symlink_to(root / ".env")
    return root


@pytest.fixture
def named_box(named_project):
    return Toolbox(toolsets=["core"], extra_tools=coding_tools(), session_id="mask", project_root=str(named_project))


def test_a_folder_is_never_a_secrets_file(tmp_path):
    root = tmp_path / "token-service"
    (root / "src" / "tokens").mkdir(parents=True)
    (root / "src" / "tokens" / "issue.py").write_text("def issue_token(user):\n    return sign(user)\n")
    (root / ".env").write_text(f"SECRET_TOKEN={TOKEN}\n")
    box = Toolbox(toolsets=["core"], extra_tools=coding_tools(), session_id="mask", project_root=str(root))
    out = box.run("file_search", {"path": ".", "pattern": "token"}).output
    assert "src/tokens/issue.py:1: def issue_token(user):" in out       # code in a project called token-service
    assert f".env:1: SECRET_TOKEN={HIDDEN}" in out and TOKEN not in out
    out = box.run("file_search", {"path": "src/tokens", "pattern": "."}).output
    assert "issue.py:2: return sign(user)" in out                         # a folder named tokens


@pytest.mark.parametrize("pattern", ["TOKEN", "_authToken", "password", ".", "-"])
def test_a_folder_search_hides_values_that_are_not_assignments(named_box, pattern):
    out = named_box.run("file_search", {"path": ".", "pattern": pattern}).output
    assert TOKEN not in out, out                       # commented keys, .npmrc, .netrc, YAML lists and block text, links


def test_a_link_whose_name_ends_in_a_number_is_still_split_at_its_own_line_number(named_box):
    out = named_box.run("file_search", {"path": ".", "pattern": "SECRET"}).output
    assert f"settings-2:2: SECRET_TOKEN={HIDDEN}" in out and TOKEN not in out


@pytest.mark.parametrize("path", [".env", ".npmrc", ".netrc", "keys.secrets.yaml", "settings-2"])
def test_a_whole_file_read_hides_what_a_search_hides(named_box, path):
    out = named_box.run("file_read", {"path": path}).output
    assert TOKEN not in out and "lines)" in out, out


def test_a_read_keeps_names_and_harmless_lines(named_box):
    out = named_box.run("file_read", {"path": "keys.secrets.yaml"}).output
    assert "1| keys:" in out and f"2| {HIDDEN}" in out and "3| note: |" in out


def test_a_command_that_prints_a_secrets_file_hides_what_a_read_hides():
    header = "[exited with code 0 · 0.0s · sandbox · /p]"
    out = guard_output("terminal", {"command": "cat .netrc"}, f"{header}\nmachine github.com login bot password {TOKEN}")
    assert TOKEN not in out and out.startswith(header)
    out = guard_output("terminal", {"command": "grep -n TOKEN .env"}, f"{header}\n1:# OLD_TOKEN={TOKEN}\n2:SECRET_TOKEN={TOKEN}")
    assert TOKEN not in out and f"2:SECRET_TOKEN={HIDDEN}" in out
    # A command the policy asks about first keeps the assignment mask, so its own output stays readable.
    out = guard_output("terminal", {"command": "docker compose --env-file .env up -d"}, f"{header}\nweb-1  Started\nTOKEN={TOKEN}")
    assert "web-1  Started" in out and TOKEN not in out


# ── #328: terminal output that prints a secrets file without naming it ───────────────────────────────────────────
# The owner said yes (issue #328): terminal output is masked by its content too. The commands run for real (bash,
# host mode, as tests/test_lean_terminal.py runs them) and their output goes through guard_output as the toolbox
# applies it.

DB = "postgres://app:" + TOKEN + "@db.internal/app"


@pytest.fixture
def shell_project(tmp_path, monkeypatch):
    import os

    from agent.lean import terminal as term
    from config import config

    if os.name == "nt":
        pytest.skip("uses bash")
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / ".env").write_text(f"DATABASE_URL={DB}\nDEBUG=true\n")
    (root / "src" / "app.py").write_text("import os\nurl = os.environ['DATABASE_URL']\nretries = 3\n")
    (root / "README.md").write_text("Set DATABASE_URL in .env\n")
    monkeypatch.setattr(config, "terminal_execution_mode", "host", raising=False)
    monkeypatch.setattr(config, "file_tool_root", str(root), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    monkeypatch.setattr(term, "_PROC_DIR", tmp_path / "procs")
    yield root
    term.stop_all_processes()
    term._PROCESSES.clear()


def _shell(root, command: str) -> str:
    from agent.lean.terminal import Terminal

    return guard_output("terminal", {"command": command}, Terminal(str(root)).run({"command": command}))


@pytest.mark.parametrize("command", [
    "grep -rn DATABASE_URL .",      # a folder grep prints .env:1:DATABASE_URL=…
    "grep -r = .",                  # grep's path:content form, no line number
    "grep -rn postgres",            # rg/grep default root
    "cat .e*",                      # a glob that matches .env
    "head -n 5 .e*",
])
def test_terminal_output_from_a_secrets_file_is_masked_by_content(shell_project, command):
    out = _shell(shell_project, command)
    assert TOKEN not in out and "postgres://" not in out
    assert HIDDEN in out  # the output itself says that something was hidden


def test_an_ordinary_grep_over_the_project_is_unchanged(shell_project):
    out = _shell(shell_project, "grep -rn retries src")
    assert "src/app.py:3:retries = 3" in out and HIDDEN not in out
    out = _shell(shell_project, "grep -rn DATABASE_URL src README.md")
    assert "os.environ['DATABASE_URL']" in out and "Set DATABASE_URL in .env" in out and HIDDEN not in out


def test_a_folder_grep_keeps_the_lines_from_ordinary_files(shell_project):
    out = _shell(shell_project, "grep -rn DATABASE_URL .")
    assert "src/app.py:2:url = os.environ['DATABASE_URL']" in out
    assert f".env:1:DATABASE_URL={HIDDEN}" in out
    assert "EchoSpeak hid the values on 1 line from a secrets file (./.env)" in out  # the path as grep printed it


def test_a_glob_that_matches_a_secrets_file_counts_as_naming_it(shell_project):
    from agent.lean import policy
    from agent.lean.secret_files import secret_paths_in_command

    assert secret_paths_in_command("cat .e*", base=shell_project) == [".env"]
    assert secret_paths_in_command("cat *.md", base=shell_project) == []
    # The policy asks about a command that could move the values, as it does when .env is named.
    decision = policy.evaluate("terminal", {"command": "cp .e* /tmp/x"}, interactive=True, secrets=[])
    assert decision.action == "ask" and decision.rule == "secret_file"


def test_the_glob_is_expanded_in_the_attached_project_not_the_file_root(tmp_path, monkeypatch):
    """#344 review: with a project attached below the file-tool root, `cat .e*` expanded the glob in the root, so
    the project's .env came back in clear and the policy did not ask."""
    from agent.lean import policy
    from agent.lean.coding import coding_tools
    from agent.lean.terminal import Terminal
    from agent.lean.toolbox import Toolbox
    from config import config

    ws = tmp_path / "ws"
    project = ws / "projB"
    project.mkdir(parents=True)
    (project / ".env").write_text(f"K={TOKEN}\n")
    monkeypatch.setattr(config, "terminal_execution_mode", "host", raising=False)
    monkeypatch.setattr(config, "file_tool_root", str(ws), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    box = Toolbox(toolsets=["core"], extra_tools=coding_tools(), session_id="glob", project_root=str(project))
    args = {"command": "cat .e*"}
    raw = box._in_tool_context(lambda: Terminal(str(project)).run(dict(args)))
    assert TOKEN in raw  # the command really printed it
    out = box._in_tool_context(lambda: guard_output("terminal", args, raw))
    assert TOKEN not in out
    decision = policy.evaluate("terminal", {"command": "cp .e* /tmp/x"}, interactive=True, secrets=[],
                               project_root=str(project))
    assert decision.action == "ask" and decision.rule == "secret_file"


def test_a_path_like_string_inside_a_lines_content_is_not_its_path(shell_project):
    (shell_project / "src" / "n2.py").write_text("x = 1\n\nfoo/.env:  Hello world\n")
    out = _shell(shell_project, "grep -rn Hello src")
    assert "src/n2.py:3:foo/.env:  Hello world" in out and HIDDEN not in out


# PR #344 review round 2.
@pytest.mark.parametrize("command", [
    "cd apps && grep -rn STRIPE .",               # grep ran in another folder: no prefix resolves from here
    "grep -rn STRIPE .",                          # a path with many dashes: pay-api-v2-eu-west/.env:1:
    "grep -rn STRIPE . | grep -v .env.example",   # the command also names a secrets file
])
def test_grep_lines_from_secrets_files_are_masked_wherever_grep_ran(shell_project, command):
    deep = shell_project / "apps" / "pay-api-v2-eu-west"
    deep.mkdir(parents=True)
    (deep / ".env").write_text(f"STRIPE_KEY={TOKEN}\n")
    (deep / "app.py").write_text("STRIPE = 'configured elsewhere'\n")
    out = _shell(shell_project, command)
    assert TOKEN not in out
    assert "app.py:1:STRIPE = 'configured elsewhere'" in out  # the ordinary line stays readable


def test_a_glob_is_bounded_in_time_and_still_counts_what_it_prints_outside_the_folder(shell_project):
    import time

    from agent.lean.secret_files import secret_paths_in_command

    started = time.monotonic()
    assert secret_paths_in_command("ls /*/*/*/*/*/*/.e*", base=shell_project) == []  # not expanded at all
    assert time.monotonic() - started < 1.0
    elsewhere = shell_project.parent / "elsewhere" / "other-checkout"
    elsewhere.mkdir(parents=True)
    (elsewhere / ".env").write_text("K=v\n")
    (shell_project / "out").symlink_to(elsewhere.parent)  # a link out of the project
    # cat prints that file, so it counts as named (masked; a non-read command asks).
    assert secret_paths_in_command("cat out/*/.e*", base=shell_project) == ["out/other-checkout/.env"]
    assert secret_paths_in_command("cat ../elsewhere/*/.e*", base=shell_project) == ["../elsewhere/other-checkout/.env"]


# PR #344 review round 3.
@pytest.mark.parametrize("command", [
    "cd apps && cat .e*",              # a glob after cd expands in that folder
    "cd apps && grep -n = .e*",
    "cd apps; head .e*",
    "rg -n DATABASE_URL --heading --hidden",
    "rg DATABASE_URL --heading --hidden --no-line-number",
    "git grep --heading -n --untracked DATABASE_URL",
    "grep -rnZ DATABASE_URL .",
    "rg --json --hidden DATABASE_URL",
])
def test_round_three_forms_are_masked(shell_project, command):
    import subprocess

    (shell_project / ".env").unlink()  # only apps/.env: the reviewer's case (a root .env hid the cd gap)
    (shell_project / "apps").mkdir()
    (shell_project / "apps" / ".env").write_text(f"DATABASE_URL={DB}\n")
    subprocess.run(["git", "init", "-q"], cwd=shell_project, check=True)
    out = _shell(shell_project, command)
    assert TOKEN not in out and "postgres://" not in out, out


def test_a_glob_after_cd_counts_as_naming_the_file_for_the_policy(shell_project):
    from agent.lean import policy
    from agent.lean.secret_files import secret_paths_in_command

    (shell_project / ".env").unlink()
    (shell_project / "apps").mkdir()
    (shell_project / "apps" / ".env").write_text("K=v\n")
    assert secret_paths_in_command("cd apps && cp .e* /tmp/x", base=shell_project) == [".env"]
    decision = policy.evaluate("terminal", {"command": "cd apps && cp .e* /tmp/x"}, interactive=True, secrets=[])
    assert decision.action == "ask" and decision.rule == "secret_file"


def test_a_numbered_listing_is_not_taken_for_a_secrets_path(shell_project):
    (shell_project / "secrets-api").mkdir()
    out = _shell(shell_project, "ls -a | grep -n secret")
    assert "secrets-api" in out and HIDDEN not in out


def test_many_long_grep_lines_stay_fast():
    """File lookups are capped (20,000 for one output), so twenty times the lines must not take twenty times as long.
    Compared with a short output on the same machine, in processor time: a fixed limit in seconds failed at random on a
    slow or busy one."""
    import time

    from agent.lean.secret_files import guard_output as guard

    def seconds(lines: int) -> float:
        output = "\n".join(f"dir{n}/f{n}-a-b-c-d-e-f-g:{n}:zz-yy-xx" for n in range(lines))
        started = time.thread_time()
        guard("terminal", {"command": "grep -rn zz ."}, output)
        return time.thread_time() - started

    seconds(100)  # first use: imports
    lookups_used_up = min(seconds(2_500) for _ in range(2))  # 8 lookups a line
    assert seconds(50_000) < 8 * lookups_used_up  # about 3 times; 20 times without the cap


# PR #344 review round 4.
@pytest.mark.parametrize("command", [
    "grep -rn --color=always DATABASE_URL .",
    "rg -uu -n --color always DATABASE_URL",
    "rg -uu -p DATABASE_URL",
    "git grep -n DATABASE_URL HEAD",
    "(cd apps && cat .e*)",
    "cd apps&&cat .e*",
    "cd apps;cat .e*",
    'DIR=apps; cd "$DIR" && cat .e*',
    "cat **/.e*",
    "grep -rn DATABASE_URL . | cat -n",
    "grep -rn DATABASE_URL . | sort | uniq -c",
    "\\grep -rn DATABASE_URL .",
])
def test_round_four_forms_are_masked(shell_project, command):
    import subprocess

    (shell_project / "apps").mkdir()
    (shell_project / "apps" / ".env").write_text(f"DATABASE_URL={DB}\n")
    subprocess.run(["git", "init", "-q"], cwd=shell_project, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A"], cwd=shell_project, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], cwd=shell_project,
                   check=True)
    out = _shell(shell_project, command)
    assert TOKEN not in out and "postgres://" not in out, out


@pytest.mark.parametrize("command", ["(cd apps && cp .e* /tmp/x)", "cd apps;cp .e* /tmp/x", "cp **/.e* /tmp/x"])
def test_round_four_globs_ask(shell_project, command):
    from agent.lean import policy

    (shell_project / ".env").unlink()
    (shell_project / "apps").mkdir()
    (shell_project / "apps" / ".env").write_text("K=v\n")
    decision = policy.evaluate("terminal", {"command": command}, interactive=True, secrets=[])
    assert decision.action == "ask" and decision.rule == "secret_file", command


def test_file_lists_stay_readable(shell_project):
    (shell_project / "token-service").mkdir()
    (shell_project / "token-service" / "main.py").write_text("# TODO\n")
    (shell_project / "config").mkdir()
    for name in ("secrets.yaml", "app.yaml", "db.json"):
        (shell_project / "config" / name).write_text("x: 1\n")
    out = _shell(shell_project, "grep -rl TODO .")
    assert "./token-service/main.py" in out and HIDDEN not in out
    out = _shell(shell_project, "find config -name '*.yaml' -o -name '*.json'")
    assert "config/app.yaml" in out and "config/db.json" in out and HIDDEN not in out


# PR #344 review round 5.
@pytest.mark.parametrize("command", ["rg -uu -np DATABASE_URL", "rg -uu -pn DATABASE_URL", "rg -uup DATABASE_URL"])
def test_combined_heading_flags_are_masked(shell_project, command):
    if not shutil.which("rg"):
        pytest.skip("rg is not installed")
    out = _shell(shell_project, command)
    assert TOKEN not in out and "postgres://" not in out, out


def test_heading_output_from_group_is_masked(shell_project):
    from agent.lean.secret_files import _mask_grep_output

    out = _mask_grep_output(f".env\n1:DATABASE_URL={DB}\n", shell_project, "ag --group DATABASE_URL")
    assert TOKEN not in out and "postgres://" not in out, out


@pytest.mark.parametrize("line", ["token-service: bump timeout", "token-service-7d9f8-x2k   1/1     Running",
                                  "tokenizers-0.22.2.dist-info  timeout"])
def test_ordinary_lines_named_like_a_secret_word_stay(shell_project, line):
    out = _shell(shell_project, f"printf '%s\\n' '{line}' | grep -e timeout -e Running")
    assert line in out and HIDDEN not in out, out


def test_a_folder_list_searched_for_a_secret_word_stays(shell_project):
    (shell_project / "site").mkdir()
    (shell_project / "site" / "tokenizers-0.22.2.dist-info").mkdir()
    out = _shell(shell_project, "ls site | grep -i token")
    assert "tokenizers-0.22.2.dist-info" in out and HIDDEN not in out, out


def test_match_counts_stay(shell_project):
    out = _shell(shell_project, "grep -c DATABASE_URL -r .")
    assert "./.env:1" in out and HIDDEN not in out.split("./.env")[1].split("\n")[0], out
