"""AnyModel генерация изображений через OpenAI-совместимый API (/v1/images/generations)."""

from __future__ import annotations

import httpx

from app.adapters.errors import (
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
)
from app.adapters.media.base import GeneratedImage
from app.core.config import get_settings


class AnymodelImageAdapter:
    """Генерация изображений через AnyModel (OpenAI-совместимый API)."""

    provider_name = "anymodel"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        image_model: str,
        *,
        timeout: float = 120.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not base_url:
            raise AdapterUnavailable("AnyModel не настроен: пустой base_url")
        if not api_key:
            raise AdapterUnavailable("AnyModel не настроен: нет API-ключа")
        if not image_model:
            raise AdapterUnavailable("AnyModel не настроен: не задана модель генерации изображений")

        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.image_model = image_model
        self.timeout = timeout

        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            return await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(f"AnyModel не ответил за {self.timeout}s") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(f"AnyModel недоступен: {exc}") from exc

    @staticmethod
    def _error(response: httpx.Response, action: str) -> AdapterResponseError:
        return AdapterResponseError(f"{action}: HTTP {response.status_code} от AnyModel")

    async def generate(
        self,
        prompt: str,
        *,
        width: int = 1024,
        height: int = 1024,
    ) -> GeneratedImage:
        """Генерация изображения через /v1/images/generations."""
        body = {
            "model": self.image_model,
            "prompt": prompt,
            "n": 1,
            "size": f"{width}x{height}",
            "response_format": "b64_json",
        }

        response = await self._request("POST", "/images/generations", json=body)
        if response.status_code != 200:
            raise self._error(response, "images/generations")

        data = response.json()
        try:
            b64 = data["data"][0]["b64_json"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AdapterResponseError("images/generations: неожиданная структура ответа") from exc

        import base64
        image_bytes = base64.b64decode(b64)

        # Определяем MIME по первым байтам (PNG/JPEG)
        mime_type = "image/png"
        if image_bytes[:4] == b"\xff\xd8\xff\xe0" or image_bytes[:2] == b"\xff\xd8":
            mime_type = "image/jpeg"

        return GeneratedImage(
            provider=self.provider_name,
            image_bytes=image_bytes,
            mime_type=mime_type,
            prompt=prompt,
            provider_id=None,
            width=width,
            height=height,
        )


def get_anymodel_image_adapter() -> AnymodelImageAdapter | None:
    """Фабрика для DI: создаёт адаптер, если заданы настройки."""
    settings = get_settings()
    configured = (
        settings.anymodel_api_key
        and settings.anymodel_base_url
        and settings.anymodel_image_model
    )
    if not configured:
        return None
    return AnymodelImageAdapter(
        settings.anymodel_base_url,
        settings.anymodel_api_key,
        settings.anymodel_image_model,
    )
