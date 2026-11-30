"""Схемы Research Engine (§6.4).

Типы источников и утверждений зафиксированы литералами: §6.4 требует
явно разделять FACT / INTERPRETATION / FORECAST / OPINION.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SourceType = Literal[
    "study",
    "report",
    "statistics",
    "article",
    "news",
    "interview",
    "book",
    "other",
]
ClaimType = Literal["FACT", "INTERPRETATION", "FORECAST", "OPINION"]


class ResearchSourceCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=255)
    url: str = Field(..., min_length=10, max_length=1024)
    summary: str = Field(..., min_length=10)
    source_type: SourceType = "article"
    trust_level: int = Field(default=3, ge=1, le=5)
    author: str | None = Field(default=None, max_length=255)
    published_at: datetime | None = None
    key_points: list[str] | None = None
    topics: list[str] | None = None

    @field_validator("key_points", "topics")
    @classmethod
    def _strip_items(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [item.strip() for item in value if item and item.strip()]
        return cleaned or None


class ResearchSourceUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=255)
    url: str | None = Field(default=None, min_length=10, max_length=1024)
    summary: str | None = Field(default=None, min_length=10)
    source_type: SourceType | None = None
    trust_level: int | None = Field(default=None, ge=1, le=5)
    author: str | None = Field(default=None, max_length=255)
    published_at: datetime | None = None
    key_points: list[str] | None = None
    topics: list[str] | None = None


class ResearchSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    url: str
    author: str | None
    published_at: datetime | None
    accessed_at: datetime
    summary: str
    key_points: list[str] | None
    source_type: str
    trust_level: int
    topics: list[str] | None
    created_by_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ResearchSourceRef(BaseModel):
    """Краткая ссылка на источник внутри утверждения."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    url: str
    source_type: str
    trust_level: int


class ClaimCreate(BaseModel):
    text: str = Field(..., min_length=5)
    claim_type: ClaimType = "FACT"
    post_id: uuid.UUID | None = None
    notes: str | None = None


class ClaimUpdate(BaseModel):
    text: str | None = Field(default=None, min_length=5)
    claim_type: ClaimType | None = None
    notes: str | None = None


class ClaimAttach(BaseModel):
    post_id: uuid.UUID


class ResearchClaimOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_id: uuid.UUID
    post_id: uuid.UUID | None
    text: str
    claim_type: str
    verified: bool
    verified_by_id: uuid.UUID | None
    verified_at: datetime | None
    notes: str | None
    created_at: datetime
    updated_at: datetime
    source: ResearchSourceRef | None = None


class PostResearchSummaryOut(BaseModel):
    """Сводка исследования, прикреплённого к публикации (§6.4)."""

    post_id: uuid.UUID
    claims: list[ResearchClaimOut]
    total: int
    by_type: dict[str, int]
    unverified: int
    sources: list[ResearchSourceRef]
