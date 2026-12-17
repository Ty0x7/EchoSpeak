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
