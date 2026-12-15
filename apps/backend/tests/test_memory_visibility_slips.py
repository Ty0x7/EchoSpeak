"""Pin who may recall which memory row (`AgentMemory._record_visible`).

A mutation study (S-RES-07) seeded single-line slips into this check. Before these tests, unit tests caught only
2 of 10, and four (rows without `active`, rows without an owner, project-id substring matches, dropped
metadata.project_id fallback) were caught by nothing. Each test below names the slip it guards against.
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional

import pytest

from agent.memory import AgentMemory

OWNER = "local-owner"
PROJECT_A = "project-a"
PATH_A = "/home/user/code/project-a"


def _row(text: str = "The release channel is stable.", **fields: Any) -> Dict[str, Any]:
    """A canonical record shaped like the ones add_memory_item writes; `fields` overrides or (value None) removes."""
    metadata = {"type": "note", "pinned": False, "owner_id": OWNER, "source": "auto"}
    metadata.update(fields.pop("metadata", {}) or {})
    record: Dict[str, Any] = {
        "id": "mem-1", "owner_id": OWNER, "scope": "account", "project_id": "",
        "text": text, "normalized_content": text.casefold(), "memory_type": "note",
        "source_session_id": "session-a", "source_execution_id": "", "source_item_id": "",
        "created_at": "2026-12-01T10:00:00", "updated_at": "2026-12-01T10:00:00",
        "active": True, "status": "active", "deleted_at": None, "index_state": "indexed",
        "supersedes": "", "superseded_by": "", "contradiction_ids": [], "semantic_key": "", "version": 1,
        "checksum": hashlib.sha256(text.encode("utf-8")).hexdigest(), "metadata": metadata,
    }
    for key, value in fields.items():
        if value is None:
            record.pop(key, None)
        else:
            record[key] = value
    return record


def _visible(record: Dict[str, Any], *, owner: str = OWNER, thread_id: Optional[str] = "session-a",
             project_id: str = "", project_path: Optional[str] = None) -> bool:
    return AgentMemory._record_visible(record, owner=owner, thread_id=thread_id,
                                       project_id=project_id, project_path=project_path)


# --- owner -------------------------------------------------------------------------------------------------------

def test_own_account_row_is_visible() -> None:
    assert _visible(_row()) is True


def test_another_owners_row_is_hidden() -> None:
    # Slip M01: owner check dropped.
    row = _row(owner_id="other-owner", metadata={"owner_id": "other-owner"})
    assert _visible(row) is False
    assert _visible(_row(scope="project", project_id=PROJECT_A, owner_id="other-owner"), project_id=PROJECT_A) is False


@pytest.mark.parametrize("owner_value", ["<missing>", None, ""])
def test_row_without_owner_is_nobodys_not_the_current_owners(owner_value: Any) -> None:
    # Slip M04 (privacy): a row with no owner_id must not be treated as the current owner's.
    row = _row()
    if owner_value == "<missing>":
        row.pop("owner_id")
    else:
        row["owner_id"] = owner_value
    assert _visible(row) is False
    session_row = dict(row, scope="session")
    assert _visible(session_row) is False


def test_row_without_owner_stays_out_of_runtime_recall() -> None:
    # Slip M04 through the real recall path the model sees.
    class Store:
        PINNED_ALWAYS = 2
        _records = {
            "mine": _row("The user's dog is called Biscuit.", id="mine"),
            "orphan": _row("The user's dog is called Rex.", id="orphan", owner_id=None),
        }
        _owner_id = AgentMemory._owner_id

    rows = AgentMemory.runtime_memory_projection.__wrapped__(Store(), "what is the dog called?",
                                                             session_id="session-a", owner_id=OWNER)
    ids = [row["memory_id"] for row in rows]
    assert "mine" in ids
    assert "orphan" not in ids


# --- active ------------------------------------------------------------------------------------------------------

def test_legacy_row_without_active_field_counts_as_active() -> None:
    # Slip M03: rows written before `active` existed default to active everywhere in AgentMemory.
    assert _visible(_row(active=None, status=None)) is True


def test_retired_row_is_hidden() -> None:
    assert _visible(_row(active=False, status="forgotten")) is False


# --- scope -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scope", ["team", "global", "public", "workspace"])
def test_unknown_scope_is_hidden(scope: str) -> None:
    # Slip M05: an unrecognised scope fails closed.
    assert _visible(_row(scope=scope)) is False
    assert _visible(_row(scope=scope), project_id=PROJECT_A, project_path=PATH_A) is False


# --- session scope -----------------------------------------------------------------------------------------------

def test_session_row_is_visible_only_in_its_session() -> None:
    row = _row(scope="session", source_session_id="session-a")
    assert _visible(row, thread_id="session-a") is True
    assert _visible(row, thread_id="session-b") is False


@pytest.mark.parametrize("thread_id", [None, ""])
@pytest.mark.parametrize("source_session_id", ["default", None, ""])
def test_session_row_is_hidden_when_no_session_is_open(thread_id: Optional[str],
                                                       source_session_id: Optional[str]) -> None:
    # Slip M06: with no session open, absent ids must not both normalise to "default" and match.
    row = _row(scope="session")
    if source_session_id is None:
        row.pop("source_session_id")
    else:
        row["source_session_id"] = source_session_id
    assert _visible(row, thread_id=thread_id) is False


# --- project scope -----------------------------------------------------------------------------------------------

def _project_row(**fields: Any) -> Dict[str, Any]:
    fields.setdefault("metadata", {"project_id": PROJECT_A, "project_path": PATH_A})
    return _row(scope="project", project_id=PROJECT_A, **fields)


def test_project_row_is_visible_in_its_project() -> None:
    assert _visible(_project_row(), project_id=PROJECT_A, project_path=PATH_A) is True
    assert _visible(_project_row(), project_id=PROJECT_A) is True


@pytest.mark.parametrize("open_project", ["project-ab", "my-project-a", "project-a-fork", "xproject-ax"])
def test_project_id_must_match_exactly_not_as_a_substring(open_project: str) -> None:
    # Slip M07: "project-a" in "project-a-fork" is not the same project.
    assert _visible(_project_row(), project_id=open_project, project_path=PATH_A) is False


def test_project_row_with_id_does_not_fall_back_to_path_when_no_project_is_open() -> None:
    # Slip M08: a row that carries a project id is never matched by path alone.
    assert _visible(_project_row(), project_id="", project_path=PATH_A) is False


def test_legacy_project_row_matches_by_path() -> None:
    legacy = _row(scope="project", project_id="", metadata={"project_path": PATH_A})
    assert _visible(legacy, project_path=PATH_A) is True
    assert _visible(legacy, project_path="/home/user/code/project-b") is False


@pytest.mark.parametrize("open_path", [None, ""])
def test_legacy_project_row_without_path_is_hidden_when_no_project_is_open(open_path: Optional[str]) -> None:
    # Slip M09: an empty stored path must not equal an empty open path.
    legacy = _row(scope="project", project_id="", metadata={})
    assert _visible(legacy, project_id="", project_path=open_path) is False


def test_project_id_from_metadata_is_used_when_the_field_is_empty() -> None:
    # Slip M10: older rows keep their project id only in metadata; it still decides visibility.
    row = _row(scope="project", project_id="", metadata={"project_id": PROJECT_A, "project_path": PATH_A})
    assert _visible(row, project_id=PROJECT_A) is True
    # Same folder, different project id: the metadata id wins over the path.
    assert _visible(row, project_id="project-b", project_path=PATH_A) is False
