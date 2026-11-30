"""Тесты настроек провайдеров изображений (§9): шифрование, БД → .env."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.domain.models import AppSetting
from app.services.app_settings import (
    KEY_GEN_API_KEY,
    KEY_SEARCH_API_KEY,
    AppSettingsError,
    AppSettingsService,
)


async def test_secret_stored_encrypted_and_never_returned_raw(db_session):
    service = AppSettingsService(db_session)
    await service.save_image_search(provider="pexels", api_key="pexels-secret-123456")
    await db_session.commit()

    row = await db_session.scalar(select(AppSetting).where(AppSetting.key == KEY_SEARCH_API_KEY))
    assert row is not None
    assert row.is_secret is True
    assert "pexels-secret-123456" not in (row.value or "")

    resolved = await service.image_search()
    assert resolved.provider == "pexels"
    assert resolved.api_key == "pexels-secret-123456"
    assert resolved.api_key_hint == "…3456"
    assert resolved.configured is True
    assert resolved.source == "database"


async def test_env_fallback_when_db_empty(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "image_search_provider", "pexels")
    monkeypatch.setattr(settings, "image_search_api_key", "env-key-abcdefgh")

    resolved = await AppSettingsService(db_session).image_search()
    assert resolved.configured is True
    assert resolved.source == "env"
    assert resolved.api_key_hint == "…efgh"


async def test_nothing_configured_returns_none_source(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "image_search_provider", "")
    monkeypatch.setattr(settings, "image_search_api_key", "")
    monkeypatch.setattr(settings, "anymodel_api_key", "")
    monkeypatch.setattr(settings, "image_generation_api_key", "")

    service = AppSettingsService(db_session)
    search = await service.image_search()
    generation = await service.image_generation()
    assert search.configured is False
    assert search.source == "none"
    assert generation.configured is False
    assert generation.source == "none"


async def test_unknown_provider_rejected(db_session):
    with pytest.raises(AppSettingsError):
        await AppSettingsService(db_session).save_image_search(provider="google", api_key="x" * 10)


async def test_generation_requires_http_base_url(db_session):
    service = AppSettingsService(db_session)
    with pytest.raises(AppSettingsError):
        await service.save_image_generation(base_url="anymodel.org/v1", model="m", api_key=None)
    with pytest.raises(AppSettingsError):
        await service.save_image_generation(
            base_url="https://anymodel.org/v1", model="", api_key=None
        )


async def test_generation_saved_and_resolved(db_session):
    service = AppSettingsService(db_session)
    await service.save_image_generation(
        base_url="https://anymodel.org/v1", model="img-model", api_key="gen-key-987654"
    )
    await db_session.commit()

    resolved = await service.image_generation()
    assert resolved.configured is True
    assert resolved.provider == "anymodel"
    assert resolved.model == "img-model"
    assert resolved.base_url == "https://anymodel.org/v1"
    assert resolved.api_key_hint == "…7654"
    assert resolved.source == "database"

    row = await db_session.scalar(select(AppSetting).where(AppSetting.key == KEY_GEN_API_KEY))
    assert "gen-key-987654" not in (row.value or "")


async def test_empty_value_deletes_setting(db_session):
    service = AppSettingsService(db_session)
    await service.save_image_search(provider="pexels", api_key="pexels-secret-123456")
    await db_session.commit()

    await service.set_value("image_search.provider", None)
    await db_session.commit()

    assert await service.get_value("image_search.provider") is None
