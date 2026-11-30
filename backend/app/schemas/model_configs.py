"""Схемы управления моделями (§10).

Секреты наружу не отдаются: в ответах только `has_api_key` и `api_key_hint`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ModelProvider = Literal["openai", "anthropic", "gemini", "openrouter", "hermes", "custom"]
ModelPurpose = Literal[
    "primary",
    "text",
    "research",
    "classification",
    "embeddings",
    "vision",
    "fact_check",
]


class ModelConfigCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=128)
    provider: ModelProvider
    model: str = Field(..., min_length=1, max_length=128)
    purpose: ModelPurpose = "primary"
    base_url: str | None = Field(default=None, max_length=512)
    api_key: str | None = Field(
        default=None,
        description="Ключ провайдера. Хранится зашифрованным, наружу не возвращается.",
    )
    priority: int = Field(default=1, ge=1, le=10)
    enabled: bool = True
    max_tokens: int = Field(default=2000, ge=1, le=200_000)
    temperature: float = Field(default=0.7, ge=0, le=2)
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    input_cost_per_1k: float | None = Field(default=None, ge=0)
    output_cost_per_1k: float | None = Field(default=None, ge=0)
    notes: str | None = None


class ModelConfigUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=128)
    model: str | None = Field(default=None, min_length=1, max_length=128)
    purpose: ModelPurpose | None = None
    base_url: str | None = Field(default=None, max_length=512)
    api_key: str | None = None
    priority: int | None = Field(default=None, ge=1, le=10)
    enabled: bool | None = None
    max_tokens: int | None = Field(default=None, ge=1, le=200_000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    input_cost_per_1k: float | None = Field(default=None, ge=0)
    output_cost_per_1k: float | None = Field(default=None, ge=0)
    notes: str | None = None


class ModelConfigOut(BaseModel):
    """Конфиг без секретов: только признак наличия ключа и его хвост."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    provider: str
    model: str
    base_url: str | None
    purpose: str
    priority: int
    enabled: bool
    max_tokens: int
    temperature: float
    timeout_seconds: int
    input_cost_per_1k: float | None
    output_cost_per_1k: float | None
    notes: str | None
    has_api_key: bool = False
    api_key_hint: str | None
    created_at: datetime
    updated_at: datetime


class ModelTestResult(BaseModel):
    ok: bool
    provider: str
    model: str
    status_code: int | None
    latency_ms: int
    detail: str
    uses_env_key: bool = False


class PurposesOut(BaseModel):
    purpose: str
    description: str
    source: str
    model: str | None
    host: str | None
    chain: list[str]


class ResolutionOut(BaseModel):
    purpose: str
    source: str
    chain: list[ModelConfigOut]
    models: list[str]


class ModelCallOut(BaseModel):
    """Запись журнала вызовов (§10)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    model_config_id: uuid.UUID | None
    purpose: str
    provider: str | None
    model: str | None
    operation: str
    status: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    input_cost: float | None
    output_cost: float | None
    total_cost: float | None
    currency: str
    latency_ms: int | None
    error: str | None
    created_at: datetime


class UsageByModelOut(BaseModel):
    purpose: str | None
    model: str | None
    calls: int
    total_tokens: int
    total_cost: float


class UsageSummaryOut(BaseModel):
    period_days: int
    calls: int
    errors: int
    prompt_tokens: int
    completion_tokens: int
    total_cost: float
    avg_latency_ms: float | None
    currency: str
    by_model: list[UsageByModelOut]
