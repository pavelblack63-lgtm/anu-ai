"""Схемы Publishing Engine (Этап 9)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class PublishJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    post_id: uuid.UUID
    approval_id: uuid.UUID | None
    channel_id: uuid.UUID
    telegram_target: str | None = None
    content_hash: str
    status: str
    attempt: int
    telegram_message_id: int | None
    response: dict[str, Any] | None
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class PublishingStatusOut(BaseModel):
    configured: bool
    token_configured: bool
    channel_configured: bool
    token_hint: str | None = None
    channel: str | None = None
    source: str = "none"


class ResolvePublishRequest(BaseModel):
    outcome: Literal["published", "failed"]
    telegram_message_id: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=1000)
