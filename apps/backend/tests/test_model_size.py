"""How a local model's size is read from its name, and the Chat profile that follows (#334).

A mixture-of-experts name gives two counts: "Qwen4-35B-A3B" is 35B in total with 3B active per token. The
size that decides the profile is the total. Lab, campaign c1 (#334): the same file served as `Qwen4-35B` (full)
and `Qwen4-35B-A3B` (compact) passed 18 of 18 vs 16 of 18 tasks, median 16.4 vs 20.4 s per task, 2 runs each.
"""
import pytest

from agent.lean import chat_run


@pytest.mark.parametrize("model, billions, profile", [
    # Mixture of experts: the total counts, the A<n>B token is the active count.
    ("Qwen4-35B-A3B", 35.0, "full"),
    ("qwen3-30b-a3b", 30.0, "full"),
    ("qwen3:30b-a3b-instruct-2507-q4_K_M", 30.0, "full"),
    ("Qwen3-235B-A22B", 235.0, "full"),
    # Unchanged: dense models, version numbers that aren't sizes, effective sizes, names with no size.
    ("qwen3.5:9b", 9.0, "compact"),
    ("Nanbeige4.3-3B", 3.0, "compact"),
    ("Ternary-Bonsai-2.5-27B", 27.0, "full"),
    ("google/gemma-3n-e4b", 4.0, "compact"),
    ("google/gemma-4-e4b", 4.0, "compact"),
    ("llama-3.2-3b-instruct", 3.0, "compact"),
    ("llava13b", 13.0, "full"),
    ("my-custom-model", None, "full"),
    ("Qwen4-35B", 35.0, "full"),
])
def test_size_and_profile_from_the_model_name(model, billions, profile):
    assert chat_run.model_billions(model) == billions
    assert chat_run.profile_for(model, local=True) == profile


def test_a_name_that_gives_only_the_active_count_keeps_it():
    # No total to prefer: the only size the name states is used, as before.
    assert chat_run.model_billions("tiny-moe-a3b") == 3.0


def test_api_models_stay_full_whatever_the_name_says():
    assert chat_run.profile_for("qwen3-30b-a3b", local=False) == "full"
    assert chat_run.profile_for("qwen3.5:9b", local=False) == "full"
