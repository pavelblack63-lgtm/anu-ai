"""Unit-тесты адаптеров Hermes и LLM (без сети, на MockTransport)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.adapters.errors import (
    AdapterAuthError,
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
    AIUnavailable,
)
from app.adapters.hermes.http_adapter import HttpHermesAdapter
from app.adapters.llm.openai_compatible import OpenAICompatibleAdapter
from app.agents.orchestrator import (
    AIResult,
    Orchestrator,
    PromptLoader,
    parse_json_content,
)


def _json_response(payload: dict[str, Any], status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(payload).encode())


# =====================================================================
# Hermes
# =====================================================================


def _hermes_handler(calls: list[httpx.Request]):
    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path == "/health":
            return _json_response({"status": "ok"})
        if path == "/v1/capabilities":
            return _json_response({"features": ["runs"], "version": "1.0"})
        if path == "/v1/runs" and request.method == "POST":
            return _json_response({"run_id": "run-1", "status": "pending"}, status=202)
        if path == "/v1/runs/run-1":
            return _json_response(
                {
                    "run_id": "run-1",
                    "status": "completed",
                    "output": {"content": "готово"},
                    "usage": {"tokens": 10},
                }
            )
        if path == "/v1/runs/run-1/stop":
            return httpx.Response(202)
        return httpx.Response(404)

    return handler


async def test_hermes_health_capabilities_and_run() -> None:
    calls: list[httpx.Request] = []
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_hermes_handler(calls)),
        base_url="http://hermes",
    )
    adapter = HttpHermesAdapter("http://hermes", api_key="secret", client=client)

    health = await adapter.health_check()
    assert health.ok is True

    caps = await adapter.get_capabilities()
    assert caps["features"] == ["runs"]

    result = await adapter.run_task(
        "text_generation",
        {"prompt": "hi"},
        {"role": "post_writer"},
        30,
        idempotency_key="idem-123",
    )
    assert result.run_id == "run-1"
    assert result.status == "pending"

    completed = await adapter.get_run("run-1")
    assert completed.status == "completed"
    assert completed.output == {"content": "готово"}

    assert await adapter.cancel_task("run-1") is True

    # Idempotency-Key передан в POST /v1/runs
    post = next(c for c in calls if c.method == "POST" and c.url.path == "/v1/runs")
    assert post.headers["Idempotency-Key"] == "idem-123"
    # API-ключ ушёл в Authorization, но не в тело
    assert post.headers["Authorization"] == "Bearer secret"
    await client.aclose()


async def test_hermes_unreachable_and_timeout() -> None:
    async def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow")

    client = httpx.AsyncClient(transport=httpx.MockTransport(unreachable), base_url="http://hermes")
    adapter = HttpHermesAdapter("http://hermes", client=client)
    health = await adapter.health_check()
    assert health.ok is False and health.status == "unreachable"
    await client.aclose()

    client = httpx.AsyncClient(transport=httpx.MockTransport(timeout), base_url="http://hermes")
    adapter = HttpHermesAdapter("http://hermes", client=client)
    health = await adapter.health_check()
    assert health.ok is False and health.status == "timeout"
    with pytest.raises(AdapterTimeout):
        await adapter.run_task("text_generation", {}, {}, 5)
    await client.aclose()


async def test_hermes_invalid_json_raises() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://hermes")
    adapter = HttpHermesAdapter("http://hermes", client=client)
    with pytest.raises(AdapterResponseError):
        await adapter.get_capabilities()
    await client.aclose()


# =====================================================================
# LLM (OpenAI-compatible)
# =====================================================================


def _llm_handler(calls: list[httpx.Request]):
    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/models":
            return _json_response({"data": [{"id": "m"}]})
        if request.url.path == "/chat/completions":
            return _json_response(
                {
                    "model": "test-model",
                    "choices": [{"message": {"content": '{"ok": true}'}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3},
                }
            )
        if request.url.path == "/embeddings":
            body = json.loads(request.content)
            count = len(body["input"])
            return _json_response(
                {"data": [{"index": i, "embedding": [float(i), 1.0, 0.0]} for i in range(count)]}
            )
        return httpx.Response(404)

    return handler


async def test_llm_chat_and_embed() -> None:
    calls: list[httpx.Request] = []
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_llm_handler(calls)),
        base_url="http://llm",
    )
    adapter = OpenAICompatibleAdapter(
        "http://llm", "key", text_model="test-model", embedding_model="emb", client=client
    )

    assert await adapter.health_check() is True

    result = await adapter.chat(
        [{"role": "user", "content": "hi"}],
        response_format="json",
    )
    assert result.content == '{"ok": true}'
    assert result.model == "test-model"
    assert result.usage.prompt_tokens == 5

    chat_call = next(c for c in calls if c.url.path == "/chat/completions")
    body = json.loads(chat_call.content)
    assert body["response_format"] == {"type": "json_object"}
    assert chat_call.headers["Authorization"] == "Bearer key"

    vectors = await adapter.embed(["a", "b"])
    assert vectors == [[0.0, 1.0, 0.0], [1.0, 1.0, 0.0]]
    await client.aclose()


async def test_llm_extra_body_merged_into_request() -> None:
    calls: list[httpx.Request] = []
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_llm_handler(calls)),
        base_url="http://llm",
    )
    adapter = OpenAICompatibleAdapter(
        "http://llm",
        "key",
        text_model="test-model",
        client=client,
        extra_body={"thinking": {"type": "disabled"}},
    )
    await adapter.chat([{"role": "user", "content": "hi"}], response_format="json")
    body = json.loads(next(c for c in calls if c.url.path == "/chat/completions").content)
    assert body["thinking"] == {"type": "disabled"}
    assert body["response_format"] == {"type": "json_object"}
    await client.aclose()


async def test_llm_empty_content_on_length_has_clear_error() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return _json_response(
            {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://llm")
    adapter = OpenAICompatibleAdapter("http://llm", "k", text_model="m", client=client)
    with pytest.raises(AdapterResponseError) as exc_info:
        await adapter.chat([{"role": "user", "content": "x"}])
    assert "max_tokens" in str(exc_info.value)
    await client.aclose()


async def test_llm_requires_key_and_handles_errors() -> None:
    with pytest.raises(AdapterUnavailable):
        OpenAICompatibleAdapter("http://llm", "")

    async def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(unauthorized), base_url="http://llm")
    adapter = OpenAICompatibleAdapter("http://llm", "super-secret", text_model="m", client=client)
    with pytest.raises(AdapterResponseError) as exc_info:
        await adapter.chat([{"role": "user", "content": "x"}])
    # Сообщение не раскрывает ключ
    assert "super-secret" not in str(exc_info.value)
    await client.aclose()


async def test_llm_embed_count_mismatch() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"data": [{"index": 0, "embedding": [1.0]}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://llm")
    adapter = OpenAICompatibleAdapter("http://llm", "k", embedding_model="e", client=client)
    with pytest.raises(AdapterResponseError):
        await adapter.embed(["a", "b"])
    await client.aclose()


# =====================================================================
# Orchestrator
# =====================================================================


class FakeHermes:
    def __init__(self, *, fail: bool = False, output: str = "hermes result") -> None:
        self.fail = fail
        self.output = output
        self.cancelled: list[str] = []

    async def health_check(self):  # pragma: no cover - не используется
        raise NotImplementedError

    async def get_capabilities(self):  # pragma: no cover
        return {}

    async def run_task(self, task_type, payload, context, timeout_seconds, *, idempotency_key=None):
        if self.fail:
            raise AdapterUnavailable("hermes down")
        from app.adapters.hermes.base import HermesRunResult

        return HermesRunResult(
            run_id="r1", status="completed", output={"content": self.output}, raw={}
        )

    async def get_run(self, task_id):  # pragma: no cover
        raise NotImplementedError

    async def cancel_task(self, task_id):
        self.cancelled.append(task_id)
        return True

    async def aclose(self):
        return None


class FakeLLM:
    provider_name = "fake"

    def __init__(self, content: str = '{"items": []}') -> None:
        self.content = content
        self.calls = 0

    async def health_check(self) -> bool:
        return True

    async def chat(
        self,
        messages,
        *,
        model=None,
        temperature=0.7,
        max_tokens=2000,
        response_format=None,
    ):
        from app.adapters.llm.base import LLMChatResult

        self.calls += 1
        return LLMChatResult(content=self.content, model="fake")

    async def embed(self, texts, *, model=None):
        return [[0.0] * 1536 for _ in texts]

    async def aclose(self):
        return None


async def test_orchestrator_prefers_hermes(tmp_path) -> None:
    (tmp_path / "post_writer").mkdir()
    (tmp_path / "post_writer" / "system.md").write_text("SYS", encoding="utf-8")
    llm = FakeLLM()
    orch = Orchestrator(hermes=FakeHermes(), llm=llm, prompts_dir=tmp_path)

    result = await orch.run("text_generation", {"prompt": "x"})
    assert result.source == "hermes"
    assert result.content == "hermes result"
    assert llm.calls == 0


async def test_orchestrator_falls_back_to_llm(tmp_path) -> None:
    (tmp_path / "post_writer").mkdir()
    (tmp_path / "post_writer" / "system.md").write_text("SYS", encoding="utf-8")
    llm = FakeLLM(content="готовый текст")
    orch = Orchestrator(hermes=FakeHermes(fail=True), llm=llm, prompts_dir=tmp_path)

    result = await orch.run("text_generation", {"prompt": "x"})
    assert result.source == "llm"
    assert result.content == "готовый текст"
    assert llm.calls == 1


async def test_orchestrator_requires_hermes_for_research(tmp_path) -> None:
    orch = Orchestrator(hermes=FakeHermes(fail=True), llm=FakeLLM(), prompts_dir=tmp_path)
    with pytest.raises(AIUnavailable):
        await orch.run("research", {"topic": "x"})


async def test_orchestrator_json_retry_then_error(tmp_path) -> None:
    (tmp_path / "post_writer").mkdir()
    (tmp_path / "post_writer" / "system.md").write_text("SYS", encoding="utf-8")
    llm = FakeLLM(content="это не JSON")
    orch = Orchestrator(hermes=None, llm=llm, prompts_dir=tmp_path)
    with pytest.raises(AdapterResponseError):
        await orch.run("text_generation", {}, json_output=True)
    assert llm.calls == 2  # одна повторная попытка


def test_parse_json_content_handles_fences() -> None:
    assert parse_json_content('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_content('пояснение {"a": 2} конец') == {"a": 2}
    assert parse_json_content("не json") is None


def test_prompt_loader_falls_back_to_orchestrator(tmp_path) -> None:
    (tmp_path / "orchestrator").mkdir()
    (tmp_path / "orchestrator" / "system.md").write_text("ORCH", encoding="utf-8")
    loader = PromptLoader(tmp_path)
    assert loader.load("unknown_role") == "ORCH"


def test_ai_result_is_dataclass() -> None:
    result = AIResult(source="llm", task_type="summarize", role="channel_analyst", content="ok")
    assert result.data is None


# ---------------------------------------------------------------------------
# Реальный контракт Hermes API server: POST /v1/runs {"input","instructions"}
# ---------------------------------------------------------------------------


async def test_hermes_run_uses_real_runs_contract() -> None:
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "POST" and request.url.path == "/v1/runs":
            return _json_response({"run_id": "run-9", "status": "queued"}, status=202)
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://hermes")
    adapter = HttpHermesAdapter("http://hermes", api_key="secret", client=client)

    result = await adapter.run_task(
        "text_generation",
        {"prompt": "напиши пост"},
        {"role": "post_writer", "system_prompt": "SYSTEM RULES"},
        30,
    )

    assert result.run_id == "run-9"
    assert result.status == "queued"
    assert len(calls) == 1
    body = json.loads(calls[0].content)
    assert set(body) <= {"input", "instructions"}
    assert isinstance(body["input"], str)
    assert "text_generation" in body["input"] and "напиши пост" in body["input"]
    assert body["instructions"] == "SYSTEM RULES"
    await client.aclose()


async def test_hermes_run_wraps_string_output() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/runs/run-1":
            return _json_response(
                {
                    "run_id": "run-1",
                    "status": "completed",
                    "output": "Done.",
                    "usage": {"total_tokens": 5},
                }
            )
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://hermes")
    adapter = HttpHermesAdapter("http://hermes", api_key="secret", client=client)

    result = await adapter.get_run("run-1")

    assert result.status == "completed"
    assert result.output == {"content": "Done."}
    assert result.usage == {"total_tokens": 5}
    await client.aclose()


async def test_hermes_auth_error_is_reported_honestly() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": {"message": "Invalid gateway API key"}}, status=401)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://hermes")
    adapter = HttpHermesAdapter("http://hermes", api_key="bad", client=client)

    health = await adapter.health_check()
    assert health.ok is False
    assert health.status == "unauthorized"

    with pytest.raises(AdapterAuthError):
        await adapter.run_task("text_generation", {}, {}, 5)
    await client.aclose()


async def test_hermes_health_protocol_error() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>oops</html>")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://hermes")
    adapter = HttpHermesAdapter("http://hermes", api_key="k", client=client)

    health = await adapter.health_check()
    assert health.ok is False
    assert health.status == "protocol_error"
    await client.aclose()


async def test_hermes_base_url_keeps_profile_prefix() -> None:
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path.endswith("/health"):
            return _json_response({"status": "ok"})
        if request.url.path.endswith("/v1/runs"):
            return _json_response({"run_id": "r1", "status": "queued"}, status=202)
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = HttpHermesAdapter("http://hermes:8642/p/manu", api_key="secret", client=client)

    health = await adapter.health_check()
    assert health.ok is True
    await adapter.run_task("text_generation", {}, {}, 5)

    assert seen == [
        "http://hermes:8642/p/manu/health",
        "http://hermes:8642/p/manu/v1/runs",
    ]
    await client.aclose()
