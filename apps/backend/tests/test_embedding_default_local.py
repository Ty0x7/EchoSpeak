"""Search by meaning must not send memories or documents to a cloud service unless the owner chose that."""
import importlib


def _fresh_config(monkeypatch, **env):
    for name in ("EMBEDDING_PROVIDER", "EMBEDDING_MODEL", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    import config as config_module

    return config_module.Config()


def test_default_embedding_provider_is_local_even_with_an_openai_key(monkeypatch):
    # A cloud-chat user has an OpenAI key; that must not silently start sending memories to api.openai.com.
    cfg = _fresh_config(monkeypatch, OPENAI_API_KEY="sk-test")
    assert cfg.embedding.provider.value not in {"openai"}


def test_openai_embeddings_still_work_when_chosen_explicitly(monkeypatch):
    cfg = _fresh_config(monkeypatch, OPENAI_API_KEY="sk-test", EMBEDDING_PROVIDER="openai")
    assert cfg.embedding.provider.value == "openai"


import pytest


@pytest.mark.parametrize("value", ["off", "local", "none", "fast", "bogus", "OpenAI", " openai", "ONNX", ""])
def test_an_unrecognised_embedding_provider_falls_back_to_local_not_openai(monkeypatch, value):
    cfg = _fresh_config(monkeypatch, OPENAI_API_KEY="sk-test", EMBEDDING_PROVIDER=value)
    assert cfg.embedding.provider.value != "openai"


def test_the_model_default_is_not_openai():
    import config as config_module

    assert config_module.EmbeddingConfig().provider.value != "openai"


def test_with_only_an_openai_key_memory_never_builds_an_openai_embedder(monkeypatch):
    from agent import memory as memory_module

    cfg = _fresh_config(monkeypatch, OPENAI_API_KEY="sk-test", EMBEDDING_PROVIDER="off")
    monkeypatch.setattr(memory_module.config, "embedding", cfg.embedding)
    monkeypatch.setattr(memory_module.config.openai, "api_key", "sk-test")
    built = []
    monkeypatch.setattr(memory_module, "OpenAICompatibleEmbeddings", lambda *a, **k: built.append(a) or object())
    memory = memory_module.AgentMemory.__new__(memory_module.AgentMemory)
    try:
        memory._select_embeddings()
    except Exception:
        pass  # the local branch may need files; only the cloud embedder matters here
    assert built == []
