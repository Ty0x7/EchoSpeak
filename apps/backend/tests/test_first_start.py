"""The first start: who sees setup, which model a PC is offered, and downloads that stop, go on and explain themselves."""
from __future__ import annotations

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from agent import first_start, local_model_setup
from api.routes import onboarding


@pytest.fixture
def person(monkeypatch, tmp_path):
    """A made-up person: set ``chats`` and ``settings``, then start the backend."""
    who = SimpleNamespace(chats=False, settings=False)
    monkeypatch.setattr(onboarding, "STATE_PATH", tmp_path / "onboarding.json")
    monkeypatch.setattr(onboarding, "_has_chats", lambda: who.chats)
    monkeypatch.setattr(onboarding, "_has_settings", lambda: who.settings)
    return who


def test_a_new_person_sees_setup_even_when_a_model_is_picked_for_them(person):
    onboarding.begin()
    person.settings = True      # the automatic pick of a running model, or a choice made half-way
    onboarding.begin()          # and the next start
    assert onboarding.status()["show"]


def test_someone_with_settings_never_sees_setup_not_even_after_deleting_their_chats(person):
    person.settings = True
    onboarding.begin()
    assert not onboarding.status()["show"]
    onboarding.progress(onboarding.Progress(status="in_progress", step=1))      # opened again from Settings, and closed
    assert not onboarding.status()["show"]


def test_someone_who_skipped_the_app_setup_by_chatting_is_not_asked_later(person):
    onboarding.begin()
    person.chats = True
    onboarding.begin()
    person.chats = False
    assert not onboarding.status()["show"]


def test_setup_goes_on_where_it_was_and_an_old_record_starts_at_the_first_step(person):
    onboarding.begin()
    onboarding.progress(onboarding.Progress(status="in_progress", step=2))
    assert (onboarding.status()["show"], onboarding.status()["step"]) == (True, 2)
    onboarding.STATE_PATH.write_text(json.dumps({"status": "in_progress", "step": 4, "version": 1}), encoding="utf-8")
    assert (onboarding.status()["show"], onboarding.status()["step"]) == (True, 0)


def pc(card=0.0, ram=16.0, disk=200.0):
    return {"system": "Linux", "card": {"name": "Card", "gb": card} if card else None, "ram_gb": ram, "disk_free_gb": disk}


@pytest.mark.parametrize("computer, label", [
    (pc(card=8, ram=15.5), "Qwen 3.5 9B"),
    (pc(ram=15.5), "Qwen 3.5 4B"),              # no graphics card
    (pc(card=4, ram=7.6), "Qwen 3.5 4B"),
    (pc(ram=7.6), "Qwen 3.5 2B"),
    (pc(card=24, ram=62, disk=9), "Qwen 3.5 4B"),   # a small disk takes a smaller model, not a full disk
])
def test_the_download_fits_the_pc(computer, label):
    assert first_start.best_download(computer)[0]["label"] == label


@pytest.mark.parametrize("computer, reason", [(pc(ram=3.8), "too little memory"), (pc(card=8, disk=4), "free disk space")])
def test_a_pc_that_cannot_run_one_gets_a_reason_instead_of_a_download(computer, reason):
    model, why = first_start.best_download(computer)
    assert model is None and reason in why


def test_a_model_already_there_is_offered_and_one_too_big_is_not_put_first():
    def row(name, size, loaded=False):
        return {"model": name, "size_gb": size, "loaded": loaded}

    here = [row("huge", 40), row("small", 2), row("good", 6)]
    assert first_start.best_here(here, pc(card=8))["model"] == "good"
    assert first_start.best_here(here + [row("open", 5, True)], pc(card=8))["model"] == "open"
    assert first_start.best_here(here, pc(card=8), saved="huge")["model"] == "huge"
    assert first_start.best_here([], pc()) is None


def pull(monkeypatch, lines):
    """Run a download against a made-up Ollama that answers with these lines."""
    class Response:
        def raise_for_status(self):
            pass

        def iter_lines(self):
            yield from (json.dumps(line() if callable(line) else line) for line in lines)

    class Client:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        @contextmanager
        def stream(self, *_args, **_kwargs):
            yield Response()

    monkeypatch.setattr(local_model_setup.httpx, "Client", Client)
    job = {"id": "one", "provider": "ollama", "model": "qwen3.5:9b", "base_url": "http://localhost:1", "status": "downloading",
           "progress": 0.0, "detail": ""}
    monkeypatch.setattr(local_model_setup, "_JOBS", {"one": job})
    return job


def test_a_download_can_be_stopped_and_the_bar_never_jumps_back_for_a_small_part(monkeypatch):
    seen = []
    job = pull(monkeypatch, [{"status": "pulling", "total": 1000, "completed": 900}, {"status": "pulling", "total": 5, "completed": 1},
                             lambda: seen.append(job["progress"]) or local_model_setup.cancel("one") and {"status": "pulling"},
                             {"status": "success"}])
    local_model_setup._download(job, {})
    assert seen == [0.9]
    assert job["status"] == "stopped" and "continues" in job["detail"]


@pytest.mark.parametrize("error, words", [
    ("pull model manifest: dial tcp: lookup registry.example: no such host", "No internet connection"),
    ("write /models/blob: no space left on device", "disk is full"),
])
def test_a_failed_download_says_what_to_do(monkeypatch, error, words):
    job = pull(monkeypatch, [{"error": error}])
    local_model_setup._download(job, {})
    assert job["status"] == "failed" and words in job["detail"] and "try again" in job["detail"]


def test_offline_mode_refuses_the_download(monkeypatch):
    from agent import privacy

    monkeypatch.setattr(privacy, "mode", lambda: "offline")
    monkeypatch.setattr(local_model_setup, "_JOBS", {})
    with pytest.raises(privacy.PrivacyBlocked, match="Offline mode"):
        local_model_setup.start("ollama", "qwen3.5:9b")
    assert local_model_setup.current_job() is None


def test_pictures_are_offered_only_when_this_build_has_them(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "agent.local_images", None)     # as in a build without it
    assert all(row["id"] != "pictures" for row in first_start.extras())
