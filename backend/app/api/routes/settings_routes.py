"""Публичные настройки (без секретов) для фронтенда."""

from __future__ import annotations

from fastapi import APIRouter

from app.core.config import get_settings
from app.schemas.auth import PublicSettingsOut

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get(
    "/public",
    response_model=PublicSettingsOut,
    summary="Безопасные флаги конфигурации",
)
async def public_settings() -> PublicSettingsOut:
    settings = get_settings()
    return PublicSettingsOut(
        environment=settings.environment,
        auth_required=settings.auth_required,
        hermes_enabled=settings.hermes_enabled,
        llm_configured=bool(settings.llm_base_url and settings.llm_api_key),
        image_search_configured=bool(
            settings.image_search_provider and settings.image_search_api_key
        ),
        image_generation_configured=bool(
            settings.image_generation_provider and settings.image_generation_api_key
        ),
        telegram_bot_configured=bool(settings.telegram_bot_enabled and settings.telegram_bot_token),
        publishing_configured=bool(
            settings.publishing_enabled
            and settings.telegram_publish_token
            and settings.telegram_publish_channel
        ),
    )
