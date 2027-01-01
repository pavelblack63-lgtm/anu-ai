"""Схемы аутентификации, пользователей, аудита и публичных настроек."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=256)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    is_active: bool
    telegram_user_id: int | None
    roles: list[str] = Field(default_factory=list)
    created_at: datetime


class UserCreate(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    display_name: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=8, max_length=256)
    role_codes: list[str] = Field(default_factory=lambda: ["VIEWER"])
    telegram_user_id: int | None = None


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    action: str
    entity: str | None
    entity_id: str | None
    detail: dict[str, Any] | None
    ip: str | None
    created_at: datetime


class PublicSettingsOut(BaseModel):
    environment: str
    auth_required: bool
    codex_configured: bool
    llm_configured: bool
    image_search_configured: bool
    image_generation_configured: bool
    telegram_bot_configured: bool
    publishing_configured: bool
