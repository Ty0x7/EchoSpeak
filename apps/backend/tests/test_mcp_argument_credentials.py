"""#320: an MCP stdio server is refused when an argument holds a credential, not when a path or flag merely contains
one of the words. The intent stays: credentials don't go in process arguments, where `ps` shows them."""
from __future__ import annotations

import pytest

from agent.mcp_client import MCPServerState, MCPSession

REFUSAL = "MCP credentials may not be embedded in process arguments"


def _check(args: list[str], tmp_path) -> None:
    MCPSession(MCPServerState(name="t", command="python3", args=args, cwd=str(tmp_path)))._validate_configuration()


@pytest.mark.parametrize("args", [
    ["/home/me/secret-santa/server.py"],                       # a folder named secret-santa
    ["/home/me/worktrees/s12-secretcard/tests/mock_mcp.py"],   # the s12 checkout that failed three tests
    ["--max-tokens", "4096"],
    ["-m", "tokenizer_mcp"],
    ["--token-file", "/home/me/.config/mcp/token"],            # names where the credential is, not the credential
    ["--password-env", "MCP_PASSWORD"],
    ["--api-key-env", "SEARCH_API_KEY"],
    ["server.py", "--log-tokens"],
    ["/srv/passwords-app/mcp.py", "--port", "0"],
    ["server.py", "--tokens", "4096"],                       # a count, not a credential
    ["server.py", "--no-token"],
    ["/home/me/.secrets/server.py"],
])
def test_a_plain_path_or_flag_is_not_refused(args, tmp_path):
    _check(args, tmp_path)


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
])
def test_an_argument_that_holds_a_credential_is_still_refused(args, tmp_path):
    with pytest.raises(ValueError, match=REFUSAL):
        _check(args, tmp_path)
