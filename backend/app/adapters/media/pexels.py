"""Поиск изображений через Pexels API (контракт из официальной документации).

Используется только публичный эндпоинт `GET /v1/search`:
    Authorization: <api_key>
    query, per_page (1..80), orientation (landscape|portrait|square)

Ответ фотографии содержит id, width, height, url, photographer, alt и набор
src (original/large2x/medium/...). Права — Pexels License, ссылка на неё
сохраняется в результате, чтобы редактор мог проверить условия использования.
"""

from __future__ import annotations

import httpx

from app.adapters.errors import (
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
)
from app.adapters.media.base import ImageSearchResult

PEXELS_BASE_URL = "https://api.pexels.com/v1"
PEXELS_LICENSE_URL = "https://www.pexels.com/license/"
ORIENTATIONS = frozenset({"landscape", "portrait", "square"})
MAX_PER_PAGE = 80


class PexelsImageSearchAdapter:
    """Поиск изображений в Pexels."""

    provider_name = "pexels"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = PEXELS_BASE_URL,
        timeout: float = 20.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key:
            raise AdapterUnavailable("Pexels не настроен: нет API-ключа")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": api_key, "Accept": "application/json"},
            timeout=timeout,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def search(
        self,
        query: str,
        *,
        limit: int = 10,
        orientation: str | None = None,
    ) -> list[ImageSearchResult]:
        if not query or not query.strip():
            raise AdapterResponseError("Пустой поисковый запрос")

        params: dict[str, str | int] = {
            "query": query.strip(),
            "per_page": max(1, min(limit, MAX_PER_PAGE)),
        }
        if orientation:
            if orientation.lower() not in ORIENTATIONS:
                raise AdapterResponseError(
                    "Недопустимая ориентация: "
                    + orientation
                    + " (допустимо: landscape, portrait, square)"
                )
            params["orientation"] = orientation.lower()

        try:
            response = await self._client.get("/search", params=params)
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(f"Pexels не ответил за {self.timeout}s") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(f"Pexels недоступен: {exc.__class__.__name__}") from exc

        if response.status_code in (401, 403):
            raise AdapterResponseError(
                f"Pexels отклонил ключ (HTTP {response.status_code}) — проверьте API-ключ"
            )
        if response.status_code == 429:
            raise AdapterResponseError("Pexels: превышен лимит запросов (HTTP 429)")
        if response.status_code != 200:
            raise AdapterResponseError(f"Pexels: HTTP {response.status_code}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise AdapterResponseError("Pexels вернул не JSON") from exc

        photos = payload.get("photos") if isinstance(payload, dict) else None
        if not isinstance(photos, list):
            raise AdapterResponseError("Неожиданный формат ответа Pexels: нет поля photos")

        results: list[ImageSearchResult] = []
        for photo in photos:
            if not isinstance(photo, dict):
                continue
            src = photo.get("src") or {}
            source_url = src.get("original") or src.get("large2x") or src.get("large")
            if not source_url:
                continue
            results.append(
                ImageSearchResult(
                    provider=self.provider_name,
                    provider_id=str(photo.get("id", "")),
                    source_url=source_url,
                    thumbnail_url=src.get("medium") or src.get("small"),
                    author=photo.get("photographer"),
                    license_name="Pexels License",
                    license_url=PEXELS_LICENSE_URL,
                    width=photo.get("width"),
                    height=photo.get("height"),
                    description=photo.get("alt") or None,
                )
            )
        return results
