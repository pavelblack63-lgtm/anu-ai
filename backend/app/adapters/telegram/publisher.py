"""Публикация в Telegram: отдельный токен с правами канала (Этап 9).

Контракт не зависит от способа отправки. HTTP-реализация использует
официальный Bot API: sendMessage / sendPhoto / sendMediaGroup.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class PublishResult:
    """Результат отправки в Telegram."""

    message_id: int
    raw: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class TelegramPublisher(Protocol):
    """Публикация поста в канал."""

    async def publish_post(
        self,
        *,
        channel: str | int,
        text: str,
        entities: list[dict[str, Any]] | None,
        media_paths: list[Path],
        reply_markup: dict | None = None,
    ) -> PublishResult:
        """Отправить текст и (опционально) одно фото или альбом."""
        ...

    async def aclose(self) -> None:
        """Освободить HTTP-клиент."""
        ...
