"""API-тесты AI-слоя: агенты, Hermes, LLM-классификация, идеи, знания.

Внешние адаптеры подменяются через `app.dependency_overrides` — живые
ключи и сеть не нужны.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.adapters.errors import AIUnavailable
from app.adapters.hermes.base import HermesHealth
from app.agents.orchestrator import AIResult
from app.api.deps import get_hermes_adapter, get_llm_adapter, get_orchestrator
from app.core.config import get_settings
from app.domain.models import Channel, ImportedMessage, MessageTheme
from app.main import app


@pytest.fixture
def overrides():
    """Изолирует dependency_overrides между тестами."""
    previous = dict(app.dependency_overrides)
    app.dependency_overrides = dict(previous)
    yield app.dependency_overrides
    app.dependency_overrides = previous


class FakeOrchestrator:
    def __init__(self, data: dict | None = None, content: str = "ok") -> None:
        self.data = data or {}
        self.content = content
        self.is_available = True
        self.calls: list[str] = []

    async def run(
        self, task_type, payload, context=None, *, json_output=False, timeout_seconds=None
    ):
        self.calls.append(task_type)
        if task_type == "classification":
            rubrics = (context or {}).get("rubrics") or [None]
            segments = (context or {}).get("segments") or [None]
            items = [
                {
                    "id": m["id"],
                    "rubric": rubrics[0],
                    "segment": segments[0],
                    "confidence": 0.85,
                }
                for m in payload.get("messages", [])
            ]
            return AIResult(
                source="llm",
                task_type=task_type,
                role="channel_analyst",
                content="{}",
                data={"items": items},
            )
        return AIResult(
            source="llm",
            task_type=task_type,
            role="post_writer",
            content=self.content,
            data=self.data,
        )


class FailingOrchestrator:
    is_available = False

    async def run(self, *args, **kwargs):
        raise AIUnavailable("нет исполнителя")


class FakeHermes:
    async def health_check(self):
        return HermesHealth(ok=True, status="ok")

    async def get_capabilities(self):
        return {"features": ["runs"], "version": "test"}


class FakeEmbedder:
    provider_name = "fake"

    async def health_check(self) -> bool:
        return True

    async def chat(self, *args, **kwargs):  # pragma: no cover
        raise NotImplementedError

    async def embed(self, texts, *, model=None):
        return [[0.1] * 1536 for _ in texts]

    async def aclose(self) -> None:
        return None


async def _seed_channel_with_messages(db_session) -> Channel:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    db_session.add(channel)
    await db_session.flush()

    for idx, text in enumerate(["Гардероб на осень", "Тренды сезона"], start=1):
        db_session.add(
            ImportedMessage(
                channel_id=channel.id,
                telegram_message_id=idx,
                date=datetime.now(UTC),
                message_type="message",
                text=text,
                has_media=False,
                media_count=0,
            )
        )
    await db_session.commit()
    return channel


# =====================================================================
# Роли и выполнение задач
# =====================================================================


async def test_agent_roles(api_client) -> None:
    resp = await api_client.get("/api/v1/agents/roles")
    assert resp.status_code == 200
    roles = resp.json()
    assert len(roles) == 11
    codes = {r["code"] for r in roles}
    assert {"orchestrator", "post_writer", "fact_checker", "content_strategist"} <= codes


async def test_agents_run_unknown_task(api_client) -> None:
    resp = await api_client.post(
        "/api/v1/agents/run", json={"task_type": "hack_the_planet", "payload": {}}
    )
    assert resp.status_code == 422


async def test_agents_run_with_orchestrator(api_client, overrides) -> None:
    overrides[get_orchestrator] = lambda: FakeOrchestrator(content="текст поста")
    resp = await api_client.post(
        "/api/v1/agents/run",
        json={"task_type": "text_generation", "payload": {"prompt": "x"}},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source"] == "llm"
    assert body["content"] == "текст поста"
    assert body["role"] == "post_writer"


async def test_agents_run_returns_503_without_ai(api_client, overrides) -> None:
    overrides[get_orchestrator] = lambda: FailingOrchestrator()
    resp = await api_client.post(
        "/api/v1/agents/run", json={"task_type": "research", "payload": {}}
    )
    assert resp.status_code == 503


# =====================================================================
# Hermes
# =====================================================================


async def test_hermes_health_and_capabilities(api_client, overrides) -> None:
    overrides[get_hermes_adapter] = lambda: FakeHermes()

    resp = await api_client.get("/api/v1/hermes/health")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    resp = await api_client.get("/api/v1/hermes/capabilities")
    assert resp.status_code == 200
    assert resp.json()["capabilities"]["features"] == ["runs"]


async def test_hermes_health_not_configured(api_client, overrides, monkeypatch) -> None:
    """HERMES_ENABLED=false -> честный статус not_configured, без сетевой пробы."""
    settings = get_settings()
    monkeypatch.setattr(settings, "hermes_enabled", False)

    resp = await api_client.get("/api/v1/hermes/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["status"] == "not_configured"


# =====================================================================
# LLM-классификация
# =====================================================================


async def test_classify_llm_endpoint(db_session, api_client, overrides) -> None:
    channel = await _seed_channel_with_messages(db_session)

    # Справочники нужны для валидации рубрик/сегментов
    resp = await api_client.post("/api/v1/analysis/bootstrap")
    assert resp.status_code == 200

    orchestrator = FakeOrchestrator()
    overrides[get_orchestrator] = lambda: orchestrator

    resp = await api_client.post(
        "/api/v1/analysis/classify-llm",
        params={"channel_id": str(channel.id)},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["classification_method"] == "llm"
    assert body["messages_sent"] == 2
    assert body["report"]["messages_classified"] == 2
    assert orchestrator.calls == ["classification"]

    themes = (await db_session.execute(select(MessageTheme))).scalars().all()
    assert len(themes) == 2
    assert all(t.classification_method == "llm" for t in themes)
    assert all(float(t.confidence) == pytest.approx(0.85) for t in themes)
    assert all(t.source_ref.startswith("telegram_message_id=") for t in themes)


async def test_classify_llm_without_ai_returns_503(db_session, api_client, overrides) -> None:
    channel = await _seed_channel_with_messages(db_session)
    overrides[get_orchestrator] = lambda: FailingOrchestrator()

    resp = await api_client.post(
        "/api/v1/analysis/classify-llm",
        params={"channel_id": str(channel.id)},
    )
    assert resp.status_code == 503


async def test_classify_llm_unknown_channel(api_client, overrides) -> None:
    overrides[get_orchestrator] = lambda: FakeOrchestrator()
    resp = await api_client.post(
        "/api/v1/analysis/classify-llm",
        params={"channel_id": str(uuid.uuid4())},
    )
    assert resp.status_code == 404


# =====================================================================
# Генерация идей
# =====================================================================


async def test_ideas_generate_endpoint(db_session, api_client, overrides) -> None:
    channel = await _seed_channel_with_messages(db_session)
    await api_client.post("/api/v1/analysis/bootstrap")

    orchestrator = FakeOrchestrator(
        data={
            "ideas": [
                {
                    "title": "Капсула на осень",
                    "description": "Разбор капсулы.",
                    "segment": "B2C_STYLE",
                    "rubric": "Гардероб",
                    "needs_research": False,
                    "needs_image": True,
                    "priority": 5,
                }
            ]
        }
    )
    overrides[get_orchestrator] = lambda: orchestrator

    resp = await api_client.post(
        "/api/v1/analysis/ideas/generate",
        json={"channel_id": str(channel.id), "count": 3},
    )
    assert resp.status_code == 201, resp.text
    ideas = resp.json()
    assert len(ideas) == 1
    assert ideas[0]["status"] == "proposed"
    assert ideas[0]["channel_id"] == str(channel.id)
    assert orchestrator.calls == ["idea_generation"]


async def test_ideas_generate_without_ai_returns_503(db_session, api_client, overrides) -> None:
    channel = await _seed_channel_with_messages(db_session)
    overrides[get_orchestrator] = lambda: FailingOrchestrator()

    resp = await api_client.post(
        "/api/v1/analysis/ideas/generate",
        json={"channel_id": str(channel.id)},
    )
    assert resp.status_code == 503


# =====================================================================
# База знаний
# =====================================================================


async def test_knowledge_ingest_and_search(api_client, overrides) -> None:
    overrides[get_llm_adapter] = lambda: FakeEmbedder()

    resp = await api_client.post(
        "/api/v1/knowledge/documents",
        json={
            "title": "Тренды 2026",
            "source_type": "manual",
            "content": "Сезонные тренды и силуэты.",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["chunks"] >= 1
    assert body["embedded"] is True

    resp = await api_client.post(
        "/api/v1/knowledge/search",
        json={"query": "тренды", "limit": 5},
    )
    assert resp.status_code == 200, resp.text
    hits = resp.json()
    assert len(hits) >= 1
    assert hits[0]["document_title"] == "Тренды 2026"
    assert "distance" in hits[0]

    resp = await api_client.get("/api/v1/knowledge/documents")
    assert resp.status_code == 200
    assert len(resp.json()) == 1


async def test_knowledge_without_llm(api_client) -> None:
    resp = await api_client.post(
        "/api/v1/knowledge/documents",
        json={
            "title": "Без эмбеддингов",
            "source_type": "manual",
            "content": "Текст для хранения.",
        },
    )
    assert resp.status_code == 201
    assert resp.json()["embedded"] is False

    resp = await api_client.post("/api/v1/knowledge/search", json={"query": "текст"})
    assert resp.status_code == 503
