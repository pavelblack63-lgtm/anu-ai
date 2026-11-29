"""Схемы AI-слоя: Hermes, агенты, база знаний."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.analysis import AnalysisReportOut

# =====================================================================
# Hermes
# =====================================================================


class HermesHealthOut(BaseModel):
    ok: bool
    status: str
    detail: str | None = None


class HermesCapabilitiesOut(BaseModel):
    capabilities: dict[str, Any]


# =====================================================================
# Агенты / Orchestrator
# =====================================================================


class AgentRoleOut(BaseModel):
    code: str
    title: str
    allowed_without_hermes: bool


class AgentTaskRequest(BaseModel):
    task_type: str = Field(..., min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] = Field(default_factory=dict)
    json_output: bool = False


class AgentTaskOut(BaseModel):
    source: str
    task_type: str
    role: str
    content: str
    data: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None


# =====================================================================
# База знаний
# =====================================================================


class KnowledgeIngestOut(BaseModel):
    id: uuid.UUID
    title: str
    source_type: str
    chunks: int
    embedded: bool


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    limit: int = Field(default=5, ge=1, le=50)


class KnowledgeSearchHitOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    content: str
    distance: float


# =====================================================================
# LLM-классификация и генерация идей
# =====================================================================


class LLMClassificationOut(BaseModel):
    report: AnalysisReportOut
    errors: list[str] = Field(default_factory=list)
    batches: int
    messages_sent: int
    classification_method: str


class IdeaGenerateRequest(BaseModel):
    channel_id: uuid.UUID
    count: int = Field(default=5, ge=1, le=20)
    segment: str | None = Field(default=None, max_length=64)
    rubric: str | None = Field(default=None, max_length=128)
    goal: str | None = Field(default=None, max_length=255)
    season: str | None = Field(default=None, max_length=64)
