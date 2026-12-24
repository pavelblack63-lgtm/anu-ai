"""Контракт Telegram Approval Bot (Этап 8).

Используется только официальный Telegram Bot API. Токен бота не имеет
прав на публикацию в канал — публикацией управляет отдельный Publishing
Service (Этап 9) с отдельным токеном.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class TelegramBot(Protocol):
    """Минимальный набор методов Bot API для согласования."""

    async def get_me(self) -> dict[str, Any]:
        """GET /getMe."""
        ...

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /sendMessage. Возвращает объект Message."""
        ...

    async def send_photo(
        self,
        chat_id: int,
        photo_path: Path,
        *,
        caption: str | None = None,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /sendPhoto (multipart). Возвращает объект Message."""
        ...

    async def send_media_group(
        self,
        chat_id: int,
        paths: list[Path],
        *,
        caption: str | None = None,
        parse_mode: str | None = "HTML",
    ) -> list[dict[str, Any]]:
        """POST /sendMediaGroup (multipart, 2–10 фото). Возвращает список Message."""
        ...

    async def edit_message_caption(
        self,
        chat_id: int,
        message_id: int,
        *,
        caption: str | None = None,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /editMessageCaption — правка подписи фото-сообщения."""
        ...

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /editMessageText."""
        ...

    async def answer_callback_query(
        self,
        callback_query_id: str,
        *,
        text: str | None = None,
        show_alert: bool = False,
    ) -> None:
        """POST /answerCallbackQuery."""
        ...

    async def set_webhook(self, url: str, *, secret_token: str | None = None) -> bool:
        """POST /setWebhook."""
        ...

    async def delete_webhook(self) -> bool:
        """POST /deleteWebhook."""
        ...

    async def aclose(self) -> None:
        """Освободить HTTP-клиент."""
        ...
