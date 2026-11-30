"""Тесты журнала вызовов и расчёта затрат (§10)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.adapters.errors import AdapterUnavailable
from app.adapters.llm.base import LLMChatResult, LLMUsage
from app.adapters.llm.recording import RecordingLLMAdapter
from app.domain.models import ModelConfig
from app.services.model_calls import (
    CallOutcome,
    CallRecorder,
    compute_cost,
    list_calls,
    usage_summary,
)
from app.services.model_configs import ModelConfigService


class FakeInner:
    """Минимальный LLM-адаптер для проверки обёртки."""

    provider_name = "fake-provider"

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def health_check(self) -> bool:
        return True

    async def chat(self, messages, *, model=None, temperature=0.7, max_tokens=2000,
                   response_format=None) -> LLMChatResult:
        self.calls += 1
        if self.fail:
            raise AdapterUnavailable("провайдер недоступен")
        return LLMChatResult(
            content='{"ok": true}',
            model=model or "fake-model",
            usage=LLMUsage(prompt_tokens=1000, completion_tokens=500),
        )

    async def embed(self, texts, *, model=None):
        if self.fail:
            raise AdapterUnavailable("провайдер недоступен")
        return [[0.1, 0.2] for _ in texts]

    async def aclose(self) -> None:
        return None


async def _config(session, **overrides) -> ModelConfig:
    service = ModelConfigService(session)
    data = {
        "name": "priced-model",
        "provider": "openai",
        "model": "priced-model-v1",
        "purpose": "text",
        "api_key": "sk-test-key-1234",
        "priority": 1,
        "input_cost_per_1k": 2.0,
        "output_cost_per_1k": 6.0,
    }
    data.update(overrides)
    config = await service.create_config(**data)
    # журнал пишется отдельной сессией — конфиг должен быть закоммичен
    await session.commit()
    return config


# ------------------------------------------------------------- Арифметика


def test_compute_cost_math():
    inp, out, total = compute_cost(1000, 500, 2.0, 6.0)
    assert (inp, out, total) == (2.0, 3.0, 5.0)


def test_compute_cost_without_prices_or_tokens():
    assert compute_cost(1000, 500, None, None) == (None, None, None)
    assert compute_cost(None, None, 2.0, 6.0) == (None, None, None)


# ---------------------------------------------------------------- Запись


async def test_recorder_writes_call_with_cost(db_session):
    config = await _config(db_session)
    recorder = CallRecorder(purpose="text")

    call = await recorder.record(
        CallOutcome(
            provider="openai",
            model="priced-model-v1",
            purpose="unspecified",
            status="ok",
            prompt_tokens=1000,
            completion_tokens=500,
            latency_ms=42,
        )
    )

    assert call is not None
    assert call.model_config_id == config.id
    assert call.purpose == "text"  # назначение взято из конфига
    assert call.total_tokens == 1500
    assert float(call.input_cost) == 2.0
    assert float(call.output_cost) == 3.0
    assert float(call.total_cost) == 5.0
    assert call.currency == "USD"


async def test_recorder_without_config_keeps_cost_empty(db_session):
    recorder = CallRecorder()
    call = await recorder.record(
        CallOutcome(provider="custom", model="unknown-model", status="ok", prompt_tokens=10)
    )
    assert call is not None
    assert call.model_config_id is None
    assert call.total_cost is None  # цен нет — не выдумываем


async def test_recorder_swallows_storage_errors(monkeypatch):
    class BrokenFactory:
        def __call__(self):
            raise RuntimeError("БД недоступна")

    monkeypatch.setattr("app.services.model_calls.get_session_factory", lambda: BrokenFactory())
    recorder = CallRecorder()
    call = await recorder.record(CallOutcome(provider="x", model="y", status="ok"))
    assert call is None  # ошибка записи не пробрасывается


# ---------------------------------------------------------------- Обёртка


async def test_wrapper_records_successful_chat(db_session):
    await _config(db_session)
    adapter = RecordingLLMAdapter(FakeInner(), purpose="text")

    result = await adapter.chat([{"role": "user", "content": "привет"}], model="priced-model-v1")

    assert result.content == '{"ok": true}'
    calls = await list_calls(db_session)
    assert len(calls) == 1
    assert calls[0].status == "ok"
    assert calls[0].operation == "chat"
    assert calls[0].prompt_tokens == 1000
    assert calls[0].completion_tokens == 500
    assert float(calls[0].total_cost) == 5.0
    assert calls[0].latency_ms is not None


async def test_wrapper_records_error_and_reraises(db_session):
    adapter = RecordingLLMAdapter(FakeInner(fail=True), purpose="research")

    with pytest.raises(AdapterUnavailable):
        await adapter.chat([{"role": "user", "content": "x"}], model="m")

    calls = await list_calls(db_session, status="error")
    assert len(calls) == 1
    assert calls[0].purpose == "research"
    assert "AdapterUnavailable" in (calls[0].error or "")
    assert calls[0].total_cost is None


async def test_wrapper_records_embeddings_without_tokens(db_session):
    adapter = RecordingLLMAdapter(FakeInner(), purpose="embeddings")
    vectors = await adapter.embed(["текст"], model="embed-model")
    assert vectors == [[0.1, 0.2]]

    calls = await list_calls(db_session, purpose="embeddings")
    assert len(calls) == 1
    assert calls[0].operation == "embed"
    assert calls[0].prompt_tokens is None
    assert calls[0].total_cost is None


async def test_wrapper_delegates_identity_and_health(db_session):
    adapter = RecordingLLMAdapter(FakeInner())
    assert adapter.provider_name == "fake-provider"
    assert await adapter.health_check() is True
    await adapter.aclose()


async def test_recorder_failure_does_not_break_call(monkeypatch):
    class ExplodingRecorder(CallRecorder):
        async def record(self, outcome):
            raise RuntimeError("журнал недоступен")

    adapter = RecordingLLMAdapter(FakeInner(), recorder=ExplodingRecorder())
    result = await adapter.chat([{"role": "user", "content": "x"}])
    assert result.model == "fake-model"


# -------------------------------------------------------- Отчёты и выборки


async def test_list_calls_filters(db_session):
    recorder = CallRecorder()
    await recorder.record(CallOutcome(provider="p", model="m1", purpose="text", status="ok"))
    await recorder.record(CallOutcome(provider="p", model="m2", purpose="research", status="error"))

    assert len(await list_calls(db_session, purpose="text")) == 1
    assert len(await list_calls(db_session, status="error")) == 1
    assert len(await list_calls(db_session, model="m1")) == 1
    future = datetime(2100, 1, 1, tzinfo=UTC)
    assert await list_calls(db_session, since=future) == []


async def test_usage_summary_aggregates(db_session):
    await _config(db_session)
    recorder = CallRecorder()
    await recorder.record(
        CallOutcome(
            provider="openai",
            model="priced-model-v1",
            purpose="text",
            prompt_tokens=1000,
            completion_tokens=500,
            latency_ms=100,
        )
    )
    await recorder.record(
        CallOutcome(provider="openai", model="priced-model-v1", purpose="text", status="error")
    )

    summary = await usage_summary(db_session, days=7)
    assert summary["calls"] == 2
    assert summary["errors"] == 1
    assert summary["prompt_tokens"] == 1000
    assert summary["completion_tokens"] == 500
    assert summary["total_cost"] == 5.0
    assert summary["period_days"] == 7
    assert summary["by_model"][0]["model"] == "priced-model-v1"
    assert summary["by_model"][0]["calls"] == 2
