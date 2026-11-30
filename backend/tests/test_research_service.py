"""Тесты Research Engine: правила источников и утверждений (§6.4)."""

from __future__ import annotations

import uuid

import pytest

from app.domain.models import Channel, Post
from app.services.auth import create_owner
from app.services.research import (
    ClaimNotFound,
    ResearchError,
    ResearchService,
    SourceNotFound,
)


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=2224099327, title="MANU Research", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    return channel


async def _post(session) -> Post:
    channel = await _channel(session)
    post = Post(channel_id=channel.id, title="Черновик", status="DRAFT")
    session.add(post)
    await session.flush()
    return post


def _source_kwargs(**overrides):
    data = {
        "title": "Отчёт о рынке одежды 2026",
        "url": "https://fashionconsulting.ru/report-2026",
        "summary": "Анализ российского рынка одежды и динамики спроса за 2025 год.",
        "source_type": "report",
        "trust_level": 4,
        "author": "Fashion Consulting",
        "key_points": ["рынок вырос на 7%"],
        "topics": ["fashion", "market"],
    }
    data.update(overrides)
    return data


# ------------------------------------------------------------- Источники


async def test_create_source_stores_metadata(db_session):
    service = ResearchService(db_session)
    source = await service.create_source(**_source_kwargs())

    assert source.id is not None
    assert source.url == "https://fashionconsulting.ru/report-2026"
    assert source.trust_level == 4
    assert source.accessed_at is not None
    assert source.key_points == ["рынок вырос на 7%"]


async def test_duplicate_url_rejected(db_session):
    service = ResearchService(db_session)
    await service.create_source(**_source_kwargs())

    with pytest.raises(ResearchError, match="уже есть"):
        await service.create_source(**_source_kwargs(title="Другой заголовок"))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/report",
        "http://test.local/x",
        "ftp://fashion.ru/report",
        "fashion.ru/report",
        "",
    ],
)
async def test_placeholder_or_invalid_url_rejected(db_session, url):
    service = ResearchService(db_session)
    with pytest.raises(ResearchError):
        await service.create_source(**_source_kwargs(url=url))


async def test_unknown_source_type_rejected(db_session):
    service = ResearchService(db_session)
    with pytest.raises(ResearchError, match="тип источника"):
        await service.create_source(**_source_kwargs(source_type="blogpost"))


async def test_trust_level_range_enforced(db_session):
    service = ResearchService(db_session)
    with pytest.raises(ResearchError, match="от 1 до 5"):
        await service.create_source(**_source_kwargs(trust_level=9))


async def test_update_and_delete_source(db_session):
    service = ResearchService(db_session)
    source = await service.create_source(**_source_kwargs())

    updated = await service.update_source(
        source.id, trust_level=5, summary="Уточнённый обзор рынка."
    )
    assert updated.trust_level == 5

    await service.delete_source(source.id)
    with pytest.raises(SourceNotFound):
        await service.get_source(source.id)


# ----------------------------------------------------------- Утверждения


async def test_fact_requires_trust(db_session):
    service = ResearchService(db_session)
    weak = await service.create_source(
        **_source_kwargs(
            url="https://blog.example-fashion.ru/post",
            source_type="article",
            trust_level=2,
        )
    )
    with pytest.raises(ResearchError, match="FACT"):
        await service.add_claim(weak.id, text="Средняя маржа в сегменте 62%", claim_type="FACT")

    # то же утверждение как FORECAST допустимо без высокого доверия
    claim = await service.add_claim(
        weak.id, text="Ожидается рост маржи в сегменте", claim_type="FORECAST"
    )
    assert claim.claim_type == "FORECAST"


async def test_metric_claim_requires_evidence_source(db_session):
    service = ResearchService(db_session)
    article = await service.create_source(
        **_source_kwargs(
            url="https://fashionmag.ru/column/2026",
            source_type="article",
            trust_level=5,
        )
    )
    with pytest.raises(ResearchError, match="statistics, report или study"):
        await service.add_claim(
            article.id, text="Спрос на верхнюю одежду вырос на 12% за год", claim_type="FACT"
        )

    stats = await service.create_source(
        **_source_kwargs(
            url="https://rosstat.gov.ru/retail-2026",
            source_type="statistics",
            trust_level=5,
        )
    )
    claim = await service.add_claim(
        stats.id, text="Спрос на верхнюю одежду вырос на 12% за год", claim_type="FACT"
    )
    assert claim.claim_type == "FACT"


async def test_claim_type_validated(db_session):
    service = ResearchService(db_session)
    source = await service.create_source(**_source_kwargs())
    with pytest.raises(ResearchError, match="тип утверждения"):
        await service.add_claim(source.id, text="Что-то про рынок", claim_type="RUMOR")


async def test_attach_detach_and_summary(db_session):
    service = ResearchService(db_session)
    post = await _post(db_session)
    source = await service.create_source(**_source_kwargs())

    fact = await service.add_claim(
        source.id, text="Рынок одежды вырос на 7% в 2025", claim_type="FACT", post_id=post.id
    )
    await service.add_claim(source.id, text="Рост продолжится в 2026", claim_type="FORECAST")

    summary = await service.post_research(post.id)
    assert summary["total"] == 1
    assert summary["by_type"] == {"FACT": 1}
    assert summary["unverified"] == 1
    assert len(summary["sources"]) == 1

    await service.detach_claim(fact.id)
    assert (await service.post_research(post.id))["total"] == 0

    await service.attach_claim(fact.id, post.id)
    assert (await service.post_research(post.id))["total"] == 1


async def test_attach_to_missing_post_rejected(db_session):
    service = ResearchService(db_session)
    source = await service.create_source(**_source_kwargs())
    claim = await service.add_claim(source.id, text="Отраслевой показатель", claim_type="OPINION")

    with pytest.raises(ResearchError, match="не найдена"):
        await service.attach_claim(claim.id, uuid.uuid4())


async def test_verify_requires_owner_and_resets_on_edit(db_session):
    service = ResearchService(db_session)
    owner = await create_owner(db_session, email="owner@research.test", password="secret123")
    source = await service.create_source(**_source_kwargs())
    claim = await service.add_claim(source.id, text="Рынок вырос на 7%", claim_type="FACT")

    verified = await service.verify_claim(claim.id, owner)
    assert verified.verified is True
    assert verified.verified_by_id == owner.id

    edited = await service.update_claim(claim.id, text="Рынок вырос на 9%")
    assert edited.verified is False
    assert edited.verified_by_id is None


async def test_delete_claim_and_missing_lookup(db_session):
    service = ResearchService(db_session)
    source = await service.create_source(**_source_kwargs())
    claim = await service.add_claim(source.id, text="Мнение стилиста", claim_type="OPINION")

    await service.delete_claim(claim.id)
    with pytest.raises(ClaimNotFound):
        await service.get_claim(claim.id)


async def test_cascade_delete_removes_claims(db_session):
    service = ResearchService(db_session)
    source = await service.create_source(**_source_kwargs())
    await service.add_claim(source.id, text="Тезис источника", claim_type="INTERPRETATION")

    await service.delete_source(source.id)
    remaining = await service.list_claims()
    assert remaining == []
