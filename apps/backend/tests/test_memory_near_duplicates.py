"""#136: the store must not take a new fact for an old one because the sentences look alike."""
import pytest

from agent.lean import memory_quality, memory_tidy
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


CLOSE_FACTS = [
    ("The user's manager is called Marie Lindqvist.", "The user's manager is called Maria Lindqvist."),
    ("Has a piano lesson every Tuesday at half past four.", "Has a piano lesson every Thursday at half past four."),
    ("Moves to Austria in the spring to start a new job.", "Moves to Australia in the spring to start a new job."),
    ("The booking reference for the ferry is QX7731B.", "The booking reference for the ferry is QX7713B."),
    ("The user is married to Robin from the choir at work.", "The user was married to Robin from the choir at work."),
    ("По субботам играю на скрипке в парке с Олегом.", "По субботам играю на скрипке в парке с Ольгой."),
]


@pytest.mark.parametrize("old, new", CLOSE_FACTS)
def test_a_new_fact_close_to_a_saved_one_is_saved(monkeypatch, tmp_path, old, new):
    _lexical(monkeypatch)
    memory = AgentMemory(memory_path=str(tmp_path / "memory"))
    assert memory.add_memory_item(old, memory_type="fact") != memory.add_memory_item(new, memory_type="fact")
    assert memory_quality.find_duplicate(new, [{"text": old, "active": True}]) is None


def test_a_saved_fact_in_another_form_is_not_saved_twice():
    for old, new in (("The user prefers short answers.", "prefers short answers"),
                     ("The user's dog is called Biscuit.", "The user's dog is named Biscuit."),
                     ("The user doesn't like coriander.", "Does not like coriander.")):
        assert memory_quality.find_duplicate(new, [{"text": old, "active": True}])


def test_a_corrected_fact_still_replaces_or_flags_the_old_one(monkeypatch, tmp_path):
    _lexical(monkeypatch)
    monkeypatch.setattr(memory_tidy, "_report_path", lambda: tmp_path / "memory-tidy.json")
    for n, (old, new) in enumerate([("Lives in Leeds.", "Lives in York."), CLOSE_FACTS[0]]):
        keyed = AgentMemory(memory_path=str(tmp_path / f"keyed{n}"))
        first = keyed.add_memory_item(old, memory_type="fact", semantic_key="fact")
        second = keyed.add_memory_item(new, memory_type="fact", semantic_key="fact")
        assert (keyed._records[first]["status"], keyed._records[first]["superseded_by"]) == ("superseded", second)
        plain = AgentMemory(memory_path=str(tmp_path / f"plain{n}"))
        ids = {plain.add_memory_item(text, memory_type="fact") for text in (old, new)}
        flagged = memory_tidy.tidy(plain)["flagged"]
        assert [{f["a"]["id"], f["b"]["id"]} for f in flagged] == [ids]
