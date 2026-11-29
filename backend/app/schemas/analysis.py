"""Схемы ответа API для анализа канала (Этап 4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# =====================================================================
# Рубрики
# =====================================================================


class RubricBase(BaseModel):
    name: str = Field(..., max_length=128)
    slug: str = Field(..., max_length=128)
    description: str | None = None
    priority: int = Field(default=0)
    target_segment_id: uuid.UUID | None = None
    is_active: bool = True
    seasonality: str | None = Field(default=None, max_length=64)
    frequency_per_week: int | None = Field(default=None, ge=0)
    content_share_percent: float | None = Field(default=None, ge=0, le=100)


class RubricCreate(RubricBase):
    pass


class RubricUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    slug: str | None = Field(default=None, max_length=128)
    description: str | None = None
    priority: int | None = None
    target_segment_id: uuid.UUID | None = None
    is_active: bool | None = None
    seasonality: str | None = Field(default=None, max_length=64)
    frequency_per_week: int | None = Field(default=None, ge=0)
    content_share_percent: float | None = Field(default=None, ge=0, le=100)


class RubricOut(RubricBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


# =====================================================================
# Сегменты аудитории
# =====================================================================


class AudienceSegmentBase(BaseModel):
    code: str = Field(..., max_length=64)
    name: str = Field(..., max_length=128)
    description: str | None = None
    is_active: bool = True


class AudienceSegmentCreate(AudienceSegmentBase):
    pass


class AudienceSegmentUpdate(BaseModel):
    code: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=128)
    description: str | None = None
    is_active: bool | None = None


class AudienceSegmentOut(AudienceSegmentBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


# =====================================================================
# Тематическая метка сообщения
# =====================================================================


class MessageThemeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel_id: uuid.UUID
    imported_message_id: uuid.UUID
    rubric_id: uuid.UUID | None
    segment_id: uuid.UUID | None
    confidence: float
    source_ref: str
    keywords_matched: dict[str, list[str]] | None
    classification_method: str
    classified_at: datetime


# =====================================================================
# Отчёт анализа канала
# =====================================================================


class AnalysisReportOut(BaseModel):
    """Отчёт анализа канала — только фактические данные."""

    model_config = ConfigDict(from_attributes=True)

    channel_telegram_id: int
    channel_title: str
    total_messages: int
    messages_with_text: int
    messages_without_text: int
    messages_classified: int
    unclassified: int
    classified_percent: float
    rubric_distribution: dict[str, int]
    segment_distribution: dict[str, int]
    classification_method: str
    warnings: list[str] = Field(default_factory=list)
    analyzed_at: datetime


# =====================================================================
# Brand Voice Profile
# =====================================================================


class BrandVoiceExampleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    profile_id: uuid.UUID
    telegram_message_id: int
    quote: str
    why_good: str | None


class BrandVoiceProfileBase(BaseModel):
    version: int = 1
    overall_character: str
    b2c_characteristics: str | None = None
    b2b_characteristics: str | None = None
    selling_characteristics: str | None = None
    expert_characteristics: str | None = None
    undesirable_constructs: list[str] | None = None
    length_recommendation: str | None = None
    structure_recommendation: str | None = None
    emoji_usage: str | None = None
    cta_frequency: str | None = None
    is_active: bool = True


class BrandVoiceProfileCreate(BrandVoiceProfileBase):
    pass


class BrandVoiceProfileOut(BrandVoiceProfileBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    examples: list[BrandVoiceExampleOut] = Field(default_factory=list)


# =====================================================================
# Идеи контента
# =====================================================================


class ContentIdeaBase(BaseModel):
    channel_id: uuid.UUID
    title: str = Field(..., max_length=255)
    description: str
    goal: str | None = None
    format: str | None = Field(default=None, max_length=64)
    suggested_date: datetime | None = None
    information_cause: str | None = None
    potential_cta: str | None = None
    needs_research: bool = False
    needs_image: bool = False
    priority: int = Field(default=0)
    status: str = Field(default="proposed", max_length=32)
    source_message_id: int | None = None
    segment_id: uuid.UUID | None = None
    rubric_id: uuid.UUID | None = None


class ContentIdeaCreate(ContentIdeaBase):
    pass


class ContentIdeaUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    description: str | None = None
    goal: str | None = None
    format: str | None = Field(default=None, max_length=64)
    suggested_date: datetime | None = None
    information_cause: str | None = None
    potential_cta: str | None = None
    needs_research: bool | None = None
    needs_image: bool | None = None
    priority: int | None = None
    status: str | None = Field(default=None, max_length=32)
    source_message_id: int | None = None
    segment_id: uuid.UUID | None = None
    rubric_id: uuid.UUID | None = None


class ContentIdeaOut(ContentIdeaBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


# =====================================================================
# Knowledge (RAG)
# =====================================================================


class KnowledgeDocumentBase(BaseModel):
    title: str = Field(..., max_length=255)
    source_type: str = Field(..., max_length=64)
    source_ref: str | None = Field(default=None, max_length=255)
    content: str
    doc_metadata: dict[str, Any] | None = None


class KnowledgeDocumentCreate(KnowledgeDocumentBase):
    pass


class KnowledgeDocumentOut(KnowledgeDocumentBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class KnowledgeChunkBase(BaseModel):
    document_id: uuid.UUID
    chunk_index: int
    content: str
    doc_metadata: dict[str, Any] | None = None


class KnowledgeChunkOut(KnowledgeChunkBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
