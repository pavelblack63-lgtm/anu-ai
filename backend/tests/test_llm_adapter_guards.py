"""No live providers: malformed HTTP responses and adapter ownership."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.adapters.errors import AdapterResponseError
from app.adapters.llm.openai_compatible import OpenAICompatibleAdapter
from app.api.deps import scoped_embedding_adapter, scoped_llm_adapter
from app.core.config import get_settings
from app.services import ai_runtime


@pytest.mark.parametrize("status", [301, 401, 403, 404, 429, 500])
async def test_llm_health_not_ready_for_http_errors(status):
    async with httpx.AsyncClient(
        base_url="https://unused.invalid",
        transport=httpx.MockTransport(lambda req: httpx.Response(status)),
    ) as client:
        adapter = OpenAICompatibleAdapter("https://unused.invalid", "fake", client=client)
        assert not await adapter.health_check()


@pytest.mark.parametrize("operation", ["chat", "embed"])
@pytest.mark.parametrize("body", [b"not-json-sensitive", b"[]", b"null", b"{}"])
async def test_malformed_http_200_raises_typed_error(operation, body):
    async with httpx.AsyncClient(
        base_url="https://unused.invalid",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body)),
    ) as client:
        adapter = OpenAICompatibleAdapter(
            "https://unused.invalid", "fake", text_model="text", embedding_model="emb",
            client=client,
        )
        with pytest.raises(AdapterResponseError) as exc:
            if operation == "chat":
                await adapter.chat([{"role": "user", "content": "test"}])
            else:
                await adapter.embed(["test"])
        assert "not-json-sensitive" not in str(exc.value)


@pytest.mark.parametrize("usage", [["bad"], {"prompt_tokens": "9"}, {"completion_tokens": -1}])
async def test_malformed_usage_is_typed(usage):
    body = {"choices": [{"message": {"content": "valid text"}}], "usage": usage}
    async with httpx.AsyncClient(
        base_url="https://unused.invalid",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)),
    ) as client:
        adapter = OpenAICompatibleAdapter(
            "https://unused.invalid", "fake", text_model="text", client=client,
        )
        with pytest.raises(AdapterResponseError):
            await adapter.chat([{"role": "user", "content": "test"}])


@pytest.mark.parametrize(
    "items",
    [
        [{"index": 0, "embedding": [1]}, {"index": 0, "embedding": [2]}],
        [{"index": "0", "embedding": [1]}, {"index": 1, "embedding": [2]}],
        [{"index": 0, "embedding": ["wrong"]}, {"index": 1, "embedding": [2]}],
    ],
)
async def test_malformed_embeddings_are_typed(items):
    async with httpx.AsyncClient(
        base_url="https://unused.invalid",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"data": items})),
    ) as client:
        adapter = OpenAICompatibleAdapter(
            "https://unused.invalid", "fake", embedding_model="emb", client=client,
        )
        with pytest.raises(AdapterResponseError):
            await adapter.embed(["one", "two"])


def _client():
    return SimpleNamespace(aclose=AsyncMock())


async def test_worker_closes_discarded_env_and_skips_disabled_hermes(monkeypatch):
    monkeypatch.setattr(get_settings(), "hermes_enabled", False)
    env, db = _client(), _client()
    monkeypatch.setattr(ai_runtime, "build_env_llm_adapter", lambda: env)
    monkeypatch.setattr(ai_runtime, "resolve_llm_adapter", AsyncMock(return_value=db))
    hermes_factory = Mock(side_effect=AssertionError("Disabled Hermes must not allocate"))
    monkeypatch.setattr(ai_runtime, "build_hermes_adapter", hermes_factory)
    orchestrator = await ai_runtime.build_orchestrator(object())
    hermes_factory.assert_not_called()
    env.aclose.assert_awaited_once()
    db.aclose.assert_not_called()
    assert orchestrator.llm is db and orchestrator.hermes is None
    await ai_runtime.close_owned_orchestrator(orchestrator)
    db.aclose.assert_awaited_once()


async def test_worker_closes_selected_env_and_hermes_once(monkeypatch):
    monkeypatch.setattr(get_settings(), "hermes_enabled", True)
    env, hermes = _client(), _client()
    monkeypatch.setattr(ai_runtime, "build_env_llm_adapter", lambda: env)
    monkeypatch.setattr(ai_runtime, "resolve_llm_adapter", AsyncMock(return_value=env))
    monkeypatch.setattr(ai_runtime, "build_hermes_adapter", lambda: hermes)
    orchestrator = await ai_runtime.build_orchestrator(object())
    env.aclose.assert_not_called()
    hermes.aclose.assert_not_called()
    await ai_runtime.close_owned_orchestrator(orchestrator)
    env.aclose.assert_awaited_once()
    hermes.aclose.assert_awaited_once()


async def test_worker_closes_client_on_failed_construction(monkeypatch):
    monkeypatch.setattr(get_settings(), "hermes_enabled", True)
    env, db = _client(), _client()
    monkeypatch.setattr(ai_runtime, "build_env_llm_adapter", lambda: env)
    monkeypatch.setattr(ai_runtime, "resolve_llm_adapter", AsyncMock(return_value=db))
    monkeypatch.setattr(
        ai_runtime, "build_hermes_adapter", Mock(side_effect=RuntimeError("test failure"))
    )
    with pytest.raises(RuntimeError, match="test failure"):
        await ai_runtime.build_orchestrator(object())
    env.aclose.assert_awaited_once()
    db.aclose.assert_awaited_once()


async def test_worker_closes_env_if_resolution_raises(monkeypatch):
    env = _client()
    monkeypatch.setattr(ai_runtime, "build_env_llm_adapter", lambda: env)
    monkeypatch.setattr(
        ai_runtime, "resolve_llm_adapter", AsyncMock(side_effect=RuntimeError("test failure"))
    )
    with pytest.raises(RuntimeError, match="test failure"):
        await ai_runtime.build_orchestrator(object())
    env.aclose.assert_awaited_once()


async def test_cleanup_failure_does_not_skip_other_client():
    llm, hermes = _client(), _client()
    llm.aclose.side_effect = RuntimeError("close failed")
    await ai_runtime.close_owned_orchestrator(SimpleNamespace(llm=llm, hermes=hermes))
    llm.aclose.assert_awaited_once()
    hermes.aclose.assert_awaited_once()


@pytest.mark.parametrize("dependency", [scoped_llm_adapter, scoped_embedding_adapter])
async def test_request_scope_closes_only_owned_client(dependency):
    env, db = _client(), _client()
    owned = dependency(db, env)
    assert await anext(owned) is db
    await owned.aclose()
    db.aclose.assert_awaited_once()
    cached = dependency(env, env)
    assert await anext(cached) is env
    await cached.aclose()
    env.aclose.assert_not_called()
