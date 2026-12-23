"""Memories are indexed again after the search (embedding) model changes (#446).

records.json holds the memories; the vector index is only a way to find them by meaning. These tests use a fake
embedder, so no model or server runs. It treats a few words as synonyms: "feline" finds a memory about a cat only
through the vectors, never through keyword recall.
"""
from __future__ import annotations

import json
import shutil
import threading
import zlib

import numpy as np
import pytest

from agent import embeddings, vector_store
from agent.memory import AgentMemory
from agent.vector_store import VectorStore
from config import config

SYNONYMS = {"feline": "cat", "automobile": "car", "beverage": "tea"}
FACTS = ["The cat is called Miso", "The car is a blue estate", "Green tea in the morning"]


class FakeModel:
    """Words become fixed random directions that depend on the model's name, so two models never agree."""

    def __init__(self, name: str, dim: int):
        self.name, self.dim = name, dim
        self.embedded: list[str] = []
        self.fail_after = None  # texts it still accepts before it goes away
        self.refuses = ""
        self.gate = None

    def _vector(self, text):
        out = np.zeros(self.dim)
        for word in str(text).lower().split():
            word = SYNONYMS.get(word, word)
            out += np.random.default_rng(zlib.crc32(f"{self.name}:{word}".encode())).normal(size=self.dim)
        return (out / (np.linalg.norm(out) or 1.0)).tolist()

    def embed_documents(self, texts):
        if self.gate is not None:
            assert self.gate.wait(20)
        if self.refuses and any(self.refuses in text for text in texts):
            raise RuntimeError("input is too large")
        if self.fail_after is not None:
            if self.fail_after < len(texts):
                self.fail_after = 0
                raise ConnectionError("the embedding server is gone")
            self.fail_after -= len(texts)
        self.embedded.extend(texts)
        return [self._vector(text) for text in texts]

    def embed_query(self, text):
        if self.fail_after == 0:
            raise ConnectionError("the embedding server is gone")
        return self._vector(text)


@pytest.fixture
def use(monkeypatch):
    monkeypatch.setattr(config, "memory_partition_enabled", False, raising=False)
    monkeypatch.setattr(config, "file_memory_enabled", False, raising=False)
    monkeypatch.setattr(config.embedding, "provider", "local", raising=False)

    def choose(model):
        monkeypatch.setattr(embeddings, "local_embeddings", lambda: (
            model, {"available": True, "provider": "onnx_local", "model": model.name, "detail": "Ready"}))
        return model
    return choose


def settle(memory):
    """Wait for the background re-index, if this start needed one."""
    thread = getattr(memory, "_reindex_thread", None)
    if thread is not None:
        thread.join(20)
        assert not thread.is_alive()
    return memory


def retry(memory):
    """The next use of memory after the pause between attempts."""
    memory._reindex_retry_at = 0.0
    memory.retrieve_relevant("anything")
    return settle(memory)


def fill(folder, facts=FACTS, **kwargs):
    memory = settle(AgentMemory(str(folder)))
    return [memory.add_memory_item(text, memory_type="fact", exact_duplicate=True, **kwargs) for text in facts]


def records(folder):
    """The saved memories without index_state, which describes the index and not the memory."""
    saved = json.loads((folder / "records.json").read_text(encoding="utf-8"))["records"]
    return {key: {k: v for k, v in row.items() if k != "index_state"} for key, row in saved.items()}


def assert_indexed(folder, model, expected):
    """The saved index holds exactly these memories, once each, in this model's vectors."""
    store = VectorStore.load_local(folder, model)
    rows = [i for i, doc in enumerate(store.docs) if not doc.metadata.get("bootstrap")]
    assert sorted(store.ids[i] for i in rows) == sorted(expected)
    assert store.dim == model.dim
    for i in rows:
        assert np.allclose(store.vectors[i], model._vector(store.docs[i].page_content), atol=1e-5)


def found(memory, query, k=1, **kwargs):
    return [doc.page_content for doc in memory.retrieve_relevant(query, k=k, **kwargs)]


@pytest.mark.parametrize("new", [FakeModel("new", 128), FakeModel("new", 256)], ids=["other size", "same size"])
def test_a_changed_model_indexes_every_memory_again(tmp_path, use, new):
    use(FakeModel("old", 256))
    ids = fill(tmp_path)
    before = records(tmp_path)

    use(new)
    memory = settle(AgentMemory(str(tmp_path)))
    assert_indexed(tmp_path, new, ids)
    assert found(memory, "feline") == [FACTS[0]] and found(memory, "automobile") == [FACTS[1]]
    assert records(tmp_path) == before


def test_the_same_model_is_left_alone(tmp_path, use):
    model = use(FakeModel("old", 256))
    fill(tmp_path)
    files = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    model.embedded.clear()

    memory = settle(AgentMemory(str(tmp_path)))
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == files
    assert set(model.embedded) <= {"bootstrap", FACTS[-1]}  # a sample to compare, not the memories
    assert found(memory, "feline") == [FACTS[0]]


@pytest.mark.parametrize("dim", [128, 256], ids=["other size", "same size"])
def test_partitions_are_indexed_again_and_a_write_keeps_the_old_memories(tmp_path, use, monkeypatch, dim):
    monkeypatch.setattr(config, "memory_partition_enabled", True, raising=False)
    use(FakeModel("old", 256))
    one = fill(tmp_path, FACTS[:2], thread_id="one")
    two = fill(tmp_path, FACTS[2:], thread_id="two")
    before = records(tmp_path)

    new = use(FakeModel("new", dim))
    memory = settle(AgentMemory(str(tmp_path)))
    assert records(tmp_path) == before
    one.append(memory.add_memory_item("The bike is red", memory_type="fact", thread_id="one"))
    assert_indexed(memory._namespace_dir("general", "one"), new, one)
    assert_indexed(memory._namespace_dir("general", "two"), new, two)
    assert found(memory, "feline", thread_id="one") == [FACTS[0]]


def test_switching_the_model_in_settings_covers_partitions(tmp_path, use, monkeypatch):
    monkeypatch.setattr(config, "memory_partition_enabled", True, raising=False)
    use(FakeModel("old", 256))
    ids = fill(tmp_path, thread_id="one")
    memory = settle(AgentMemory(str(tmp_path)))
    new = use(FakeModel("new", 256))
    assert memory.switch_embeddings()["indexed"] == 3
    assert_indexed(memory._namespace_dir("general", "one"), new, ids)


@pytest.mark.parametrize("restart", [False, True], ids=["same process", "after a restart"])
def test_a_server_that_goes_away_part_way_is_picked_up_later(tmp_path, use, restart):
    facts = [f"Fact number{i} about topic{i}" for i in range(40)] + FACTS
    use(FakeModel("old", 256))
    ids = fill(tmp_path, facts)
    before = records(tmp_path)

    new = use(FakeModel("new", 128))
    new.fail_after = 20
    memory = settle(AgentMemory(str(tmp_path)))
    assert records(tmp_path) == before
    assert found(memory, "Miso") == [FACTS[0]]  # keyword recall
    late = memory.add_memory_item("The bike is red", memory_type="fact")
    assert late and found(memory, "bike") == ["The bike is red"]

    new.fail_after = None
    memory = settle(AgentMemory(str(tmp_path))) if restart else retry(memory)
    assert_indexed(tmp_path, new, [*ids, late])
    assert found(memory, "feline") == [FACTS[0]]


@pytest.mark.parametrize("name", [vector_store.VECTORS, vector_store.STORE])
def test_a_crash_while_saving_the_new_index_is_recovered(tmp_path, use, monkeypatch, name):
    use(FakeModel("old", 256))
    ids = fill(tmp_path)
    before = records(tmp_path)
    new = use(FakeModel("new", 128))
    real = vector_store.atomic_replace

    def crash(source, target):
        if target == tmp_path / name:
            raise OSError("simulated crash")
        return real(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(vector_store, "atomic_replace", crash)
        settle(AgentMemory(str(tmp_path)))
    memory = settle(AgentMemory(str(tmp_path)))
    assert_indexed(tmp_path, new, ids)
    assert records(tmp_path) == before and found(memory, "feline") == [FACTS[0]]


def test_starting_and_chatting_do_not_wait_for_it(tmp_path, use):
    use(FakeModel("old", 256))
    ids = fill(tmp_path)
    new = use(FakeModel("new", 128))
    new.gate = threading.Event()
    result = {}

    def session():
        memory = result["memory"] = AgentMemory(str(tmp_path))
        result["recall"] = found(memory, "Miso")
        result["added"] = memory.add_memory_item("The bike is red", memory_type="fact")
        memory.update_item(ids[1], text="The car is a green estate")
        memory.delete_items([ids[2]])

    worker = threading.Thread(target=session, daemon=True)
    worker.start()
    worker.join(10)
    try:
        assert not worker.is_alive(), "memory waited for the re-index"
        assert result["recall"] == [FACTS[0]]
    finally:
        new.gate.set()
    memory = settle(result["memory"])
    # What changed while it ran is in the finished index.
    assert_indexed(tmp_path, new, [ids[0], ids[1], result["added"]])
    assert found(memory, "automobile") == ["The car is a green estate"]


def test_an_old_backup_without_records_keeps_its_memories(tmp_path, use):
    """Before records.json the index was the only copy: read its text before replacing its vectors."""
    old = use(FakeModel("old", 256))
    folder = tmp_path / "memory"
    VectorStore.from_texts(["bootstrap", *FACTS], old, ids=["boot", "a", "b", "c"], metadatas=[
        {"bootstrap": True}, {"type": "fact"}, {"type": "fact"}, {"type": "fact"}]).save_local(folder)
    new = use(FakeModel("new", 128))
    memory = settle(AgentMemory(str(folder)))
    assert {key: row["text"] for key, row in records(folder).items()} == dict(zip("abc", FACTS))
    assert_indexed(folder, new, "abc")
    assert found(memory, "feline") == [FACTS[0]]


def test_restoring_a_backup_from_the_old_model_indexes_it_again(tmp_path, use):
    live, backup = tmp_path / "live", tmp_path / "backup"
    use(FakeModel("old", 256))
    ids = fill(live)
    shutil.copytree(live, backup)
    new = use(FakeModel("new", 128))
    settle(AgentMemory(str(live))).add_memory_item("Written after the backup", memory_type="fact")
    shutil.rmtree(live)
    shutil.copytree(backup, live)
    settle(AgentMemory(str(live)))
    assert_indexed(live, new, ids)


def test_an_index_whose_files_do_not_match_is_built_from_the_records(tmp_path, use):
    """A copy taken while memory was being saved can hold vectors and texts of different ages."""
    model = use(FakeModel("old", 256))
    ids = fill(tmp_path)
    np.save(tmp_path / vector_store.VECTORS, np.zeros((1, 256), dtype=np.float32))
    settle(AgentMemory(str(tmp_path)))
    assert_indexed(tmp_path, model, ids)


def test_one_text_the_model_refuses_does_not_hold_up_the_rest(tmp_path, use):
    use(FakeModel("old", 256))
    ids = fill(tmp_path)
    new = use(FakeModel("new", 128))
    new.refuses = "estate"
    memory = settle(AgentMemory(str(tmp_path)))
    assert_indexed(tmp_path, new, [ids[0], ids[2]])
    assert FACTS[1] in found(memory, "estate", k=3)  # still there, by keyword
    assert memory._records[ids[1]]["index_state"] == "failed"


def test_recall_falls_back_to_keywords_when_the_embedder_goes_away(tmp_path, use):
    model = use(FakeModel("old", 256))
    fill(tmp_path)
    memory = settle(AgentMemory(str(tmp_path)))
    model.fail_after = 0
    assert found(memory, "Miso") == [FACTS[0]]


def test_a_failed_rebuild_keeps_the_index_that_works(tmp_path, use):
    model = use(FakeModel("old", 256))
    ids = fill(tmp_path)
    memory = settle(AgentMemory(str(tmp_path)))
    model.fail_after = 0
    assert memory.rebuild_faiss_from_canonical()["ok"] is False
    model.fail_after = None
    ids.append(memory.add_memory_item("The bike is red", memory_type="fact"))
    assert_indexed(tmp_path, model, ids)
