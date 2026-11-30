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
