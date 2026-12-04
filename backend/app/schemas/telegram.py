"""Схемы Telegram Desktop export (`result.json`) и ответов API.

Формат подтверждён реальным архивом канала @manustylist
(docs/00-AUDIT.md §4): 2537 записей, период 2020-04-01 → 2026-11-23.

Фактические особенности экспорта (проверены парсингом реального файла):
  * `text` бывает строкой (2081), смешанным списком строк и сегментов (454)
    либо отсутствует (2 записи с `rich_message`);
  * `text_entities` — каноничный список сущностей Telegram (2535 записей);
  * `reactions` — список `{"type","count","emoji"}` (1009 записей), не словарь;
  * `views` / `forwards` в экспорте отсутствуют → соответствующие поля NULL;
  * `photo` (2015) и `file` (98) — ссылки на файлы; `media_type` (83):
    video_file 73, voice_message 5, animation 5.

Поля сообщений допускают дополнительные ключи (`extra="allow"`), чтобы не
ломать импорт на непредвиденных полях; оригинал целиком сохраняется в `raw`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TelegramMessage(BaseModel):
    """Одна запись из `messages`."""

    model_config = ConfigDict(extra="allow")

    id: int
    # message | service
    type: str = "message"
    date: str
    date_unixtime: str | None = None

    # Смешанный формат: строка либо список строк/сегментов
    text: str | list[str | dict[str, Any]] | None = None
    # Каноничные сущности Telegram (plain, bold, text_link, hashtag, ...)
    text_entities: list[dict[str, Any]] | None = None

    edited: str | None = None
    edited_unixtime: str | None = None
    reply_to_message_id: int | None = None

    # Медиа
    photo: str | None = None
    photo_file_size: int | None = None
    file: str | None = None
    file_name: str | None = None
    file_size: int | None = None
    mime_type: str | None = None
    media_type: str | None = None
    width: int | None = None
    height: int | None = None
    duration_seconds: int | None = None
    thumbnail: str | None = None
    thumbnail_file_size: int | None = None

    # Список реакций, а не словарь
    reactions: list[dict[str, Any]] | None = None

    # Авторство и служебные поля
    from_: str | None = Field(default=None, alias="from")
    from_id: str | None = None
    author: str | None = None
    actor: str | None = None
    actor_id: str | None = None
    action: str | None = None
    title: str | None = None
    forwarded_from: str | None = None
    forwarded_from_id: str | None = None
    message_id: int | None = None
    poll: dict[str, Any] | None = None
    rich_message: dict[str, Any] | None = None

    @field_validator("type")
    @classmethod
    def _normalize_type(cls, v: str) -> str:
        return v.strip().lower() or "message"


class TelegramExport(BaseModel):
    """Корневой объект `result.json`."""

    model_config = ConfigDict(extra="allow")

    name: str
    type: str
    id: int
    messages: list[TelegramMessage]

    @field_validator("type")
    @classmethod
    def _normalize_type(cls, v: str) -> str:
        return v.strip().lower()

    @property
    def first_date(self) -> datetime | None:
        dates = self._parsed_dates()
        return min(dates) if dates else None

    @property
    def last_date(self) -> datetime | None:
        dates = self._parsed_dates()
        return max(dates) if dates else None

    def _parsed_dates(self) -> list[datetime]:
        out: list[datetime] = []
        for m in self.messages:
            try:
                out.append(datetime.fromisoformat(m.date))
            except (ValueError, TypeError):
                continue
        return out


# =====================================================================
# Схемы ответа API
# =====================================================================


class MediaStat(BaseModel):
    """Статистика по типу медиа."""

    kind: str
    referenced: int
    present: int
    missing: int


class ImportReport(BaseModel):
    """Отчёт импорта (§6 Этап 3).

    Только фактические данные, полученные из архива.
    Классификация по ключевым словам здесь НЕ выполняется (§5.5).
    """

    source_path: str
    source_sha256: str
    source_size_bytes: int

    channel_telegram_id: int
    channel_username: str | None
    channel_title: str
    channel_type: str

    total_records: int
    by_type: dict[str, int]
    imported: int
    skipped_duplicates: int
    errors: int

    date_first: datetime | None
    date_last: datetime | None
    records_by_year: dict[str, int]

    media_total: int
    media_by_kind: dict[str, int]
    media_present: int
    media_missing: int
    # Из media_missing: файл вообще не экспортирован (заглушка «файл не включён»)
    media_not_exported: int = 0
    # Каталог, в котором проверялось наличие файлов
    media_root: str | None = None

    warnings: list[str] = Field(default_factory=list)


class ImportBatchOut(BaseModel):
    """Ответ на запуск импорта."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    channel_id: uuid.UUID
    status: str
    source_path: str
    source_sha256: str
    source_size_bytes: int
    total_messages: int
    imported_messages: int
    skipped_duplicates: int
    error_count: int
    media_referenced: int
    report: ImportReport | None = None
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class MessageOut(BaseModel):
    """Сообщение для просмотра истории в Dashboard."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    telegram_message_id: int
    date: datetime
    message_type: str
    text: str | None
    has_media: bool
    media_count: int
    views: int | None
    forwards: int | None
    edited_at: datetime | None
    reply_to_message_id: int | None


class PageMeta(BaseModel):
    """Метаданные страницы."""

    total: int
    limit: int
    offset: int
    has_more: bool


class MessagePage(BaseModel):
    """Страница сообщений."""

    items: list[MessageOut]
    meta: PageMeta


class ChannelOut(BaseModel):
    """Канал."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    telegram_id: int
    username: str | None
    title: str
    channel_type: str
    signature: str | None = None
    created_at: datetime


class ChannelUpdate(BaseModel):
    """Настройки канала: подпись автора."""

    signature: str | None = Field(default=None, max_length=160)


class HealthOut(BaseModel):
    """Health check."""

    status: str
    app: str
    database: str
    version: str
