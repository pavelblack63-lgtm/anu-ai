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
    AdapterUncertain,
)

MAX_CAPTION = 1024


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

    async def _request(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        files: dict[str, tuple[str, Any, str]] | None = None,
    ) -> Any:
        """Единая отправка в Bot API: JSON-запрос или multipart (files)."""
        # Токен в пути, но не в тексте ошибок
        url = f"{self._base_url}/bot{self._token}/{method}"
        is_send = method in {"sendMessage", "sendPhoto", "sendMediaGroup"}
        try:
            if files is None:
                response = await self._client.post(url, json=payload or {})
            else:
                response = await self._client.post(url, data=payload or {}, files=files)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            if is_send:
                raise AdapterUnavailable("Не удалось подключиться к Telegram Bot API") from exc
            if isinstance(exc, httpx.TimeoutException):
                raise AdapterTimeout(f"Telegram Bot API: таймаут {method}") from exc
            raise AdapterUnavailable(f"Telegram Bot API недоступен ({method})") from exc
        except httpx.HTTPError as exc:
            if is_send:
                raise AdapterUncertain("Telegram не подтвердил отправку сообщения") from exc
            if isinstance(exc, httpx.TimeoutException):
                raise AdapterTimeout(f"Telegram Bot API: таймаут {method}") from exc
            raise AdapterUnavailable(f"Telegram Bot API недоступен ({method})") from exc

        if is_send and response.status_code >= 500:
            raise AdapterUncertain(f"Telegram Bot API {method}: HTTP {response.status_code}")
        if response.status_code >= 400:
            raise AdapterResponseError(f"Telegram Bot API {method}: HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            if is_send:
                raise AdapterUncertain("Telegram вернул некорректное подтверждение") from exc
            raise AdapterResponseError(f"Telegram Bot API {method}: некорректный JSON") from exc
        if not isinstance(data, dict) or not data.get("ok"):
            if is_send and (not isinstance(data, dict) or data.get("ok") is not False):
                raise AdapterUncertain("Telegram вернул некорректное подтверждение")
            description = str(data.get("description") or "")[:200] if isinstance(data, dict) else ""
            raise AdapterResponseError(f"Telegram Bot API {method}: {description or 'ошибка'}")
        return data.get("result")

    async def _call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        return await self._request(method, payload)

    async def get_me(self) -> dict[str, Any]:
        result = await self._call("getMe")
        return result if isinstance(result, dict) else {}

    async def get_chat(self, chat_id: str | int) -> dict[str, Any]:
        """Информация о чате/канале (проверка доступа бота)."""
        data = await self._call("getChat", {"chat_id": chat_id})
        return data if isinstance(data, dict) else {}

    async def get_chat_member(self, chat_id: int, user_id: int) -> dict[str, Any]:
        result = await self._call("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        if not isinstance(result, dict):
            raise AdapterResponseError("Telegram не вернул статус подписки")
        return result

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
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Фото в чат (multipart sendPhoto) — для карточек согласования с медиа."""
        if not photo_path.is_file():
            raise AdapterResponseError("Telegram Bot API sendPhoto: файл не найден")
        data: dict[str, Any] = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption[:MAX_CAPTION]
            if parse_mode:
                data["parse_mode"] = parse_mode
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        try:
            with photo_path.open("rb") as file_handle:
                result = await self._request(
                    "sendPhoto",
                    data,
                    files={"photo": (photo_path.name, file_handle, "application/octet-stream")},
                )
        except OSError as exc:
            raise AdapterResponseError("Telegram Bot API sendPhoto: файл недоступен") from exc
        return result if isinstance(result, dict) else {}

    async def send_media_group(
        self,
        chat_id: int,
        paths: list[Path],
        *,
        caption: str | None = None,
        parse_mode: str | None = "HTML",
    ) -> list[dict[str, Any]]:
        """Альбом 2–10 фото (multipart sendMediaGroup); caption — на первом фото."""
        if not paths:
            return []
        media: list[dict[str, Any]] = []
        for index in range(len(paths)):
            item: dict[str, Any] = {"type": "photo", "media": f"attach://file{index}"}
            if index == 0 and caption:
                item["caption"] = caption[:MAX_CAPTION]
                if parse_mode:
                    item["parse_mode"] = parse_mode
            media.append(item)
        data = {"chat_id": str(chat_id), "media": json.dumps(media, ensure_ascii=False)}
        files: dict[str, tuple[str, Any, str]] = {}
        handles = []
        try:
            for index, path in enumerate(paths):
                if not path.is_file():
                    raise AdapterResponseError("Telegram Bot API sendMediaGroup: файл не найден")
                file_handle = path.open("rb")
                handles.append(file_handle)
                files[f"file{index}"] = (path.name, file_handle, "application/octet-stream")
            result = await self._request("sendMediaGroup", data, files=files)
        except OSError as exc:
            raise AdapterResponseError("Telegram Bot API sendMediaGroup: файл недоступен") from exc
        finally:
            for file_handle in handles:
                file_handle.close()
        return result if isinstance(result, list) else []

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
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "caption": (caption or "")[:MAX_CAPTION],
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        result = await self._call("editMessageCaption", payload)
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
