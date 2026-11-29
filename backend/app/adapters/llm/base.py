"""Контракт LLM-адаптера (ADR-006).

Провайдер-агностичный интерфейс. Реализации: OpenAI-compatible (OpenAI,
OpenRouter, локальные/собственные endpoint'ы). Приложение не зависит от
конкретного поставщика.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class LLMUsage:
    """Расход токенов (если провайдер вернул)."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass(frozen=True)
class LLMChatResult:
    """Результат chat-вызова."""

    content: str
    model: str
    usage: LLMUsage = field(default_factory=LLMUsage)
    raw: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class LLMAdapter(Protocol):
    """Протокол LLM-провайдера."""

    provider_name: str

    async def health_check(self) -> bool:
        """Проверить доступность провайдера."""
        ...

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 2000,
        response_format: str | None = None,
    ) -> LLMChatResult:
        """Выполнить chat-запрос. `response_format="json"` → JSON-объект."""
        ...

    async def embed(
        self,
        texts: list[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]:
        """Вычислить эмбеддинги для списка текстов."""
        ...

    async def aclose(self) -> None:
        """Освободить ресурсы транспорта."""
        ...
