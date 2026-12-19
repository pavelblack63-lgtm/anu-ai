"""HTTP-реализация Telegram Bot API.

Токен передаётся только в URL запроса и никогда не попадает в тексты
исключений или логи.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.adapters.errors import (
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
    AdapterUncertain,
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
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            if method == "sendMessage":
                raise AdapterUnavailable("Не удалось подключиться к Telegram Bot API") from exc
            if isinstance(exc, httpx.TimeoutException):
                raise AdapterTimeout(f"Telegram Bot API: таймаут {method}") from exc
            raise AdapterUnavailable(f"Telegram Bot API недоступен ({method})") from exc
        except httpx.HTTPError as exc:
            if method == "sendMessage":
                raise AdapterUncertain("Telegram не подтвердил отправку сообщения") from exc
            if isinstance(exc, httpx.TimeoutException):
                raise AdapterTimeout(f"Telegram Bot API: таймаут {method}") from exc
            raise AdapterUnavailable(f"Telegram Bot API недоступен ({method})") from exc

        if method == "sendMessage" and response.status_code >= 500:
            raise AdapterUncertain(f"Telegram Bot API sendMessage: HTTP {response.status_code}")
        if response.status_code >= 400:
            raise AdapterResponseError(f"Telegram Bot API {method}: HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            if method == "sendMessage":
                raise AdapterUncertain("Telegram вернул некорректное подтверждение") from exc
            raise AdapterResponseError(f"Telegram Bot API {method}: некорректный JSON") from exc
        if not isinstance(data, dict) or not data.get("ok"):
            if method == "sendMessage" and (
                not isinstance(data, dict) or data.get("ok") is not False
            ):
                raise AdapterUncertain("Telegram вернул некорректное подтверждение")
            description = str(data.get("description") or "")[:200] if isinstance(data, dict) else ""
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
