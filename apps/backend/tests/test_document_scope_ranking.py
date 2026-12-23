"""A chat or project finds its own document however many passages other projects hold."""
from __future__ import annotations

import hashlib

import numpy as np
import pytest

from agent.document_store import DocumentStore
from config import config

QUESTION = "what is the notice period for this lease"
OWN = "Rental contract, Oak Street 9. Either side may end the contract; the notice period is two months."


class WordEmbeddings:
    def embed_query(self, text):
        vector = np.zeros(64)
        for word in text.lower().split():
            vector[int(hashlib.md5(word.strip(".,;?").encode()).hexdigest(), 16) % 64] += 1
        return (vector / (np.linalg.norm(vector) or 1)).tolist()

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


@pytest.fixture(params=["hybrid", "vector", "graph"])
def store(request, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "doc_hybrid_enabled", request.param != "vector")
    monkeypatch.setattr(config, "doc_graph_enabled", request.param == "graph")
    monkeypatch.setattr(config, "doc_rerank_enabled", False)
    made = DocumentStore(WordEmbeddings(), str(tmp_path / "index"), str(tmp_path / "documents.json"))
    crowd = "\n\n".join(
        f"Lease {i}. What is the notice period for this lease: the notice period for this lease is {i % 6 + 1} months. "
        + " ".join(f"w{i}x{j}" for j in range(110)) for i in range(120))
    made.add_document("all-leases.txt", crowd, project_id="A")
    assert made._docs and len(made._chunks) >= 100
    return made


def found(store, **scope):
    context, sources = store.query(QUESTION, k=5, **scope)
    return context, {source["filename"] for source in sources}


@pytest.mark.parametrize("own, scope", [
    ({"project_id": "B"}, {"project_id": "B"}),
    ({"session_id": "chat"}, {"session_id": "chat"}),
    ({}, {"session_id": "chat"}),
])
def test_a_document_is_found_beside_another_projects_large_one(store, own, scope):
    store.add_document("my-lease.txt", OWN, **own)
    context, names = found(store, **scope)
    assert names == {"my-lease.txt"} and "two months" in context


def test_other_projects_and_chats_stay_out(store):
    store.add_document("my-lease.txt", OWN, project_id="B")
    store.add_document("chat-lease.txt", OWN, session_id="chat")
    assert found(store, project_id="A")[1] == {"all-leases.txt"}
    assert found(store, project_id="B")[1] == {"my-lease.txt"}
    assert found(store, session_id="chat")[1] == {"chat-lease.txt"}
    assert found(store, session_id="elsewhere") == ("", set())
    assert found(store, project_id="C") == ("", set())


def test_the_best_passages_of_the_project_come_first(store):
    store.add_document("unrelated.txt", "Bread needs flour, water, salt and time.", project_id="B")
    store.add_document("my-lease.txt", OWN, project_id="B")
    _context, sources = store.query(QUESTION, k=1, project_id="B")
    assert [source["filename"] for source in sources] == ["my-lease.txt"]


def test_graph_expansion_reaches_the_projects_own_passage(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "doc_graph_enabled", True)
    monkeypatch.setattr(config, "doc_hybrid_enabled", False)
    made = DocumentStore(WordEmbeddings(), str(tmp_path / "index"), str(tmp_path / "documents.json"))
    for i in range(20):
        made.add_document(f"a{i}.txt", f"Marlowe Harbour report {i}.", project_id="A")
    made.add_document("b.txt", "Marlowe Harbour closes at six.", project_id="B")
    made._build_graph_index(made._chunks)
    expanded = made._expand_with_graph([], "When does Marlowe Harbour close?", lambda doc: doc.metadata["project_id"] == "B")
    assert [doc.metadata["filename"] for doc in expanded] == ["b.txt"]
