"""Тесты AI-сервисов: генератор идей и база знаний (без сети)."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.adapters.errors import AdapterResponseError, AdapterUnavailable, AIUnavailable
from app.agents.orchestrator import AIResult
from app.domain.models import (
    AudienceSegment,
    Channel,
    KnowledgeChunk,
    KnowledgeDocument,
    Rubric,
)
from app.services.idea_generator import IdeaGenerator
from app.services.knowledge import KnowledgeService, chunk_text


async def _make_channel(session) -> tuple[Channel, AudienceSegment, Rubric]:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    segment = AudienceSegment(code="B2C_STYLE", name="B2C")
    rubric = Rubric(name="Гардероб", slug="garderob", priority=5)
    session.add_all([channel, segment, rubric])
    await session.flush()
    return channel, segment, rubric


# =====================================================================
# IdeaGenerator
# =====================================================================


class FakeRunner:
    def __init__(self, data: dict) -> None:
        self.data = data
        self.calls: list[str] = []

    async def run(
        self, task_type, payload, context=None, *, json_output=False, timeout_seconds=None
    ):
        self.calls.append(task_type)
        return AIResult(
            source="llm",
            task_type=task_type,
            role="content_strategist",
            content="{}",
            data=self.data,
        )


async def test_idea_generator_filters_invalid_and_urls(db_session) -> None:
    channel, segment, rubric = await _make_channel(db_session)
    runner = FakeRunner(
        {
            "ideas": [
                {
                    "title": "Капсула на осень",
                    "description": "Разбор сезонной капсулы.",
                    "goal": "Вовлечение",
                    "format": "подборка",
                    "segment": "B2C_STYLE",
                    "rubric": "Гардероб",
                    "needs_research": False,
                    "needs_image": True,
                    "priority": 7,
                },
                {
                    "title": "Фейковый источник",
                    "description": "Смотрите https://fake.example/study",
                    "segment": "B2C_STYLE",
                    "rubric": "Гардероб",
                },
                {"title": "", "description": "без заголовка"},
                {
                    "title": "Без сопоставления",
                    "description": "Неизвестные рубрика/сегмент",
                    "segment": "UNKNOWN",
                    "rubric": "Нет такой",
                },
            ]
        }
    )
    generator = IdeaGenerator(db_session, runner)
    ideas = await generator.generate(channel.id, count=5)
    await db_session.commit()

    assert len(ideas) == 2  # валидная + без сопоставления
    valid = next(i for i in ideas if i.title == "Капсула на осень")
    assert valid.status == "proposed"
    assert valid.segment_id == segment.id
    assert valid.rubric_id == rubric.id
    assert valid.needs_image is True

    unmatched = next(i for i in ideas if i.title == "Без сопоставления")
    assert unmatched.segment_id is None
    assert unmatched.rubric_id is None

    # Идея с URL отброшена
    assert all("fake.example" not in i.description for i in ideas)


async def test_idea_generator_requires_runner(db_session) -> None:
    channel, _, _ = await _make_channel(db_session)
    generator = IdeaGenerator(db_session, None)
    with pytest.raises(AIUnavailable):
        await generator.generate(channel.id)


async def test_idea_generator_empty_response_raises(db_session) -> None:
    channel, _, _ = await _make_channel(db_session)
    generator = IdeaGenerator(db_session, FakeRunner({"ideas": []}))
    with pytest.raises(AdapterResponseError):
        await generator.generate(channel.id)


async def test_idea_generator_unknown_channel(db_session) -> None:
    import uuid

    generator = IdeaGenerator(db_session, FakeRunner({"ideas": []}))
    with pytest.raises(ValueError):
        await generator.generate(uuid.uuid4())


# =====================================================================
# KnowledgeService
# =====================================================================


def test_chunk_text_splits_with_overlap() -> None:
    assert chunk_text("") == []
    short = "короткий текст"
    assert chunk_text(short, size=100) == [short]

    text = "a" * 250
    chunks = chunk_text(text, size=100, overlap=20)
    assert len(chunks) == 3
    assert all(len(c) <= 100 for c in chunks)


class FakeEmbedder:
    provider_name = "fake"

    def __init__(self, dim: int = 1536) -> None:
        self.dim = dim

    async def health_check(self) -> bool:
        return True

    async def chat(self, *args, **kwargs):  # pragma: no cover
        raise NotImplementedError

    async def embed(self, texts, *, model=None):
        vectors = []
        for text in texts:
            if text.strip().startswith("A"):
                vector = [1.0, 0.0] + [0.0] * (self.dim - 2)
            else:
                vector = [0.0, 1.0] + [0.0] * (self.dim - 2)
            vectors.append(vector)
        return vectors

    async def aclose(self) -> None:
        return None


async def test_knowledge_without_llm_stores_without_embeddings(db_session) -> None:
    service = KnowledgeService(db_session, None)
    _, chunks, embedded = await service.add_document(
        title="Заметка",
        source_type="manual",
        content="Текст заметки",
    )
    await db_session.commit()

    assert embedded is False
    assert chunks == 1
    chunk = await db_session.scalar(select(KnowledgeChunk))
    assert chunk is not None
    assert chunk.embedding is None

    with pytest.raises(AdapterUnavailable):
        await service.search("заметка")


async def test_knowledge_ingest_and_search_order(db_session) -> None:
    service = KnowledgeService(db_session, FakeEmbedder())
    doc_a, _, embedded_a = await service.add_document(
        title="Документ A", source_type="manual", content="A"
    )
    await service.add_document(title="Документ B", source_type="manual", content="B")
    await db_session.commit()

    assert embedded_a is True

    hits = await service.search("A", limit=2)
    assert len(hits) == 2
    assert hits[0].document_id == doc_a.id
    assert hits[0].distance <= hits[1].distance

    documents = await service.list_documents()
    assert len(documents) >= 2


async def test_knowledge_rejects_wrong_embedding_dimension(db_session) -> None:
    service = KnowledgeService(db_session, FakeEmbedder(dim=3))
    with pytest.raises(AdapterResponseError):
        await service.add_document(
            title="Плохой вектор",
            source_type="manual",
            content="текст",
        )


async def test_knowledge_empty_document_rejected(db_session) -> None:
    service = KnowledgeService(db_session, None)
    with pytest.raises(ValueError):
        await service.add_document(title="Пусто", source_type="manual", content="   ")


async def test_knowledge_counts_chunks(db_session) -> None:
    service = KnowledgeService(db_session, None)
    long_text = "слово " * 400
    await service.add_document(title="Длинный", source_type="manual", content=long_text)
    await db_session.commit()
    count = await db_session.scalar(select(func.count()).select_from(KnowledgeChunk))
    assert count > 1
    docs = await db_session.scalar(select(func.count()).select_from(KnowledgeDocument))
    assert docs == 1
