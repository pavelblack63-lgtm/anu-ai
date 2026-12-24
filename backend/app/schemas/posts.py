"""Схемы публикаций, версий и согласования (Этап 7)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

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
    fact_check_status: str | None = None
    fact_check_report: dict[str, Any] | None = None
    fact_check_advice: dict[str, Any] | None = None
    fact_checked_by_id: uuid.UUID | None = None
    fact_checked_at: datetime | None = None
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
    telegram_target: str | None = None
    scheduled_at: datetime | None
    status: str
    invalidated_reason: str | None
    invalidated_at: datetime | None


class PostRevisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    post_id: uuid.UUID
    post_version_id: uuid.UUID
    requested_by_id: uuid.UUID | None
    comment: str | None
    status: str
    created_at: datetime
    addressed_at: datetime | None
    addressed_version_id: uuid.UUID | None


class RevisionReworkJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    revision_id: uuid.UUID
    version_id: uuid.UUID
    status: str
    error: str | None
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class PostOut(BaseModel):
    id: uuid.UUID
    channel_id: uuid.UUID
    rubric_id: uuid.UUID | None
    segment_id: uuid.UUID | None
    title: str
    status: str
    scheduled_at: datetime | None
    revision_comment: str | None = None
    revision_requested_at: datetime | None = None
    revision_requested_by_id: uuid.UUID | None = None
    revision_round: int = 0
    created_by_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    current_version: PostVersionOut | None = None
    approval: ApprovalOut | None = None
    fact_check_required: bool = True
    rework_job: RevisionReworkJobOut | None = None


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


class FactCheckRequest(BaseModel):
    expected_version_id: uuid.UUID
    status: Literal["passed", "blocked"]
    notes: str = Field(min_length=1, max_length=4000)
    no_factual_claims: bool = False
    source_urls: list[Annotated[str, Field(max_length=1024)]] = Field(
        default_factory=list, max_length=30
    )


class FactCheckAdviceRequest(BaseModel):
    expected_version_id: uuid.UUID


class FactFinding(BaseModel):
    claim: str = Field(min_length=1, max_length=2000)
    status: Literal["confirmed", "unconfirmed", "error", "needs_clarification"]
    source: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=4000)
    recommendation: str | None = Field(default=None, max_length=4000)


class FactCheckAdvice(BaseModel):
    status: Literal["approved", "needs_revision", "rejected"]
    findings: list[FactFinding] = Field(max_length=100)
    verdict: str = Field(default="", max_length=4000)


class ApprovalRequest(BaseModel):
    """Версия и адресат, показанные владельцу в Dashboard."""

    expected_version_id: uuid.UUID
    expected_telegram_target: str = Field(min_length=1, max_length=255)


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class RevisionRequest(BaseModel):
    """Запрос на доработку: что именно исправить."""

    comment: str | None = Field(default=None, max_length=2000)


class PublishCheckOut(BaseModel):
    post_id: uuid.UUID
    allowed: bool
    reason: str
