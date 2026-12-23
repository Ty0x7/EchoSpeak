"""Settings › Memory: what a chat lists it can also change, and nothing beyond that list."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent.projects
import api.deps as deps
import api.routes.memory as routes
from agent.memory import AgentMemory

PROJECTS = {"proj-a", "proj-b"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    memory = AgentMemory(memory_path=str(tmp_path / "memory"))
    memory.use_faiss = False
    bound = {"in-a": "proj-a", "in-b": "proj-b", "in-deleted": "proj-gone"}
    store = SimpleNamespace(get_thread_state=lambda tid: SimpleNamespace(
        active_project_id=bound.get(tid, ""), project_path=f"/work/{bound[tid]}" if tid in bound else ""))
    manager = SimpleNamespace(get_project=lambda pid: object() if pid in PROJECTS else None)
    monkeypatch.setattr(routes, "get_state_store", lambda: store)
    monkeypatch.setattr(deps, "get_state_store", lambda: store)
    monkeypatch.setattr(routes, "get_agent", lambda _tid=None: SimpleNamespace(memory=memory))
    monkeypatch.setattr(agent.projects, "get_project_manager", lambda: manager)

    def add(text, scope="account", chat="plain", project=""):
        return memory.add_memory_item(text, scope=scope, thread_id=chat, project_id=project,
                                      project_path=f"/work/{project}" if project else None)

    ids = {
        "shared": add("The user is allergic to peanuts."),
        "chat": add("This chat is about the garden fence.", "session", "plain"),
        "other_chat": add("That chat is about a bicycle tyre.", "session", "elsewhere"),
        "a_chat": add("Draft the opening paragraph first.", "session", "in-a"),
        "a": add("Project A ships on Fridays.", "project", "in-a", "proj-a"),
        "b": add("Project B uses the staging server.", "project", "in-b", "proj-b"),
    }
    assert all(ids.values())
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)

    def alive():
        return {name for name, mid in ids.items() if memory._records[mid]["active"]}

    def listed(chat, project=""):
        rows = client.get("/memory", params={"thread_id": chat, "project_id": project}).json()["items"]
        return {name for name, mid in ids.items() if mid in {row["id"] for row in rows}}

    def delete(chat, *names, project=""):
        return client.post("/memory/delete", json={"ids": [ids[n] for n in names], "thread_id": chat, "project_id": project})

    def update(chat, name, project="", **patch):
        return client.post("/memory/update", json={"id": ids[name], "thread_id": chat, "project_id": project, **patch})

    def clear(chat=None, project=""):
        params = {"project_id": project, **({"thread_id": chat} if chat is not None else {})}
        return client.post("/memory/clear", params=params)

    return SimpleNamespace(memory=memory, ids=ids, alive=alive, listed=listed, delete=delete, update=update, clear=clear)


EVERYTHING = {"shared", "chat", "other_chat", "a_chat", "a", "b"}


def test_a_chat_without_a_project_can_pin_edit_and_delete_what_it_lists(env):
    assert env.listed("plain") == {"shared", "chat"}
    for name in ("shared", "chat"):
        assert env.update("plain", name, pinned=True).status_code == 200
        assert env.update("plain", name, text=f"Edited {name}.").status_code == 200
        record = env.memory._records[env.ids[name]]
        assert record["metadata"]["pinned"] is True and record["text"] == f"Edited {name}."
    response = env.delete("plain", "shared", "chat")
    assert response.status_code == 200 and response.json()["deleted"] == 2
    assert env.alive() == EVERYTHING - {"shared", "chat"}


@pytest.mark.parametrize("chat, project", [
    ("plain", ""), ("in-a", "proj-a"), ("in-a", ""), ("in-deleted", "proj-gone"), ("", ""), ("  ", " "),
])
def test_nothing_outside_the_list_can_be_changed(env, chat, project):
    hidden = EVERYTHING - env.listed(chat, project)
    assert "b" in hidden and "other_chat" in hidden
    for name in hidden:
        before = dict(env.memory._records[env.ids[name]])
        assert env.delete(chat, name, project=project).status_code == 409
        # One foreign id refuses the whole request; the listed one stays too.
        assert env.delete(chat, "shared", name, project=project).status_code == 409
        assert env.update(chat, name, project=project, text="taken over", pinned=True).status_code in (404, 409)
        assert env.memory._records[env.ids[name]] == before
    assert env.alive() == EVERYTHING


@pytest.mark.parametrize("chat", ["plain", "in-b"])
def test_naming_a_project_the_chat_is_not_in_changes_nothing(env, chat):
    assert env.delete(chat, "a", project="proj-a").status_code == 409
    assert env.update(chat, "a", project="proj-a", text="taken over").status_code == 409
    assert env.clear(chat, "proj-a").status_code == 409
    assert env.alive() == EVERYTHING
    assert env.memory._records[env.ids["a"]]["text"] == "Project A ships on Fridays."


def test_clear_without_a_project_covers_this_chat_and_says_what_was_kept(env):
    response = env.clear("plain")
    assert response.status_code == 200
    assert response.json() == {"success": True, "deleted": 1, "kept": 1, "memory_count": 1}
    assert env.alive() == EVERYTHING - {"chat"}


def test_clear_in_a_project_covers_the_project_and_chat_and_says_what_was_kept(env):
    response = env.clear("in-a", "proj-a")
    assert response.json() == {"success": True, "deleted": 2, "kept": 1, "memory_count": 1}
    assert env.alive() == EVERYTHING - {"a", "a_chat"}


@pytest.mark.parametrize("chat", [None, "", "   "])
def test_clear_without_a_chat_never_means_everything(env, chat):
    assert env.clear(chat).json()["deleted"] == 0
    assert env.alive() == EVERYTHING


def test_the_store_refuses_to_clear_without_a_chat(env):
    for project in ("", "proj-a"):
        with pytest.raises(ValueError):
            env.memory.clear_scope(project_id=project, thread_id="  ")
    assert env.alive() == EVERYTHING


def test_clear_skips_another_owners_record_in_the_same_chat(env):
    other = env.memory.add_memory_item("Someone else's note.", scope="session", thread_id="plain", owner_id="someone-else")
    before = dict(env.memory._records[other])
    response = env.clear("plain")
    assert response.status_code == 200 and response.json()["deleted"] == 1
    assert env.memory._records[other] == before
    assert env.alive() == EVERYTHING - {"chat"}


def test_a_bulk_delete_with_an_already_deleted_id_deletes_nothing(env):
    assert env.delete("plain", "chat").status_code == 200
    assert env.delete("plain", "chat", "shared").status_code == 409
    assert env.alive() == EVERYTHING - {"chat"}


def test_a_memory_missing_from_the_search_index_is_deleted_and_counted(env):
    from agent.vector_store import VectorStore

    embeddings = SimpleNamespace(embed_documents=lambda texts: [[1.0, 0.0] for _ in texts], embed_query=lambda _t: [1.0, 0.0])
    env.memory.embeddings = embeddings
    env.memory.vector_store = VectorStore.from_texts(["bootstrap"], embeddings, metadatas=[{"bootstrap": True}])
    env.memory.partition_enabled = False
    env.memory.use_faiss = True
    response = env.delete("plain", "shared")
    assert response.status_code == 200 and response.json()["deleted"] == 1
    assert env.clear("plain").json()["deleted"] == 1
    assert env.alive() == EVERYTHING - {"shared", "chat"}
