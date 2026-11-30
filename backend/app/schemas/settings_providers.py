"""Схемы настроек AI-провайдеров из UI (§9)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ImageSearchStatusOut(BaseModel):
    configured: bool
    provider: str | None
    provider_label: str | None
    api_key_hint: str | None
    source: str


class ImageGenerationStatusOut(BaseModel):
    configured: bool
    provider: str | None
    base_url: str | None
    model: str | None
    api_key_hint: str | None
    source: str


class LlmStatusOut(BaseModel):
    configured: bool
    source: str
    purposes: dict[str, str]


class ProvidersStatusOut(BaseModel):
    image_search: ImageSearchStatusOut
    image_generation: ImageGenerationStatusOut
    llm: LlmStatusOut
    available_image_search_providers: dict[str, str]


class ImageSearchUpdateIn(BaseModel):
    """provider обязателен; api_key=None означает «не менять сохранённый»."""

    provider: Literal["pexels"]
    api_key: str | None = Field(default=None, min_length=8, max_length=256)


class ImageGenerationUpdateIn(BaseModel):
    base_url: str = Field(min_length=8, max_length=256)
    model: str = Field(min_length=1, max_length=128)
    api_key: str | None = Field(default=None, min_length=8, max_length=256)


class ProviderTestOut(BaseModel):
    ok: bool
    detail: str
    status_code: int | None = None
    latency_ms: int | None = None
    results: int = 0


class TelegramUpdateIn(BaseModel):
    """None — поле не менять; пустая строка — удалить настройку."""

    bot_token: str | None = Field(default=None, max_length=256)
    owner_user_id: int | None = Field(default=None, ge=0)
    dashboard_url: str | None = Field(default=None, max_length=256)
    bot_username: str | None = Field(default=None, max_length=64)


class TelegramSettingsOut(BaseModel):
    configured: bool
    bot_token_hint: str | None
    bot_username: str | None
    owner_user_id: int | None
    owner_configured: bool
    dashboard_url: str | None
    source: str


class PublishingUpdateIn(BaseModel):
    token: str | None = Field(default=None, max_length=256)
    channel: str | None = Field(default=None, max_length=128)


class PublishingSettingsOut(BaseModel):
    configured: bool
    token_hint: str | None
    channel: str | None
    source: str
