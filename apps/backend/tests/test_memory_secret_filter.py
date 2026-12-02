"""Memory refuses secrets, not the words engineers use about them (Echo Companion closeout, 2026-11-26)."""
import pytest

from agent.memory import AgentMemory

filter_ = AgentMemory._is_sensitive_text


@pytest.mark.parametrize("text", [
    "My OpenAI key is sk-proj-abc123def456ghi789",
    "token: ghp_aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789",
    "password = hunter2!x",
    "The api_key is 9f8e7d6c5b4a",
    "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc",
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    "AWS access key AKIAABCDEFGHIJKLMNOP",
    "my pin is 4821-77",
])
def test_secrets_are_refused(text):
    assert filter_(None, text) is True


@pytest.mark.parametrize("text", [
    "The idle timer only counted content tokens, so long reasoning phases were cut off.",
    "Codex found the harness adds 3,000 prompt tokens per call.",
    "Secret masking now covers GitHub tokens.",
    "The password field on the login page is now validated.",
    "Rotate the API key every 90 days.",
    "token budget raised to 32k",
])
def test_engineering_words_are_kept(text):
    assert filter_(None, text) is False


@pytest.mark.parametrize("text", [
    "PIN is 0482",
    "postgres://tester:letters@db.invalid/example",
    "export DEMO_TOKEN='letters'",
    "SERVICE_KEY=letters",
    "fixture rk_live_abcdefghijklmnop",
    "fixture sk_test_abcdefghijklmnop",
    "my password: correct horse battery staple",
    "the password is horse",
    "My test password = 0427",
    "Passphrase: !abc",
    "api_key=syntheticalphabeticvalue",
    "seed phrase: one two three four five six seven eight nine ten eleven twelve",
])
def test_credential_disclosures_are_refused(text):
    assert filter_(None, text)


@pytest.mark.parametrize("text", [
    "Pin the version to 4821",
    "See https://docs.invalid/examples/a:b@c",
    "postgres://reader@db.invalid/example",
    "The recovery phrase field displays twelve empty boxes",
    "Use the password reset form",
    "Use CACHE_KEY to look up the result",
    "The token issuer is versioned at v42",
    "The password is hashed before storage.",
    "The password is validated on submit.",
    "API key: rotate monthly.",
])
def test_related_engineering_notes_are_allowed(text):
    assert not filter_(None, text)


@pytest.mark.parametrize(("text", "sensitive"), [
    ("the password is required", False),
    ("Login failed. The password is required.", False),
    ("The password is required. PIN is 0482.", True),
    ("The password is hashed before storage. PIN is 0482.", True),
    ("The password is required123", True),
    ("The password is required horse battery staple", True),
    ("The password is required\nhorse battery staple", True),
    ("The password is 'required'", True),
    ("password=required", True),
    ("my password is required", True),
])
def test_password_requirement_statement(text, sensitive):
    assert filter_(None, text) is sensitive
