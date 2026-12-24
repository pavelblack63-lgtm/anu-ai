"""Схемы Telegram Approval Bot (Этап 8)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class TelegramStatusOut(BaseModel):
    configured: bool
    bot_username: str | None
    owner_configured: bool
    webhook_secret_configured: bool
    webhook_url_configured: bool
    bot_token_hint: str | None = None
    owner_user_id: int | None = None
    dashboard_url: str | None = None
    source: str = "none"


class TelegramNotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    post_id: uuid.UUID
    post_version_id: uuid.UUID
    telegram_target: str | None = None
    chat_id: int
    message_id: int | None
    status: str
    created_at: datetime
    responded_at: datetime | None


class TelegramMeOut(BaseModel):
    id: int
    username: str | None
    first_name: str | None


class TelegramWebhookResultOut(BaseModel):
    ok: bool = True
    handled: bool = False
    reason: str | None = None
    action: str | None = None
    post_id: uuid.UUID | None = None
    edit_error: str | None = None
    rework_status: str | None = None


class TelegramWebhookOkOut(BaseModel):
    ok: bool = True
