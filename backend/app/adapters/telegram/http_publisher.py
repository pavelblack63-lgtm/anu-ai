"""HTTP-реализация публикации в Telegram (Bot API).

Токен публикации — отдельный от approval-бота. Он никогда не попадает
в тексты ошибок. 4xx считается определённым отказом (можно повторить),
5xx/таймаут/обрыв — неопределённым результатом (ручная сверка).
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
from app.adapters.telegram.publisher import PublishResult

MAX_TEXT = 4096
MAX_CAPTION = 1024
MAX_ALBUM = 10


class HttpTelegramPublisher:
    """Публикация через официальный Bot API."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.telegram.org",
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not token:
            raise AdapterUnavailable("Токен публикации не настроен")
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # --- Публичный контракт ---------------------------------------------

    async def publish_post(
        self,
        *,
        channel: str | int,
        text: str,
        entities: list[dict[str, Any]] | None,
        media_paths: list[Path],
        reply_markup: dict | None = None,
    ) -> PublishResult:
        if not media_paths:
            return await self._send_message(channel, text, entities, reply_markup)
        if len(media_paths) == 1:
            return await self._send_photo(channel, text, entities, media_paths[0], reply_markup)
        if reply_markup:
            raise AdapterResponseError("Альбом не поддерживает кнопку участия")
        return await self._send_album(channel, text, entities, media_paths)

    # --- Методы Bot API --------------------------------------------------

    async def _send_message(
        self,
        channel: str | int,
        text: str,
        entities: list[dict[str, Any]] | None,
        reply_markup: dict | None,
    ) -> PublishResult:
        if not text.strip():
            raise AdapterResponseError("Пустой текст публикации")
        if len(text) > MAX_TEXT:
            raise AdapterResponseError(f"Текст превышает {MAX_TEXT} символов")
        payload: dict[str, Any] = {
            "chat_id": channel,
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if entities:
            payload["entities"] = entities
        data = await self._post("/sendMessage", json_body=payload)
        return self._single_result(data)

    async def _send_photo(
        self,
        channel: str | int,
        caption: str,
        entities: list[dict[str, Any]] | None,
        path: Path,
        reply_markup: dict | None,
    ) -> PublishResult:
        if not path.is_file():
            raise AdapterResponseError("Файл медиа не найден")
        if len(caption) > MAX_CAPTION:
            raise AdapterResponseError(f"Подпись превышает {MAX_CAPTION} символов")
        data: dict[str, Any] = {"chat_id": str(channel)}
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        if caption:
            data["caption"] = caption
        if entities:
            data["caption_entities"] = json.dumps(entities, ensure_ascii=False)
        with path.open("rb") as file_handle:
            files = {"photo": (path.name, file_handle, "application/octet-stream")}
            result = await self._post("/sendPhoto", data=data, files=files)
        return self._single_result(result)

    async def _send_album(
        self,
        channel: str | int,
        caption: str,
        entities: list[dict[str, Any]] | None,
        paths: list[Path],
    ) -> PublishResult:
        if not 2 <= len(paths) <= MAX_ALBUM:
            raise AdapterResponseError(f"Альбом: от 2 до {MAX_ALBUM} файлов")
        if len(caption) > MAX_CAPTION:
            raise AdapterResponseError(f"Подпись превышает {MAX_CAPTION} символов")
        for path in paths:
            if not path.is_file():
                raise AdapterResponseError("Файл медиа не найден")

        media: list[dict[str, Any]] = []
        for index in range(len(paths)):
            item: dict[str, Any] = {
                "type": "photo",
                "media": f"attach://file{index}",
            }
            if index == 0 and caption:
                item["caption"] = caption
                if entities:
                    item["caption_entities"] = entities
            media.append(item)

        data: dict[str, Any] = {
            "chat_id": str(channel),
            "media": json.dumps(media, ensure_ascii=False),
        }
        opened = [path.open("rb") for path in paths]
        try:
            files = {
                f"file{index}": (path.name, handle, "application/octet-stream")
                for index, (path, handle) in enumerate(zip(paths, opened, strict=True))
            }
            result = await self._post("/sendMediaGroup", data=data, files=files)
        finally:
            for handle in opened:
                handle.close()

        if not isinstance(result, list) or not result:
            raise AdapterUncertain("sendMediaGroup: ответ неполный, результат отправки неизвестен")
        first = result[0] if isinstance(result[0], dict) else {}
        message_id = first.get("message_id")
        if not isinstance(message_id, int):
            raise AdapterUncertain("sendMediaGroup: нет message_id, результат отправки неизвестен")
        return PublishResult(message_id=message_id, raw={"messages": result})

    # --- Транспорт -------------------------------------------------------

    async def _post(
        self,
        method: str,
        *,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> Any:
        path = f"/bot{self._token}{method}"
        try:
            response = await self._client.post(
                f"{self._base_url}{path}",
                json=json_body,
                data=data,
                files=files,
            )
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(f"Telegram: таймаут {method}") from exc
        except httpx.ConnectError as exc:
            raise AdapterUnavailable(f"Telegram: сеть недоступна ({method})") from exc
        except httpx.HTTPError as exc:
            # ReadError/WriteError могут произойти после отправки запроса.
            # Результат неизвестен: автоматический повтор небезопасен.
            raise AdapterUncertain(
                f"Telegram {method}: ошибка транспорта, результат неизвестен"
            ) from exc

        if response.status_code >= 500:
            raise AdapterUncertain(
                f"Telegram {method}: HTTP {response.status_code} — результат неизвестен"
            )
        if response.status_code >= 400:
            # Причина отказа важна для диагностики (403 «не админ» ≠ 400 «кривой запрос»).
            # Описание Telegram не содержит токен и безопасно для логов.
            detail = ""
            try:
                body = response.json()
                detail = str(body.get("description") or "").strip()
            except ValueError:
                detail = ""
            suffix = f": {detail}" if detail else ""
            raise AdapterResponseError(f"Telegram {method}: HTTP {response.status_code}{suffix}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise AdapterUncertain(f"Telegram {method}: некорректный JSON") from exc
        if not isinstance(payload, dict) or not payload.get("ok"):
            description = ""
            if isinstance(payload, dict):
                description = str(payload.get("description") or "")[:200]
            raise AdapterResponseError(f"Telegram {method}: {description or 'ошибка'}")
        return payload.get("result")

    @staticmethod
    def _single_result(result: Any) -> PublishResult:
        if not isinstance(result, dict):
            raise AdapterUncertain("Telegram: ответ неполный, результат отправки неизвестен")
        message_id = result.get("message_id")
        if not isinstance(message_id, int):
            raise AdapterUncertain("Telegram: нет message_id, результат отправки неизвестен")
        return PublishResult(message_id=message_id, raw=result)
