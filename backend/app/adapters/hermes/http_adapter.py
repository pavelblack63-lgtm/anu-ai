"""HTTP-реализация HermesAdapter (API server, порт 8642).

Все вызовы идут только по документированным эндпоинтам. Заголовок
`Idempotency-Key` обязателен для `POST /v1/runs` — он защищает от дублей.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.adapters.errors import (
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
)
from app.adapters.hermes.base import HermesHealth, HermesRunResult


class HttpHermesAdapter:
    """Hermes через документированный HTTP API server."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str = "",
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._owns_client = client is None
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = client or httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # --- Внутренние помощники ------------------------------------------

    def _safe_json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:  # некорректный JSON
            raise AdapterResponseError(
                f"Hermes вернул не-JSON (HTTP {response.status_code})"
            ) from exc
        if not isinstance(data, dict):
            raise AdapterResponseError("Hermes вернул JSON не-объект")
        return data

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}) or {})
        if self.api_key and "Authorization" not in headers:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if headers:
            kwargs["headers"] = headers
        try:
            return await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(f"Hermes не ответил за {self.timeout}s") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(f"Hermes недоступен: {exc}") from exc

    # --- Контракт -------------------------------------------------------

    async def health_check(self) -> HermesHealth:
        try:
            response = await self._request("GET", "/health")
        except AdapterUnavailable as exc:
            return HermesHealth(ok=False, status="unreachable", detail=str(exc))
        except AdapterTimeout as exc:
            return HermesHealth(ok=False, status="timeout", detail=str(exc))

        if response.status_code != 200:
            return HermesHealth(
                ok=False,
                status=f"http_{response.status_code}",
                detail=response.text[:300],
            )
        return HermesHealth(ok=True, status="ok")

    async def get_capabilities(self) -> dict[str, Any]:
        response = await self._request("GET", "/v1/capabilities")
        if response.status_code != 200:
            raise AdapterResponseError(
                f"/v1/capabilities: HTTP {response.status_code}: {response.text[:200]}"
            )
        return self._safe_json(response)

    async def run_task(
        self,
        task_type: str,
        payload: dict[str, Any],
        context: dict[str, Any],
        timeout_seconds: int,
        *,
        idempotency_key: str | None = None,
    ) -> HermesRunResult:
        key = idempotency_key or str(uuid.uuid4())
        body = {
            "task_type": task_type,
            "payload": payload,
            "context": context,
            "timeout_seconds": timeout_seconds,
        }
        response = await self._request(
            "POST",
            "/v1/runs",
            json=body,
            headers={"Idempotency-Key": key},
            timeout=timeout_seconds,
        )
        if response.status_code not in (200, 201, 202):
            raise AdapterResponseError(
                f"POST /v1/runs: HTTP {response.status_code}: {response.text[:300]}"
            )
        data = self._safe_json(response)
        run_id = str(data.get("run_id") or data.get("id") or "")
        if not run_id:
            raise AdapterResponseError("Hermes не вернул run_id")
        return self._to_result(run_id, data)

    async def get_run(self, task_id: str) -> HermesRunResult:
        response = await self._request("GET", f"/v1/runs/{task_id}")
        if response.status_code != 200:
            raise AdapterResponseError(f"GET /v1/runs/{task_id}: HTTP {response.status_code}")
        data = self._safe_json(response)
        return self._to_result(task_id, data)

    async def cancel_task(self, task_id: str) -> bool:
        response = await self._request("POST", f"/v1/runs/{task_id}/stop")
        return response.status_code in (200, 202, 204)

    @staticmethod
    def _to_result(run_id: str, data: dict[str, Any]) -> HermesRunResult:
        output = data.get("output")
        usage = data.get("usage")
        return HermesRunResult(
            run_id=run_id,
            status=str(data.get("status") or "unknown"),
            output=output if isinstance(output, dict) else None,
            usage=usage if isinstance(usage, dict) else None,
            raw=data,
        )
