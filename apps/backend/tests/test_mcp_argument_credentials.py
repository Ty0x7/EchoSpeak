"""#320: an MCP stdio server is refused when an argument holds a credential, not when a path or flag merely contains
one of the words. The intent stays: credentials don't go in process arguments, where `ps` shows them."""
from __future__ import annotations

import pytest

from agent.mcp_client import MCPServerState, MCPSession

REFUSAL = "MCP credentials may not be embedded in process arguments"


def _check(args: list[str], tmp_path, env: dict[str, str] | None = None) -> None:
    args = [a.replace("{tmp}", str(tmp_path)) for a in args]
    MCPSession(MCPServerState(name="t", command="python3", args=args, cwd=str(tmp_path),
                              env=env or {}))._validate_configuration()


@pytest.fixture
def places(tmp_path):
    """The files and folders the plain cases name: an exemption needs the path to exist (PR #345 review round 3)."""
    for name in ("sk-learn-toolkit-abcdefghij/server.py", "secret-santa/server.py", "worktrees/s12-secretcard/tests/mock_mcp.py", ".config/mcp/token",
                 "passwords-app/mcp.py", ".secrets/server.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("")
    for name in ("srv/secrets", ".password-store", "secret"):
        (tmp_path / name).mkdir(parents=True)
    return tmp_path


BROKERED = {"GITHUB_PERSONAL_ACCESS_TOKEN": "x", "MCP_PASSWORD": "x", "SEARCH_API_KEY": "x"}


@pytest.mark.parametrize("args", [
    ["{tmp}/secret-santa/server.py"],                         # a folder named secret-santa
    ["{tmp}/worktrees/s12-secretcard/tests/mock_mcp.py"],     # the s12 checkout that failed three tests
    ["secret-santa/server.py"],                               # relative to the server's folder
    ["--max-tokens", "4096"],
    ["--max-tokens=4096"],
    ["-y", "tokenizer-mcp"],                                  # an ordinary word with "token" in it
    ["--token-file", "{tmp}/.config/mcp/token"],              # names where the credential is, not the credential
    ["--password-env", "MCP_PASSWORD"],                       # a key of this server's own brokered environment
    ["--api-key-env", "SEARCH_API_KEY"],
    ["{tmp}/passwords-app/mcp.py", "--port", "0"],
    ["{tmp}/.secrets/server.py"],
    ["--root={tmp}/srv/secrets"],
    ["-e", "GITHUB_PERSONAL_ACCESS_TOKEN"],                   # docker: the name only, the value from the environment
    ["--private-key", "/home/me/.ssh/id_ed25519"],            # main allowed it
    ["server.py", "-d", "{tmp}/.password-store"],
    # Review round 4 (Opus on 40421ab): new refusals main never made.
    ["--with-credentials", "--port", "3000"],
    ["--tokenizer=gpt2"],
    ["--credentials", "{tmp}/.config/mcp/token"],
    ["{tmp}/sk-learn-toolkit-abcdefghij/server.py"],
])
def test_a_plain_path_or_flag_is_not_refused(args, places):
    _check(args, places, BROKERED)


@pytest.mark.parametrize("args", [
    ["server.py", "--token=abc123def456"],
    ["server.py", "--token", "abc123def456"],
    ["server.py", "--api-key", "k-1234567890"],
    ["server.py", "--api_key=k-1234567890"],
    ["server.py", "--password", "hunter2hunter2"],
    ["server.py", "--client-secret", "s3cr3t-value"],
    ["server.py", "--auth-token=xyz987654321"],
    ["server.py", "API_TOKEN=abc123def456"],
    ["server.py", "Authorization: Bearer abc.def.ghi123456"],
    ["server.py", "Bearer abcdefghijkl123456"],
    ["server.py", "sk-proj-abcdefghijklmnopqrstuvwx"],       # a bare key, no flag
    ["server.py", "ghp_abcdefghijklmnopqrstuvwxyz0123456789"],
    ["server.py", "postgres://app:pa55word@db/app"],         # a password inside a URL
    # PR #345 review: plural and compound names, which main refused by substring.
    ["server.py", "--tokens", "abc123def456"],
    ["server.py", "--githubtoken", "abc123def456"],
    ["server.py", "--slackbottoken=xoxb-abc"],
    ["server.py", "--pat", "abc123def456"],
    # PR #345 review round 2: each was refused on main and allowed by the name-based check.
    ["server.py", "--config", '{"notionToken":"ntn_abcdef123456"}'],
    ["server.py", "--config", '{"password":"hunter2hunter2"}'],
    ["server.py", '{"token": "abc123def456"}'],
    ["server.py", "--env=api_token=abcdef123456"],
    ["server.py", "https://api.example.com/mcp?token=abcdefghijklmnop"],
    ["server.py", "X-API-Key: abcdefghijklmnop"],
    ["server.py", "token:abcdefghijklmnop"],
    ["server.py", "--token", "839201746512"],
    ["server.py", "--password", "-Xy9pass_word"],
    ["server.py", "--log-password", "hunter2hunter2"],
    ["server.py", "--token-file", "abc-secret-value"],          # a reference flag, but its value has the word
    ["server.py", "--max-tokens", "abc-token-value"],
    # PR #345 review round 3: secrets written as a reference, an ALL_CAPS name, a count, a path or a module name.
    ["server.py", "--token-file", "abc123def456"],
    ["server.py", "--token-file=hunter2hunter"],
    ["server.py", "--password-env", "HUNTER2HUNTER2"],
    ["server.py", "--secret-path", "s3cr3tvalue"],
    ["server.py", "--max-tokens=839201746512"],
    ["server.py", "--max-tokens=\u0663\u0664\u0665\u0666"],    # Arabic-Indic digits
    ["server.py", "TOKEN_ABCDEF123456"],
    ["server.py", "-e", "SECRET_HUNTER2HUNTER2"],            # not a key of this server's environment
    ["server.py", "secret/hunter2hunter2"],                  # path-shaped, but no such path
    ["server.py", "~/token-abc123def456"],
    ["server.py", "secret-xK9mQ2pL7vR4.py"],
    ["-m", "token_abc123def456"],
    ["server.py", "tokenizerXYZ123secret"],
    ["server.py", "--token-count", "482913"],
    # Review round 4 (Sonnet on e253804): a bare word naming a folder, an env key given to a file flag, glued words.
    ["-p", "secret"],                                         # a secret/ folder exists, but "secret" is a bare word
    ["--token-file", "MCP_PASSWORD"],                         # an env key is not a file
    ["server.py", "tokenizer:hunter2"],
    ["server.py", "tokenizer.hunter2"],
    ["server.py", "--tokenizer=token-abc123def456"],
    ["server.py", "--max-secret-tokens=7"],                # a count exemption only for --max-tokens / --min-tokens
])
def test_an_argument_that_holds_a_credential_is_still_refused(args, places):
    with pytest.raises(ValueError, match=REFUSAL):
        _check(args, places, BROKERED)
