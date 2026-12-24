"""Regression probes: provider keys and purposes must never cross endpoints."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.api.deps import get_embedding_adapter_current, get_llm_adapter_current
from app.core.config import get_settings
from app.services.ai_runtime import build_env_llm_adapter, resolve_llm_adapter
from app.services.model_configs import ModelConfigError, ModelConfigService


@pytest.fixture
def settings(monkeypatch):
    cfg = get_settings()
    for field, value in {
        "secret_key": "test-provider-key-secret-for-unit-test-only",
        "llm_base_url": "https://provider-a.invalid/v1",
        "llm_api_key": "fake-key-a",
        "llm_model_text": "text-a",
        "llm_model_embedding": "embed-a",
        "anymodel_base_url": "https://provider-b.invalid/v1",
        "anymodel_api_key": "fake-key-b",
        "anymodel_text_model": "text-b",
        "anymodel_embedding_model": "embed-b",
    }.items():
        monkeypatch.setattr(cfg, field, value)
    return cfg


def _config(*, base, purpose="text", key=None, provider="custom"):
    return SimpleNamespace(
        provider=provider,
        base_url=base,
        purpose=purpose,
        model=f"db-{purpose}",
        api_key_ciphertext=(
            ModelConfigService.encrypt_key(key)[0] if key else None
        ),
        timeout_seconds=1,
    )


def _mock_configs(monkeypatch, *configs):
    async def list_configs(self, *, purpose=None, enabled=None):
        return [c for c in configs if c.purpose == purpose]

    monkeypatch.setattr(ModelConfigService, "list_configs", list_configs)


async def test_db_endpoint_does_not_borrow_foreign_env_key(settings, monkeypatch):
    config = _config(base="https://other.invalid/v1")
    _mock_configs(monkeypatch, config)

    # The existence of a usable ENV adapter is not permission to silently use it.
    env = build_env_llm_adapter()
    try:
        assert await resolve_llm_adapter(object(), env) is None
        assert await ModelConfigService(object()).text_configuration() == (None, None)
        assert not ModelConfigService().has_usable_key(config)
        # No client may be constructed for a mismatched credential.
        def unexpected(*args, **kwargs):
            pytest.fail("HTTP client constructed for foreign credential")

        monkeypatch.setattr(httpx, "AsyncClient", unexpected)
        assert not (await ModelConfigService().test_connection(config))["ok"]
    finally:
        await env.aclose()


async def test_matching_endpoint_uses_same_key_in_runtime_and_test(settings, monkeypatch):
    config = _config(base="https://provider-a.invalid/v1/")
    _mock_configs(monkeypatch, config)
    adapter = await resolve_llm_adapter(object())
    assert adapter is not None
    assert adapter.api_key == "fake-key-a"
    assert adapter.base_url == "https://provider-a.invalid/v1"
    assert await ModelConfigService(object()).text_configuration() == ("database", "db-text")
    await adapter.aclose()

    requested = AsyncMock(return_value=httpx.Response(200, json={"data": []}))

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        get = requested

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: FakeClient())
    result = await ModelConfigService().test_connection(config)
    assert result["ok"] and result["uses_env_key"]
    requested.assert_awaited_once_with(
        "https://provider-a.invalid/v1/models",
        headers={"Authorization": "Bearer fake-key-a"},
        params={},
    )


async def test_text_and_embeddings_resolve_separately(settings, monkeypatch):
    _mock_configs(
        monkeypatch,
        _config(base="https://text.invalid/v1", key="fake-db-text"),
        _config(base="https://embed.invalid/v1", key="fake-db-embed", purpose="embeddings"),
    )
    text = await get_llm_adapter_current(session=object(), env_llm=None)
    embed = await get_embedding_adapter_current(session=object(), env_llm=None)
    try:
        assert text.api_key == "fake-db-text" and text.base_url == "https://text.invalid/v1"
        assert embed.api_key == "fake-db-embed" and embed.base_url == "https://embed.invalid/v1"
        assert text.text_model == "db-text" and text.embedding_model == ""
        assert embed.embedding_model == "db-embeddings" and embed.text_model == ""
    finally:
        await text.aclose()
        await embed.aclose()


async def test_embeddings_only_db_does_not_become_text_model(settings, monkeypatch):
    _mock_configs(
        monkeypatch,
        _config(base="https://embed.invalid/v1", key="fake-db-embed", purpose="embeddings"),
    )
    env = build_env_llm_adapter()
    assert await resolve_llm_adapter(object(), env) is env
    assert await ModelConfigService(object()).text_configuration() == ("env", "text-b")
    await env.aclose()


async def test_stored_key_must_be_rotated_when_endpoint_changes(settings, monkeypatch):
    config = _config(base="https://provider-a.invalid/v1", key="fake-old-key")
    config.priority = 1
    service = ModelConfigService(object())
    monkeypatch.setattr(service, "get_config", AsyncMock(return_value=config))
    with pytest.raises(ModelConfigError, match="новый API-ключ"):
        await service.update_config("unused-id", base_url="https://other.invalid/v1")
    assert service.decrypt_key(config.api_key_ciphertext) == "fake-old-key"
    assert config.base_url == "https://provider-a.invalid/v1"


async def test_mismatched_known_provider_cannot_borrow_env_key(settings):
    config = _config(base="https://provider-a.invalid/v1", provider="openai")
    assert ModelConfigService()._resolve_key(config) == (None, False)
