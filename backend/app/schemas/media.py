"""Схемы медиатеки (Этап 6)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

RightsStatus = Literal["owned", "clear", "unclear", "blocked"]


class MediaItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel_id: uuid.UUID
    telegram_message_id: int | None
    kind: str
    source_type: str
    status: str
    rights_status: str | None
    file_name: str | None
    mime_type: str | None
    size_bytes: int | None
    width: int | None
    height: int | None
    sha256: str | None
    local_path: str | None
    author: str | None
    source_url: str | None
    license_name: str | None
    license_url: str | None
    description: str | None
    provider: str | None
    prompt: str | None
    created_at: datetime
    updated_at: datetime


class MediaRightsUpdate(BaseModel):
    rights_status: RightsStatus
    license_name: str | None = Field(default=None, max_length=255)
    license_url: str | None = None
    author: str | None = Field(default=None, max_length=255)
    description: str | None = None
    notes: str | None = None


class MediaUsageDecisionOut(BaseModel):
    allowed: bool
    reason: str
    rights_status: str | None
    has_file: bool


class MediaSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    limit: int = Field(default=10, ge=1, le=30)
    orientation: str | None = Field(default=None, max_length=32)


class MediaSearchResultOut(BaseModel):
    provider: str
    provider_id: str
    source_url: str
    thumbnail_url: str | None = None
    author: str | None = None
    license_name: str | None = None
    license_url: str | None = None
    width: int | None = None
    height: int | None = None
    description: str | None = None


class MediaGenerateRequest(BaseModel):
    channel_id: uuid.UUID
    prompt: str = Field(..., min_length=1, max_length=2000)
    width: int = Field(default=1024, ge=256, le=2048)
    height: int = Field(default=1024, ge=256, le=2048)
