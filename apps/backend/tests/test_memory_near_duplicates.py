"""#136: the store must not take a new fact for an old one because the sentences look alike."""
from agent.memory import AgentMemory


def _lexical(monkeypatch):
    def lexical_only(self):
        self.use_faiss = False
        self.embeddings = None
        self.simple_memory = []
    monkeypatch.setattr(AgentMemory, "_select_embeddings", lexical_only)


def test_two_facts_in_the_same_words_but_different_details_are_both_saved(monkeypatch, tmp_path):
    _lexical(monkeypatch)
    memory = AgentMemory(memory_path=str(tmp_path / "memory"))
    # pairs the recall test's store lost on main (difflib ratio 0.94-0.97)
    pairs = [("Sofia Tanaka comes to water the plants every Friday.", "Kofi Tanaka comes to water the plants every Friday."),
             ("I visited Lisbon with Ravi Okafor and loved the old harbour.",
              "I visited Lisbon with Nadia Okafor and loved the old harbour."),
             ("Leila Varga makes the best tacos al pastor I have ever had.",
              "Leila Haddad makes the best tacos al pastor I have ever had.")]
    ids = [memory.add_memory_item(text, memory_type="fact") for pair in pairs for text in pair]
    assert len(set(ids)) == 6 and all(ids)
    texts = {r["text"] for r in memory._records.values() if r.get("active", True)}
    assert {text for pair in pairs for text in pair} <= texts


def test_the_same_fact_with_a_small_slip_is_still_one_memory(monkeypatch, tmp_path):
    _lexical(monkeypatch)
    memory = AgentMemory(memory_path=str(tmp_path / "memory"))
    first = memory.add_memory_item("My dentist is Dr. Smith at the Harbour Clinic.", memory_type="fact")
    again = memory.add_memory_item("My dentist is Dr Smith at the Harbour Clinic", memory_type="fact")
    assert first == again
    assert sum(1 for r in memory._records.values() if r.get("active", True)) == 1
