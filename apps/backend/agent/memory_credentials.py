"""Local credential recognition shared by memory persistence and recall."""
import re


_SECRET_VALUE = re.compile(
    # The status sentence consumes only its own words. Continue scanning later
    # matches so a harmless status cannot exempt a credential elsewhere.
    r"(?P<requirement>(?:^|(?<=[.!?])\s+)the password is required(?=\s*$|[.!?](?:\s|$)))"
    r"|\bsk-[A-Za-z0-9_-]{10,}"                                   # OpenAI-style keys
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"  # GitHub tokens
    r"|\bAKIA[0-9A-Z]{16}\b|\bxox[baprs]-[A-Za-z0-9-]{10,}"      # AWS, Slack
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."               # JWTs
    r"|\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{10,}"                # Stripe secret/restricted keys
    r"|\b[a-z][a-z0-9+.-]*://[^/\s?#@:'\"<>]*:[^/\s?#@'\"<>]+@"
    r"|\b(?-i:(?:[A-Z][A-Z0-9]*_)+(?:KEY|TOKEN|SECRET|PASSWORD))=[\"']?[^\s\"']+"
    r"|\bpin\b\s*(?:is\b|was\b|=|:)\s*[\"']?[0-9]{4,8}\b"
    r"|\b(?:password|passwd|passphrase)\b\s*(?:is\b|was\b|=|:)\s*[\"']?[a-z]+"
    r"|\b(?:seed|recovery) phrase\s*(?:is\b|was\b|=|:)\s*[\"']?(?:[a-z]+[ \t]+){11}[a-z]+\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bbearer\s+[A-Za-z0-9._~+/-]{12,}"
    r"|\bauthorization\s*:\s*\S{8,}"
    r"|\b(?:api[_ -]?key|apikey|access[_ -]?key|secret(?:[_ -]?key)?|client[_ -]?secret|token|access[_ -]?token|"
    r"auth[_ -]?token|password|passwd|passphrase|pin)\b\s*(?:is\b|was\b|=|:)\s*[\"']?(?=[^\s\"']*[0-9!@#$%^&*_+=-])"
    r"[^\s\"']{6,}",
    re.I,
)


def contains_credential(text: str) -> bool:
    return any(match.lastgroup != "requirement" for match in _SECRET_VALUE.finditer(str(text or "").strip()))


def contains_credential_attribute(value: object) -> bool:
    """Inspect structured skill/profile fields before returning them as context."""
    if isinstance(value, dict):
        return any(
            contains_credential(key)
            or (isinstance(item, (str, int, float)) and contains_credential(f"{key}={item}"))
            or contains_credential_attribute(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(contains_credential_attribute(item) for item in value)
    return contains_credential(str(value))
