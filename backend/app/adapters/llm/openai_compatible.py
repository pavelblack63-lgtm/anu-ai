"""OpenAI-compatible LLM-адаптер.

Работает с OpenAI, OpenRouter и любым совместимым endpoint'ом:
  POST {base_url}/chat/completions
  POST {base_url}/embeddings
  GET  {base_url}/models
"""

from __future__ import annotations

import math
from typing import Any

import httpx

from app.adapters.errors import (
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
)
from app.adapters.llm.base import LLMChatResult, LLMUsage


class OpenAICompatibleAdapter:
    """Провайдер с OpenAI-совместимым HTTP API."""

    provider_name = "openai-compatible"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        text_model: str = "",
        embedding_model: str = "",
        timeout: float = 60.0,
        client: httpx.AsyncClient | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        if not base_url:
            raise AdapterUnavailable("LLM не настроен: пустой base_url")
        if not api_key:
            raise AdapterUnavailable("LLM не настроен: нет API-ключа")

        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.text_model = text_model
        self.embedding_model = embedding_model
        self.timeout = timeout
        # Дополнительные поля тела запроса от провайдера (например,
        # DeepSeek: {"thinking": {"type": "disabled"}} — иначе reasoning
        # съедает max_tokens и content приходит пустым).
        self.extra_body: dict[str, Any] = dict(extra_body or {})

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

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}) or {})
        if "Authorization" not in headers:
            headers["Authorization"] = f"Bearer {self.api_key}"
        headers.setdefault("Content-Type", "application/json")
        kwargs["headers"] = headers
        try:
            return await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(f"LLM не ответил за {self.timeout}s") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(f"LLM недоступен: {type(exc).__name__}") from exc

    @staticmethod
    def _error(response: httpx.Response, action: str) -> AdapterResponseError:
        # Не логируем тело целиком: там могут быть фрагменты промпта.
        return AdapterResponseError(f"{action}: HTTP {response.status_code} от провайдера")

    @staticmethod
    def _json_object(response: httpx.Response, action: str) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            # Тело провайдера может содержать промпт или ключ: не включаем в ошибку.
            raise AdapterResponseError(f"{action}: провайдер вернул не-JSON") from exc
        if not isinstance(data, dict):
            raise AdapterResponseError(f"{action}: ожидался JSON-объект")
        return data

    async def health_check(self) -> bool:
        try:
            response = await self._request("GET", "/models")
        except AdapterUnavailable:
            return False
        except AdapterTimeout:
            return False
        return response.is_success

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 2000,
        response_format: str | None = None,
    ) -> LLMChatResult:
        chosen_model = model or self.text_model
        if not chosen_model:
            raise AdapterUnavailable("LLM не настроен: не задана текстовая модель")

        body: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format == "json":
            body["response_format"] = {"type": "json_object"}
        if self.extra_body:
            body.update(self.extra_body)

        response = await self._request("POST", "/chat/completions", json=body)
        if response.status_code != 200:
            raise self._error(response, "chat/completions")

        data = self._json_object(response, "chat/completions")
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AdapterResponseError("chat/completions: неожиданная структура ответа") from exc
        if not isinstance(content, str) or not content.strip():
            finish = choice.get("finish_reason")
            if finish == "length":
                raise AdapterResponseError(
                    "chat/completions: ответ обрезан по max_tokens (finish_reason=length); "
                    "если модель reasoning — отключите thinking или увеличьте лимит"
                )
            raise AdapterResponseError("chat/completions: пустой ответ модели")

        usage_raw = data.get("usage")
        if usage_raw is None:
            usage_raw = {}
        if not isinstance(usage_raw, dict):
            raise AdapterResponseError("chat/completions: неверная структура usage")
        for field in ("prompt_tokens", "completion_tokens"):
            value = usage_raw.get(field)
            if value is not None and (type(value) is not int or value < 0):
                raise AdapterResponseError("chat/completions: неверный счётчик токенов")
        return LLMChatResult(
            content=content,
            model=str(data.get("model") or chosen_model),
            usage=LLMUsage(
                prompt_tokens=usage_raw.get("prompt_tokens"),
                completion_tokens=usage_raw.get("completion_tokens"),
            ),
            raw=data,
        )

    async def embed(
        self,
        texts: list[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]:
        chosen_model = model or self.embedding_model
        if not chosen_model:
            raise AdapterUnavailable("LLM не настроен: не задана модель эмбеддингов")
        if not texts:
            return []

        response = await self._request(
            "POST",
            "/embeddings",
            json={"model": chosen_model, "input": texts},
        )
        if response.status_code != 200:
            raise self._error(response, "embeddings")

        data = self._json_object(response, "embeddings")
        items = data.get("data")
        if not isinstance(items, list):
            raise AdapterResponseError("embeddings: неожиданная структура ответа")
        if len(items) != len(texts):
            raise AdapterResponseError("embeddings: число векторов не совпадает с числом текстов")
        vectors_by_index: dict[int, list[float]] = {}
        for item in items:
            if not isinstance(item, dict):
                raise AdapterResponseError("embeddings: неожиданная структура ответа")
            index, vector = item.get("index"), item.get("embedding")
            if type(index) is not int or not 0 <= index < len(texts) or index in vectors_by_index:
                raise AdapterResponseError("embeddings: неверный или повторный индекс")
            if not isinstance(vector, list) or not vector:
                raise AdapterResponseError("embeddings: пустой или неверный вектор")
            try:
                valid = all(
                    type(value) in {int, float} and math.isfinite(value) for value in vector
                )
            except OverflowError:
                valid = False
            if not valid:
                raise AdapterResponseError("embeddings: неверные значения вектора")
            vectors_by_index[index] = vector
        return [vectors_by_index[index] for index in range(len(texts))]
