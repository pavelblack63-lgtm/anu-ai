"""Схемы аналитики и мониторинга (Этап 10)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class StatusCounts(BaseModel):
    total: int
    by_status: dict[str, int]


class DailyPublish(BaseModel):
    date: str
    published: int
    failed: int
    needs_review: int


class JobBrief(BaseModel):
    id: uuid.UUID
    post_id: uuid.UUID
    post_title: str | None = None
    telegram_target: str | None = None
    started_at: datetime | None = None
    status: str
    error: str | None
    created_at: datetime


class PublishingMetrics(BaseModel):
    jobs: int
    by_status: dict[str, int]
    # published / (published + failed); None, если нет завершённых попыток
    success_rate_percent: float | None
    needs_review: int
    last_published_at: datetime | None
    avg_approval_to_publish_seconds: float | None
    daily: list[DailyPublish] = Field(default_factory=list)
    needs_review_jobs: list[JobBrief] = Field(default_factory=list)


class ApprovalMetrics(BaseModel):
    active: int
    invalidated: int


class MediaMetrics(BaseModel):
    total: int
    copied: int
    by_rights: dict[str, int]


class ChannelMetrics(BaseModel):
    messages: int
    with_text: int
    classified: int


class AnalyticsOverviewOut(BaseModel):
    generated_at: datetime
    channel_title: str | None
    posts: StatusCounts
    publishing: PublishingMetrics
    approvals: ApprovalMetrics
    media: MediaMetrics
    ideas: StatusCounts
    knowledge: dict[str, int]
    channel: ChannelMetrics
    limitations: list[str] = Field(default_factory=list)


class HealthDetailedOut(BaseModel):
    status: str
    generated_at: datetime
    version: str
    components: dict[str, dict[str, Any]]
    jobs: dict[str, int]
    attention: bool = False
