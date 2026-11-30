"""Обёртка LLM-адаптера: журнал вызовов, токены и стоимость (§10).

Декоратор над любым `LLMAdapter`: не меняет поведение провайдера, только
измеряет и записывает. Если запись в журнал не удалась — вызов модели
всё равно возвращает результат (журнал не является критическим путём).
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from app.adapters.errors import AdapterError
from app.adapters.llm.base import LLMAdapter, LLMChatResult
from app.services.model_calls import CallOutcome, CallRecorder, CallTimer


class RecordingLLMAdapter:
    """Прокси, записывающий каждый chat/embed в model_calls."""

    def __init__(
        self,
        inner: LLMAdapter,
        *,
        purpose: str = "unspecified",
        recorder: CallRecorder | None = None,
    ) -> None:
        self._inner = inner
        self._purpose = purpose
        self._recorder = recorder or CallRecorder(purpose=purpose)

    @property
    def provider_name(self) -> str:
        return getattr(self._inner, "provider_name", "openai-compatible")

    def __getattr__(self, item: str) -> Any:  # прозрачный доступ к деталям адаптера
        return getattr(self._inner, item)

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 2000,
        response_format: str | None = None,
    ) -> LLMChatResult:
        timer = CallTimer()
        try:
            result = await self._inner.chat(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
            )
        except Exception as exc:  # фиксируем ошибку и пробрасываем дальше
            # модель по умолчанию адаптера: у ошибки нет result.model
            configured_model = model or getattr(self._inner, "text_model", None)
            await self._record(
                CallOutcome(
                    provider=self.provider_name,
                    model=configured_model,
                    operation="chat",
                    purpose=self._purpose,
                    status="error",
                    latency_ms=timer.elapsed_ms,
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            raise

        await self._record(
            CallOutcome(
                provider=self.provider_name,
                model=getattr(result, "model", None) or model,
                operation="chat",
                purpose=self._purpose,
                status="ok",
                prompt_tokens=getattr(result.usage, "prompt_tokens", None),
                completion_tokens=getattr(result.usage, "completion_tokens", None),
                latency_ms=timer.elapsed_ms,
            )
        )
        return result

    async def embed(
        self,
        texts: list[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]:
        timer = CallTimer()
        try:
            vectors = await self._inner.embed(texts, model=model)
        except Exception as exc:
            await self._record(
                CallOutcome(
                    provider=self.provider_name,
                    model=model,
                    operation="embed",
                    purpose=self._purpose,
                    status="error",
                    latency_ms=timer.elapsed_ms,
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            raise

        # Провайдеры обычно не возвращают usage для embeddings: токены
        # остаются NULL, стоимость не выдумывается.
        await self._record(
            CallOutcome(
                provider=self.provider_name,
                model=model,
                operation="embed",
                purpose=self._purpose,
                status="ok",
                latency_ms=timer.elapsed_ms,
            )
        )
        return vectors

    async def health_check(self) -> bool:
        return await self._inner.health_check()

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def _record(self, outcome: CallOutcome) -> None:
        # журнал не должен ломать вызов модели
        with suppress(Exception):
            await self._recorder.record(outcome)


def is_adapter_error(exc: BaseException) -> bool:
    """Вспомогательная проверка для вызывающего кода/тестов."""
    return isinstance(exc, AdapterError)
