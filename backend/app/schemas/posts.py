"""Схемы публикаций, версий и согласования (Этап 7)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PostVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    post_id: uuid.UUID
    version_number: int
    title: str
    content: str
    telegram_entities: list[Any] | None
    editor_doc: dict[str, Any] | None
    media_ids: list[Any] | None
    content_hash: str
    created_by_id: uuid.UUID | None
    created_at: datetime


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    post_id: uuid.UUID
    post_version_id: uuid.UUID
    approved_by_id: uuid.UUID
    approved_at: datetime
    content_hash: str
    channel_id: uuid.UUID
    scheduled_at: datetime | None
    status: str
    invalidated_reason: str | None
    invalidated_at: datetime | None


class PostOut(BaseModel):
    id: uuid.UUID
    channel_id: uuid.UUID
    rubric_id: uuid.UUID | None
    segment_id: uuid.UUID | None
    title: str
    status: str
    scheduled_at: datetime | None
    created_by_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    current_version: PostVersionOut | None = None
    approval: ApprovalOut | None = None


class PostCreate(BaseModel):
    channel_id: uuid.UUID
    title: str = Field(default="", max_length=255)
    content: str = ""
    telegram_entities: list[Any] | None = None
    editor_doc: dict[str, Any] | None = None
    media_ids: list[uuid.UUID] | None = None
    scheduled_at: datetime | None = None
    rubric_id: uuid.UUID | None = None
    segment_id: uuid.UUID | None = None


class PostUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    content: str | None = None
    telegram_entities: list[Any] | None = None
    editor_doc: dict[str, Any] | None = None
    media_ids: list[uuid.UUID] | None = None


class ScheduleRequest(BaseModel):
    scheduled_at: datetime


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class PublishCheckOut(BaseModel):
    post_id: uuid.UUID
    allowed: bool
    reason: str
