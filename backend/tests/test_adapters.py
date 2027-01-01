"""Unit-тесты адаптеров Codex и LLM (без сети, на MockTransport)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.adapters.errors import (
    AdapterResponseError,
    AdapterUnavailable,
    AIUnavailable,
)
from app.adapters.llm.openai_compatible import OpenAICompatibleAdapter
from app.agents.orchestrator import (
    AIResult,
    Orchestrator,
    PromptLoader,
    parse_json_content,
)


def _json_response(payload: dict[str, Any], status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(payload).encode())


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


class FakeCodex:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    async def complete(self, prompt, *, timeout):  # noqa: ASYNC109
        assert prompt and timeout
        if self.fail:
            raise AdapterUnavailable("Codex недоступен")
        return '{"answer": "Codex"}'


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


async def test_orchestrator_prefers_codex(tmp_path) -> None:
    llm = FakeLLM()
    orch = Orchestrator(codex=FakeCodex(), llm=llm, prompts_dir=tmp_path)
    result = await orch.run("research", {}, json_output=True)
    assert result.source == "codex"
    assert result.data == {"answer": "Codex"}
    assert llm.calls == 0


async def test_orchestrator_surfaces_codex_failure(tmp_path) -> None:
    llm = FakeLLM()
    orch = Orchestrator(codex=FakeCodex(fail=True), llm=llm, prompts_dir=tmp_path)
    with pytest.raises(AdapterUnavailable):
        await orch.run("research", {})
    assert llm.calls == 0


async def test_orchestrator_without_provider_fails(tmp_path) -> None:
    orch = Orchestrator(llm=None, prompts_dir=tmp_path)
    with pytest.raises(AIUnavailable, match="Codex"):
        await orch.run("text_generation", {})


async def test_orchestrator_json_retry_then_error(tmp_path) -> None:
    (tmp_path / "post_writer").mkdir()
    (tmp_path / "post_writer" / "system.md").write_text("SYS", encoding="utf-8")
    llm = FakeLLM(content="это не JSON")
    orch = Orchestrator(llm=llm, prompts_dir=tmp_path)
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
