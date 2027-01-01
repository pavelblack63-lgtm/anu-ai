"""Схема сводки Dashboard (реальные данные, без выдумок)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class DashboardChannel(BaseModel):
    id: uuid.UUID
    telegram_id: int
    username: str | None
    title: str


class DashboardMessages(BaseModel):
    total: int
    with_text: int
    by_type: dict[str, int]


class DashboardMonth(BaseModel):
    month: str
    total: int
    with_text: int


class DashboardImport(BaseModel):
    batches: int
    last_status: str | None = None
    last_total: int | None = None
    last_imported: int | None = None
    last_finished_at: datetime | None = None


class DashboardAnalysis(BaseModel):
    classified: int
    rubrics: int
    segments: int
    brand_voice: bool


class DashboardMedia(BaseModel):
    total: int
    copied: int
    by_rights: dict[str, int]


class DashboardIdeas(BaseModel):
    total: int
    by_status: dict[str, int]


class DashboardKnowledge(BaseModel):
    documents: int
    chunks: int


class DashboardStatus(BaseModel):
    database: str
    codex_configured: bool
    llm_configured: bool
    llm_source: Literal["database", "env"] | None = None
    llm_model: str | None = None
    auth_required: bool


class DashboardSummaryOut(BaseModel):
    channel: DashboardChannel | None = None
    messages: DashboardMessages
    activity: list[DashboardMonth]
    import_stats: DashboardImport
    analysis: DashboardAnalysis
    media: DashboardMedia
    ideas: DashboardIdeas
    knowledge: DashboardKnowledge
    status: DashboardStatus
