"""Client for the local Codex service. The socket is never served by the public API."""

import httpx

from app.adapters.errors import AdapterResponseError, AdapterUnavailable


class CodexAdapter:
    def __init__(self, socket_path: str) -> None:
        self.socket_path = socket_path

    async def complete(self, prompt: str, *, timeout: int) -> str:  # noqa: ASYNC109
        async with httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(uds=self.socket_path),
            timeout=httpx.Timeout(timeout + 10, connect=3),
            base_url="http://manu-codex",
        ) as client:
            try:
                response = await client.post("/run", json={"prompt": prompt, "timeout": timeout})
            except httpx.HTTPError as exc:
                raise AdapterUnavailable("Сервис Codex на сервере недоступен") from exc
        if response.status_code in {429, 502, 503, 504}:
            raise AdapterUnavailable("Codex занят или не завершил задачу. Повторите запрос.")
        try:
            response.raise_for_status()
            text = response.json()["text"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("empty response")
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            raise AdapterResponseError("Сервис Codex вернул некорректный результат") from exc
        return text
