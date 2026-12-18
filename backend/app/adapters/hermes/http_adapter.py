"""HTTP-реализация HermesAdapter (API server, порт 8642).

Контракт — реальный Hermes API server (OpenAI-совместимый HTTP):
  GET  /health                  → {"status": "ok", ...} (без авторизации)
  GET  /v1/capabilities         → {"object": "hermes.api_server.capabilities", ...}
  POST /v1/runs                 → 202 {"run_id", "status"}
        тело: {"input": "<текст>", "instructions": "<system prompt>"?}
        + заголовок Idempotency-Key (защита от дублей)
  GET  /v1/runs/{run_id}        → {"run_id", "status", "output", "usage", ...}
  POST /v1/runs/{run_id}/stop   → 200 {"run_id", "status": "stopping"}

Поля `task_type`/`payload`/`context` в контракте Hermes отсутствуют — адаптер
сериализует их в `input`, а `context.system_prompt` уходит в `instructions`.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx

from app.adapters.errors import (
    AdapterAuthError,
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
)
from app.adapters.hermes.base import HermesHealth, HermesRunResult

# Сколько символов полезной нагрузки уходит в один input (Hermes ждёт текст)
MAX_RUN_INPUT_CHARS = 8000


def _build_run_input(
    task_type: str,
    payload: dict[str, Any],
    context: dict[str, Any],
) -> tuple[str, str]:
    """Собирает (input, instructions) для POST /v1/runs."""
    raw_context = dict(context or {})
    instructions = str(raw_context.pop("system_prompt", "") or "").strip()
    parts = [f"Тип задачи: {task_type}"]
    if payload:
        parts.append(
            "Данные задачи (JSON):\n"
            + json.dumps(payload, ensure_ascii=False)[:MAX_RUN_INPUT_CHARS]
        )
    if raw_context:
        parts.append(
            "Контекст (JSON):\n"
            + json.dumps(raw_context, ensure_ascii=False)[:MAX_RUN_INPUT_CHARS]
        )
    return "\n\n".join(parts), instructions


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
        # MANU обращается к multiplex-слушателю Hermes через /p/<profile>/...
        # (docs/multi-profile-gateways): префикс пути сохраняется при склейке URL.
        parsed = httpx.URL(self.base_url)
        self._origin = f"{parsed.scheme}://{parsed.netloc.decode()}"
        self._path_prefix = parsed.path.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._owns_client = client is None
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = client or httpx.AsyncClient(
            headers=headers,
            timeout=timeout,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # --- Внутренние помощники ------------------------------------------

    def _url(self, path: str) -> str:
        """Полный URL: origin + префикс профиля (если есть) + путь эндпоинта."""
        return f"{self._origin}{self._path_prefix}{path}"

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
            return await self._client.request(method, self._url(path), **kwargs)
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

        if response.status_code in (401, 403):
            return HermesHealth(
                ok=False,
                status="unauthorized",
                detail=f"HTTP {response.status_code}: проверьте API_SERVER_KEY/HERMES_API_KEY",
            )
        if response.status_code != 200:
            return HermesHealth(
                ok=False,
                status=f"http_{response.status_code}",
                detail=response.text[:300],
            )
        try:
            data = response.json()
        except ValueError:
            return HermesHealth(
                ok=False, status="protocol_error", detail="Hermes вернул не-JSON на /health"
            )
        if not isinstance(data, dict) or data.get("status") != "ok":
            return HermesHealth(
                ok=False,
                status="protocol_error",
                detail=f"неожиданный ответ /health: {str(data)[:200]}",
            )
        return HermesHealth(ok=True, status="ok")

    async def get_capabilities(self) -> dict[str, Any]:
        response = await self._request("GET", "/v1/capabilities")
        if response.status_code in (401, 403):
            raise AdapterAuthError(
                f"/v1/capabilities: HTTP {response.status_code}: "
                "проверьте API_SERVER_KEY/HERMES_API_KEY"
            )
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
        user_input, instructions = _build_run_input(task_type, payload, context)
        body: dict[str, Any] = {"input": user_input}
        if instructions:
            body["instructions"] = instructions
        response = await self._request(
            "POST",
            "/v1/runs",
            json=body,
            headers={"Idempotency-Key": key},
            timeout=timeout_seconds,
        )
        if response.status_code in (401, 403):
            raise AdapterAuthError(
                f"POST /v1/runs: HTTP {response.status_code}: "
                "проверьте API_SERVER_KEY/HERMES_API_KEY"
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
        raw_output = data.get("output")
        if isinstance(raw_output, dict):
            output: dict[str, Any] | None = raw_output
        elif isinstance(raw_output, str) and raw_output.strip():
            # Реальный Hermes отдаёт output строкой
            output = {"content": raw_output}
        else:
            output = None
        usage = data.get("usage")
        return HermesRunResult(
            run_id=run_id,
            status=str(data.get("status") or "unknown"),
            output=output,
            usage=usage if isinstance(usage, dict) else None,
            raw=data,
        )
