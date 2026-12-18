"""Схемы контент-плана (§6.2): пункты плана и пропорции рубрик."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ContentPlanStatus = Literal["planned", "in_progress", "done", "cancelled"]


class ContentPlanItemCreate(BaseModel):
    channel_id: uuid.UUID
    planned_date: datetime
    title: str = Field(..., min_length=2, max_length=255)
    description: str | None = None
    rubric_id: uuid.UUID | None = None
    segment_id: uuid.UUID | None = None
    notes: str | None = None


class ContentPlanItemUpdate(BaseModel):
    planned_date: datetime | None = None
    title: str | None = Field(default=None, min_length=2, max_length=255)
    description: str | None = None
    rubric_id: uuid.UUID | None = None
    segment_id: uuid.UUID | None = None
    status: ContentPlanStatus | None = None
    post_id: uuid.UUID | None = None
    notes: str | None = None


class ContentPlanItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel_id: uuid.UUID
    planned_date: datetime
    title: str
    description: str | None
    rubric_id: uuid.UUID | None
    segment_id: uuid.UUID | None
    status: str
    post_id: uuid.UUID | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class RubricShareRow(BaseModel):
    rubric_id: uuid.UUID | None
    name: str | None
    target_percent: float | None
    planned: int
    planned_percent: float
    published: int
    published_percent: float


class ContentPlanProportionsOut(BaseModel):
    channel_id: uuid.UUID
    days: int
    planned_total: int
    published_total: int
    rows: list[RubricShareRow]
