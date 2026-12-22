"""HTTP-реализация Telegram Bot API.

Токен передаётся только в URL запроса и никогда не попадает в тексты
исключений или логи.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from app.adapters.errors import (
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
)


class HttpTelegramBot:
    """Клиент официального Telegram Bot API."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.telegram.org",
        timeout: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not token:
            raise AdapterUnavailable("Telegram Bot токен не настроен")
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        # Токен в пути, но не в тексте ошибок
        path = f"/bot{self._token}/{method}"
        try:
            response = await self._client.post(f"{self._base_url}{path}", json=payload or {})
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(f"Telegram Bot API: таймаут {method}") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(f"Telegram Bot API недоступен ({method})") from exc

        if response.status_code >= 400:
            raise AdapterResponseError(f"Telegram Bot API {method}: HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise AdapterResponseError(f"Telegram Bot API {method}: некорректный JSON") from exc
        if not isinstance(data, dict) or not data.get("ok"):
            description = ""
            if isinstance(data, dict):
                description = str(data.get("description") or "")[:200]
            raise AdapterResponseError(f"Telegram Bot API {method}: {description or 'ошибка'}")
        return data.get("result")

    async def get_me(self) -> dict[str, Any]:
        result = await self._call("getMe")
        return result if isinstance(result, dict) else {}

    async def get_chat(self, chat_id: str | int) -> dict[str, Any]:
        """Информация о чате/канале (проверка доступа бота)."""
        data = await self._call("getChat", {"chat_id": chat_id})
        return data if isinstance(data, dict) else {}

    async def get_updates(
        self,
        *,
        offset: int | None = None,
        poll_timeout: int = 25,
        allowed_updates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Long polling (getUpdates) — используется ботом согласования (§6.11)."""
        payload: dict[str, Any] = {
            "timeout": poll_timeout,
            "allowed_updates": allowed_updates or ["callback_query", "message"],
        }
        if offset is not None:
            payload["offset"] = offset
        result = await self._call("getUpdates", payload)
        return result if isinstance(result, list) else []

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        result = await self._call("sendMessage", payload)
        return result if isinstance(result, dict) else {}

    async def send_photo(
        self,
        chat_id: int,
        photo_path: Path,
        *,
        caption: str | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Фото в чат (multipart) — для карточек согласования с медиа."""
        path = f"/bot{self._token}/sendPhoto"
        data: dict[str, Any] = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption[:1024]
            data["parse_mode"] = "HTML"
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        try:
            with photo_path.open("rb") as file_handle:
                response = await self._client.post(
                    f"{self._base_url}{path}",
                    data=data,
                    files={"photo": (photo_path.name, file_handle, "application/octet-stream")},
                )
        except httpx.TimeoutException as exc:
            raise AdapterTimeout("Telegram Bot API: таймаут sendPhoto") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable("Telegram Bot API недоступен (sendPhoto)") from exc
        if response.status_code >= 400:
            raise AdapterResponseError(
                f"Telegram Bot API sendPhoto: HTTP {response.status_code}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise AdapterResponseError("Telegram Bot API sendPhoto: некорректный JSON") from exc
        if not isinstance(payload, dict) or not payload.get("ok"):
            raise AdapterResponseError("Telegram Bot API sendPhoto: ошибка")
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        result = await self._call("editMessageText", payload)
        return result if isinstance(result, dict) else {}

    async def answer_callback_query(
        self,
        callback_query_id: str,
        *,
        text: str | None = None,
        show_alert: bool = False,
    ) -> None:
        payload: dict[str, Any] = {
            "callback_query_id": callback_query_id,
            "show_alert": show_alert,
        }
        if text:
            payload["text"] = text[:200]
        await self._call("answerCallbackQuery", payload)

    async def set_webhook(self, url: str, *, secret_token: str | None = None) -> bool:
        payload: dict[str, Any] = {
            "url": url,
            "allowed_updates": ["callback_query", "message"],
        }
        if secret_token:
            payload["secret_token"] = secret_token
        await self._call("setWebhook", payload)
        return True

    async def delete_webhook(self) -> bool:
        await self._call("deleteWebhook")
        return True
