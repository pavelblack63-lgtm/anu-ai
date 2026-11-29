"""Контракты провайдеров изображений (Image Engine, §6.7).

MANU не привязан к одному поставщику: поиск и генерация — отдельные
Protocol. Конкретные реализации добавляются, когда подтверждены API и
ключи. Без настроенного провайдера сервис честно отвечает 503, а не
подставляет демо-картинки.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class ImageSearchResult:
    """Найденное изображение (ещё не импортировано в медиатеку)."""

    provider: str
    provider_id: str
    source_url: str
    thumbnail_url: str | None = None
    author: str | None = None
    license_name: str | None = None
    license_url: str | None = None
    width: int | None = None
    height: int | None = None
    description: str | None = None


@dataclass(frozen=True)
class GeneratedImage:
    """Сгенерированное изображение."""

    provider: str
    image_bytes: bytes
    mime_type: str
    prompt: str
    provider_id: str | None = None
    width: int | None = None
    height: int | None = None


@runtime_checkable
class ImageSearchProvider(Protocol):
    """Поиск изображений."""

    provider_name: str

    async def search(
        self,
        query: str,
        *,
        limit: int = 10,
        orientation: str | None = None,
    ) -> list[ImageSearchResult]: ...

    async def aclose(self) -> None: ...


@runtime_checkable
class ImageGenerationProvider(Protocol):
    """Генерация изображений."""

    provider_name: str

    async def generate(
        self,
        prompt: str,
        *,
        width: int = 1024,
        height: int = 1024,
    ) -> GeneratedImage: ...

    async def aclose(self) -> None: ...
