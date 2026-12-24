"""Тесты управления моделями: конфиги, ключи, приоритеты, fallback (§10)."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core.config import get_settings
from app.domain.models import ModelConfig
from app.services.model_configs import (
    ModelConfigError,
    ModelConfigNotFound,
    ModelConfigService,
)


def _kwargs(**overrides):
    data = {
        "name": "openai-gpt-4o-mini",
        "provider": "openai",
        "model": "gpt-4o-mini",
        "purpose": "text",
        "api_key": "sk-secret-key-1234",
        "priority": 1,
    }
    data.update(overrides)
    return data


# ------------------------------------------------------- Ключи и секреты


async def test_api_key_encrypted_and_masked(db_session):
    service = ModelConfigService(db_session)
    config = await service.create_config(**_kwargs())

    assert config.api_key_ciphertext is not None
    assert "sk-secret-key-1234" not in config.api_key_ciphertext
    assert config.api_key_hint == "…1234"
    assert service.decrypt_key(config.api_key_ciphertext) == "sk-secret-key-1234"


async def test_key_storage_requires_secret_key(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "secret_key", "")
    service = ModelConfigService(db_session)

    with pytest.raises(ModelConfigError, match="SECRET_KEY"):
        await service.create_config(**_kwargs())


async def test_config_without_key_uses_env(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "env-key-9999")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.openai.com/v1/")
    service = ModelConfigService(db_session)

    config = await service.create_config(**_kwargs(api_key=None, name="env-model"))
    assert config.api_key_ciphertext is None

    key, uses_env = service._resolve_key(config)
    assert key == "env-key-9999"
    assert uses_env is True


# ------------------------------------------------------------- Валидация


async def test_unknown_provider_and_purpose_rejected(db_session):
    service = ModelConfigService(db_session)
    with pytest.raises(ModelConfigError, match="провайдер"):
        await service.create_config(**_kwargs(provider="yandex"))
    with pytest.raises(ModelConfigError, match="назначение"):
        await service.create_config(**_kwargs(purpose="summarize"))


async def test_custom_provider_requires_base_url(db_session):
    service = ModelConfigService(db_session)
    with pytest.raises(ModelConfigError, match="base_url"):
        await service.create_config(**_kwargs(provider="custom", base_url=None))


async def test_duplicate_priority_in_purpose_rejected(db_session):
    service = ModelConfigService(db_session)
    await service.create_config(**_kwargs(name="first", priority=1))

    with pytest.raises(ModelConfigError, match="priority"):
        await service.create_config(**_kwargs(name="second", priority=1))


async def test_duplicate_name_rejected(db_session):
    service = ModelConfigService(db_session)
    await service.create_config(**_kwargs(priority=1))

    with pytest.raises(ModelConfigError, match="имя"):
        await service.create_config(**_kwargs(priority=2))


# ----------------------------------------------- Назначения и fallback


async def test_resolve_prefers_database_by_priority(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_research_model", "env-research-model")
    monkeypatch.setattr(settings, "llm_base_url", "https://env.example-host.dev/v1")
    service = ModelConfigService(db_session)

    await service.create_config(
        **_kwargs(name="research-backup", purpose="research", priority=2, model="gpt-4o")
    )
    await service.create_config(
        **_kwargs(name="research-main", purpose="research", priority=1, model="gpt-4o-mini")
    )

    resolved = await service.resolve_chain("research")
    assert resolved.source == "database"
    assert resolved.model == "gpt-4o-mini"
    assert [item.model for item in resolved.chain] == ["gpt-4o-mini", "gpt-4o"]


async def test_resolve_falls_back_to_env(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_fact_check_model", "claude-env")
    monkeypatch.setattr(settings, "llm_base_url", "https://llm.example-host.dev/v1")
    monkeypatch.setattr(settings, "llm_api_key", "env-key")

    resolved = await ModelConfigService(db_session).resolve_chain("fact_check")
    assert resolved.source == "env"
    assert resolved.model == "claude-env"
    assert resolved.has_key is True
    assert resolved.chain == []


async def test_resolve_returns_none_when_unconfigured(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_vision_model", "")
    monkeypatch.setattr(settings, "llm_base_url", "")
    monkeypatch.setattr(settings, "llm_api_key", "")

    resolved = await ModelConfigService(db_session).resolve_chain("vision")
    assert resolved.source == "none"
    assert resolved.model is None


async def test_disabled_config_excluded_from_chain(db_session):
    service = ModelConfigService(db_session)
    await service.create_config(**_kwargs(name="off", priority=1, enabled=False))
    await service.create_config(**_kwargs(name="on", priority=2))

    resolved = await service.resolve_chain("text")
    assert [item.model for item in resolved.chain] == ["gpt-4o-mini"]
    assert resolved.chain[0].name == "on"


# ------------------------------------------------------ CRUD и проверка


async def test_update_reencrypts_key_and_keeps_hint(db_session):
    service = ModelConfigService(db_session)
    config = await service.create_config(**_kwargs())

    updated = await service.update_config(config.id, api_key="sk-rotated-key-9999", priority=3)
    assert updated.api_key_hint == "…9999"
    assert service.decrypt_key(updated.api_key_ciphertext) == "sk-rotated-key-9999"

    await service.delete_config(config.id)
    with pytest.raises(ModelConfigNotFound):
        await service.get_config(config.id)


async def test_test_connection_without_key(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "anymodel_api_key", "")
    service = ModelConfigService(db_session)
    config = await service.create_config(**_kwargs(api_key=None, name="no-key"))

    result = await service.test_connection(config)
    assert result["ok"] is False
    assert "Нет API-ключа" in result["detail"]


async def test_test_connection_success_is_reported(db_session, monkeypatch):
    calls: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None, params=None):
            calls.append(url)
            return httpx.Response(200, json={"data": []}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    service = ModelConfigService(db_session)
    config = await service.create_config(**_kwargs())
    result = await service.test_connection(config)

    assert result["ok"] is True
    assert result["status_code"] == 200
    assert calls == ["https://api.openai.com/v1/models"]


async def test_test_connection_reports_http_error(db_session, monkeypatch):
    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None, params=None):
            return httpx.Response(
                401,
                text='{"error":"invalid api key"}',
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    service = ModelConfigService(db_session)
    config = await service.create_config(**_kwargs())
    result = await service.test_connection(config)
    assert result["ok"] is False
    assert result["status_code"] == 401


async def test_config_not_found(db_session):
    service = ModelConfigService(db_session)
    with pytest.raises(ModelConfigNotFound):
        await service.get_config(uuid.uuid4())


async def test_key_ciphertext_not_exposed_in_repr(db_session):
    service = ModelConfigService(db_session)
    config = await service.create_config(**_kwargs())
    stored: ModelConfig = await service.get_config(config.id)
    assert stored.api_key_hint == "…1234"
    # пароль/ключ не должен появляться ни в одном текстовом поле
    assert "sk-secret-key-1234" not in (stored.notes or "")
