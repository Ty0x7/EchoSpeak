"""Pin the old-memory fallback in `AgentMemory._vector_doc_visible` (owner decision: keep it).

Vectors written by single-user versions, before owners existed, carry no owner. While the store has no canonical
records at all, such a vector counts as the current owner's, so an upgrade does not lose old memories. The fallback
is narrow: it needs an empty record store, an account-scope vector with no id and no project, and it never shows
a vector that names a different owner. Once records exist, a vector is shown only through a visible record.
"""
from __future__ import annotations

from typing import Any, Dict

import pytest

from agent.memory import AgentMemory
from agent.vector_store import Document
from tests.test_memory_visibility_slips import OWNER, _row

TEXT = "The user's dog is called Biscuit."


class _Store:
    _normalize_memory_content = staticmethod(AgentMemory._normalize_memory_content)
    _record_visible = staticmethod(AgentMemory._record_visible)
    _vector_doc_visible = AgentMemory._vector_doc_visible

    def __init__(self, records: Dict[str, Dict[str, Any]]) -> None:
        self._records = records


def _shown(store: _Store, metadata: Dict[str, Any], *, owner: str = OWNER, text: str = TEXT) -> bool:
    return store._vector_doc_visible(Document(page_content=text, metadata=metadata), owner=owner, thread_id="session-a",
                                     project_id="", project_path=None)


# --- the fallback: no records at all -----------------------------------------------------------------------------

def test_vector_without_owner_counts_as_the_current_owners_when_no_records_exist() -> None:
    assert _shown(_Store({}), {}) is True
    assert _shown(_Store({}), {}, owner="another-profile") is True  # whoever is current, by design


def test_fallback_still_hides_a_vector_that_names_another_owner() -> None:
    assert _shown(_Store({}), {"owner_id": "other-owner"}) is False
    assert _shown(_Store({}), {"owner_id": OWNER}) is True


def test_fallback_is_for_account_memories_only() -> None:
    assert _shown(_Store({}), {"scope": "project"}) is False
    assert _shown(_Store({}), {"scope": "session"}) is False
    assert _shown(_Store({}), {"project_path": "/home/user/code/project-a"}) is False


def test_fallback_never_shows_bootstrap_or_credential_vectors() -> None:
    assert _shown(_Store({}), {"bootstrap": True}) is False
    assert _shown(_Store({}), {}, text="key sk-testcredential012345") is False


@pytest.mark.parametrize("key", ["id", "memory_id", "doc_id"])
def test_fallback_applies_only_to_vectors_without_an_id(key: str) -> None:
    # An id must find its record. The writers use memory_id (and rebuild writes both), so all three keys count.
    assert _shown(_Store({}), {key: "mem-1"}) is False
    assert _shown(_Store({}), {key: "mem-1", "owner_id": OWNER}) is False


# --- the limit: once records exist ---------------------------------------------------------------------------------

def test_once_records_exist_an_unowned_vector_is_not_shown_unless_a_visible_record_has_its_text() -> None:
    store = _Store({"mem-1": _row("Something else entirely.")})
    assert _shown(store, {}) is False


def test_once_records_exist_an_unowned_vector_is_not_shown_to_a_different_owner() -> None:
    store = _Store({"mem-1": _row(TEXT)})
    assert _shown(store, {}) is True  # the record's own owner: the text matches a visible record
    assert _shown(store, {}, owner="another-profile") is False
    assert _shown(store, {"owner_id": "another-profile"}, owner="another-profile") is False


def test_once_records_exist_a_retired_or_foreign_record_does_not_unlock_the_vector() -> None:
    assert _shown(_Store({"mem-1": _row(TEXT, active=False, status="forgotten")}), {}) is False
    assert _shown(_Store({"mem-1": _row(TEXT, owner_id="other-owner")}), {}) is False
    assert _shown(_Store({"mem-1": _row(TEXT, owner_id=None)}), {}) is False  # a record with no owner is nobody's



# The metadata the last pre-owner version wrote for every vector: thread_id is always set ("default" without a chat).
PRE_OWNER = {"timestamp": "2026-02-01T10:00:00", "type": "note", "pinned": False, "mode": "default",
             "thread_id": "default", "namespace": "default:default", "source": "auto", "project_path": ""}


def test_real_pre_owner_vectors_are_shown_when_no_records_exist() -> None:
    assert _shown(_Store({}), PRE_OWNER) is True
    assert _shown(_Store({}), {**PRE_OWNER, "thread_id": "chat-1", "namespace": "default:chat-1"}) is True


def test_real_pre_owner_vectors_are_hidden_from_another_owner_once_records_exist() -> None:
    assert _shown(_Store({"mem-1": _row("Something else entirely.")}), PRE_OWNER) is False
    assert _shown(_Store({"mem-1": _row(TEXT)}), PRE_OWNER, owner="another-profile") is False


def test_fallback_hides_a_vector_that_carries_a_project_id() -> None:
    # project_id arrived after owners existed, so no pre-owner vector has one.
    assert _shown(_Store({}), {"project_id": "project-a"}) is False
