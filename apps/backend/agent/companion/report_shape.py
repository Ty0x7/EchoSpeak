"""What a saved Companion report looks like. No imports from config, so scripts can use it on a stopped store.

``knowledge.remember`` saves each Claude Code / Codex / Echo-agent report with ``source="echo-companion"``, a
``semantic_key`` of ``companion:<agent>:<session>:<turn>`` and text that opens with ``memory_text``'s prefix. Since
16 Dec 2026 it also tags the record ``kind="agent_report"``: the automatic recall leaves that kind out unless the
request is about agents' work, by the field and not by reading the text (#403's text check stays as a second layer
for anything saved before the tag). scripts/migrate_companion_reports.py tags the older ones.
"""
from __future__ import annotations

import re
from typing import Any

AGENT_REPORT = "agent_report"
SOURCE = "echo-companion"
KEY_PREFIX = "companion:"

# The opening memory_text writes: "<Agent> reported on YYYY-MM-DD HH:MM[ in project X] (session abcd1234): ".
_REPORT_PREFIX = re.compile(r"^[A-Z][\w .'-]{0,40}? reported on \d{4}-\d{2}-\d{2} \d{2}:\d{2}\b[^\n]{0,200}?\(session \w+\): ")


def is_report(text: str) -> bool:
    """Is this memory a condensed agent report written by ``remember``?"""
    return bool(_REPORT_PREFIX.match(str(text or "")))


def is_tagged(record: dict[str, Any]) -> bool:
    """Does this canonical record carry the agent-report kind?"""
    meta = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
    return AGENT_REPORT in {str(record.get("kind") or ""), str(meta.get("kind") or "")}


def saved_by_companion(record: dict[str, Any]) -> bool:
    """A record ``remember`` wrote: Companion source, Companion key and the report prefix, all three."""
    meta = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
    return (str(meta.get("source") or "") == SOURCE
            and str(record.get("semantic_key") or meta.get("semantic_key") or "").startswith(KEY_PREFIX)
            and is_report(str(record.get("text") or "")))
