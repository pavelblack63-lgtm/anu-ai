"""Тест runtime-выбора: конфиг из БД управляет адаптером (§10)."""

from __future__ import annotations

from app.adapters.llm.recording import RecordingLLMAdapter
from app.api.deps import get_embedding_adapter_current, get_llm_adapter_current
from app.services.model_configs import ModelConfigService


async def test_db_config_overrides_env_adapter(db_session):
    service = ModelConfigService(db_session)
    await service.create_config(
        name="runtime-text",
        provider="custom",
        model="db-model",
        base_url="http://127.0.0.1:8799/v1",
        api_key="db-key-9999",
        purpose="text",
        priority=1,
        timeout_seconds=15,
        input_cost_per_1k=1.0,
        output_cost_per_1k=2.0,
    )
    await db_session.commit()

    adapter = await get_llm_adapter_current(session=db_session, env_llm=None)

    assert isinstance(adapter, RecordingLLMAdapter)
    assert adapter.base_url == "http://127.0.0.1:8799/v1"
    assert adapter.text_model == "db-model"


async def test_env_adapter_used_when_db_empty(db_session):
    class FakeEnv:
        provider_name = "env"

    fake = FakeEnv()
    adapter = await get_llm_adapter_current(session=db_session, env_llm=fake)
    assert adapter is fake


async def test_embedding_config_used_for_embeddings(db_session):
    service = ModelConfigService(db_session)
    await service.create_config(
        name="runtime-embeddings",
        provider="custom",
        model="embed-model",
        base_url="http://127.0.0.1:8799/v1",
        api_key="db-key-9999",
        purpose="embeddings",
        priority=1,
    )
    await db_session.commit()

    adapter = await get_embedding_adapter_current(session=db_session, env_llm=None)
    assert isinstance(adapter, RecordingLLMAdapter)
    assert adapter.embedding_model == "embed-model"
    assert adapter.text_model == ""
    assert await get_llm_adapter_current(session=db_session, env_llm=None) is None
