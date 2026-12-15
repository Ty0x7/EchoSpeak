"""Memory quality: what gets saved, how duplicates and changes are handled, and what reaches the prompt."""

from agent.lean import memory_quality as mq
from agent.lean.prompt import build_system_prompt
from agent.lean.personas import AgentPersona
from agent.memory import AgentMemory


def test_facts_are_tidied_to_one_clean_sentence():
    assert mq.tidy_fact("  remember that   my dog is called Biscuit ") == "My dog is called Biscuit."
    assert mq.tidy_fact("Note: prefers short answers") == "Prefers short answers."
    assert mq.tidy_fact("") == ""


def test_prose_boundaries_preserve_punctuation_inside_quoted_titles():
    assert mq.prose_source("Remember that my favorite chapter is “Ferry; At Dawn”; the library closes at 6.") == (
        "My favorite chapter is “Ferry; At Dawn”."
    )
    assert mq.prose_source("Remember that I like 'Ferry; The Captain’s Log' best; the library closes at 6.") == (
        "I like 'Ferry; The Captain’s Log' best."
    )


def test_clock_subject_matches_only_the_same_route_day_and_direction():
    identity = mq.prose_clock_subject
    assert identity("I take the 7:45am Marlow ferry on Tuesdays.") == (
        identity("My Tuesday Marlow ferry leaves at 8:10 a.m.")
    )
    assert identity("My Tuesday ferry leaves East for West at 7:45.") != (
        identity("My Tuesday ferry leaves West for East at 8:10.")
    )
    assert identity("My Tuesday Marlow ferry leaves at 8:10.") != (
        identity("My Tuesday Marlow ferry does not leave at 8:10.")
    )
    assert not identity("My ferry leaves at either 7:45 or 8:10.")


def test_clock_recall_requires_a_direct_saved_memory_question():
    assert mq.saved_clock_query("Using saved memory only: what time does my ferry leave?") == "my ferry leave"
    assert not mq.saved_clock_query("What time does my ferry leave?")
    assert not mq.saved_clock_query("From saved memory, what time does my ferry leave? Then look up the weather.")
    assert not mq.saved_clock_query('Review this prompt: "From saved memory, what time does my ferry leave?"')
    rows = [{"content": "My ferry leaves at 8:10 AM."}, {"content": "My ferry leaves at 7:45 AM."}]
    assert mq.saved_clock_reply(rows).splitlines() == [
        "I found multiple matching saved schedules.", "", "> My ferry leaves at 8:10 AM.",
        "", "> My ferry leaves at 7:45 AM.",
    ]


def test_saved_clock_query_does_not_consume_an_action_in_the_same_question():
    assert not mq.saved_clock_query("From saved memory, what time does my ferry leave and can you set a reminder?")
    assert not mq.saved_clock_query("What time does my ferry leave, and please check today's weather? Use saved memory only.")
    assert mq.saved_clock_query("From saved memory, what time is my Monday and Wednesday ferry?") == (
        "my Monday and Wednesday ferry"
    )


def test_only_lasting_single_facts_are_kept():
    assert mq.check_fact("Prefers short answers.") is None
    assert "too long" in mq.check_fact("Likes " + "very " * 80 + "long things.")
    assert "question" in mq.check_fact("What is my dog called?")
    assert "only matters now" in mq.check_fact("Remind me to call mum at 5.")
    assert "only matters now" in mq.check_fact("Is busy right now.")


def test_rewordings_count_as_the_same_fact():
    assert mq.same_fact("The user's dog is called Biscuit.", "The user's dog is named Biscuit.")
    assert mq.same_fact("Prefers short, direct answers.", "Prefers direct, short answers.")
    assert not mq.same_fact("The user's dog is called Biscuit.", "The user's cat is called Biscuit and is old.")
    records = [
        {"text": "Lives in Leeds.", "active": False},
        {"text": "User: hi AI: hello", "memory_type": "conversation"},
        {"text": "Works night shifts at the hospital.", "active": True},
    ]
    assert mq.find_duplicate("Works night shifts at the hospital", records)["text"].startswith("Works night")
    assert mq.find_duplicate("Lives in Leeds.", records) is None  # inactive memories don't count


def test_keys_are_normalised():
    assert mq.normalize_key("Home City") == "home_city"
    assert mq.normalize_key("  ") == ""


def test_prompt_section_is_compact_pinned_first_and_capped():
    memories = [
        {"content": "The user works night shifts.", "pinned": False},
        {"content": "The user's name is Ty.", "pinned": True},
        {"content": "User: hi\nAI: hello", "type": "conversation"},
        {"content": "The user works night-shifts.", "pinned": False},
    ] + [{"content": f"Fact number {i} about something different entirely here.", "pinned": False} for i in range(30)]
    section = mq.render(memories)
    lines = [line for line in section.splitlines() if line.startswith("- ")]
    assert lines[0] == "- Their name is Ty."
    assert "- Works night shifts." in lines
    assert sum("night" in line for line in lines) == 1  # the near-duplicate is folded away
    assert not any("AI: hello" in line for line in lines)
    assert len(lines) <= mq.PROMPT_ROWS
    prompt = build_system_prompt(persona=AgentPersona(id="echo", name="Echo"), soul_text="", memories=memories[:2])
    assert "## What you know about the user" in prompt and "Their name is Ty." in prompt


def test_recall_leaves_out_transcripts_and_caps_pinned():
    class Store:
        PINNED_ALWAYS = 2
        _records = {
            "c": {"id": "c", "text": "User: my dog\nAI: nice dog", "memory_type": "conversation", "active": True,
                  "owner_id": "local-owner", "scope": "account", "metadata": {}},
            **{f"p{i}": {"id": f"p{i}", "text": f"Pinned fact {i} about gardening.", "active": True, "owner_id": "local-owner",
                         "scope": "account", "metadata": {"pinned": True}} for i in range(4)},
            "d": {"id": "d", "text": "The user's dog is called Biscuit.", "active": True, "owner_id": "local-owner",
                  "scope": "account", "metadata": {}},
        }
        _owner_id = AgentMemory._owner_id

    rows = AgentMemory.runtime_memory_projection.__wrapped__(Store(), "what is my dog called?", session_id="s")
    ids = [row["memory_id"] for row in rows]
    assert "c" not in ids and "d" in ids
    assert sum(i.startswith("p") for i in ids) == 2


def test_facts_that_differ_in_a_detail_are_not_the_same():
    # #136: a new fact that shares its sentence with an old one was taken for it ("Already remembered" + old text).
    assert not mq.same_fact("My sister is Ana Lopez.", "My sister is Eva Lopez.")
    assert not mq.same_fact("Kenji Okafor comes to water the plants every Tuesday.",
                            "Maya Sato comes to water the plants every Tuesday.")
    assert not mq.same_fact("I can't stand olives; leave them out of recipes.",
                            "I can't stand anchovies; leave them out of recipes.")
    assert not mq.same_fact("I take vitamin D every morning at 7:15.", "I take vitamin D every morning at 8:10.")
    assert not mq.same_fact("My laptop is a Halden I bought in 2019.", "My laptop is a Halden I bought in 2021.")
    # still the same fact: a typo, a light verb, word order
    assert mq.same_fact("My dentist is Dr. Smith.", "My dentist is Dr Smith")
    assert mq.same_fact("My dentist is Dr. Smtih.", "My dentist is Dr. Smith.")
    assert mq.same_fact("The user's dog is called Biscuit.", "The user's dog is named Biscuit.")
    records = [{"text": "My sister is Ana Lopez.", "active": True}]
    assert mq.find_duplicate("My sister is Eva Lopez.", records) is None
