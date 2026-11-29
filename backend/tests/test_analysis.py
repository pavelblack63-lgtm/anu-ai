"""Тесты анализа канала (Этап 4).

Проверяют:
  * эвристику классификации (unit);
  * создание справочников рубрик и сегментов;
  * тематическое профилирование реального архива;
  * Brand Voice Profile на реальных публикациях;
  * CRUD рубрик/сегментов/идей и отчёт через API.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.domain.models import (
    AudienceSegment,
    BrandVoiceExample,
    BrandVoiceProfile,
    Channel,
    ImportedMessage,
    MessageTheme,
    Rubric,
)
from app.services.channel_analysis import (
    CONFIDENCE_MAX,
    RUBRIC_KEYWORDS,
    SEGMENT_KEYWORDS,
    ChannelAnalysisService,
    _classify_text,
    _find_keywords,
    analyze_channel,
)
from app.services.telegram_import import import_export
from tests.paths import ORIGINAL_EXPORT, REAL_EXPORT

pytestmark = pytest.mark.skipif(not REAL_EXPORT.exists(), reason="реальный архив недоступен")


# =====================================================================
# Unit: эвристика классификации
# =====================================================================


def test_find_keywords_is_case_insensitive_and_stem_based() -> None:
    text = "Разбираем ГАРДЕРОБ: капсула на осень и базовые вещи."
    found = _find_keywords(text, RUBRIC_KEYWORDS["Гардероб"])
    assert "гардероб" in found
    assert "капсул" in found
    assert "вещ" in found


def test_classify_text_picks_most_matches() -> None:
    text = "Ассортимент, маржа, себестоимость и продажи коллекции."
    category, confidence, found = _classify_text(text, RUBRIC_KEYWORDS)
    # Больше всего совпадений у «Fashion Product» / «Бизнес одежды» / «Аналитика рынка»;
    # проверяем, что выбрана одна из них и confidence в допустимых границах.
    assert category in {
        "Fashion Product",
        "Бизнес одежды",
        "Аналитика рынка",
    }
    assert 0.5 <= confidence <= CONFIDENCE_MAX
    assert found


def test_classify_text_returns_none_without_matches() -> None:
    category, confidence, found = _classify_text("qwerty zxcv", RUBRIC_KEYWORDS)
    assert category is None
    assert confidence == 0.0
    assert found == []


def test_every_rubric_has_default_segment() -> None:
    from app.services.channel_analysis import RUBRIC_DEFAULT_SEGMENT

    assert set(RUBRIC_DEFAULT_SEGMENT) == set(RUBRIC_KEYWORDS)
    assert set(RUBRIC_DEFAULT_SEGMENT.values()) <= set(SEGMENT_KEYWORDS)


# =====================================================================
# Справочники
# =====================================================================


async def test_bootstrap_taxonomy_creates_base_entities(db_session) -> None:
    service = ChannelAnalysisService(db_session)
    segments = await service.ensure_base_segments()
    rubrics = await service.ensure_base_rubrics()
    await db_session.commit()

    assert {s.code for s in segments} == set(SEGMENT_KEYWORDS)
    assert {r.name for r in rubrics} == set(RUBRIC_KEYWORDS)

    # Рубрики связаны с сегментами по умолчанию
    segment_ids = {s.id for s in segments}
    assert all(r.target_segment_id in segment_ids for r in rubrics)

    # Доли контента не зашиты в код
    assert all(r.content_share_percent is None for r in rubrics)


async def test_bootstrap_is_idempotent(db_session) -> None:
    service = ChannelAnalysisService(db_session)
    await service.ensure_base_segments()
    await service.ensure_base_rubrics()
    await service.ensure_base_segments()
    await service.ensure_base_rubrics()
    await db_session.commit()

    segments = await db_session.scalar(select(func.count()).select_from(AudienceSegment))
    rubrics = await db_session.scalar(select(func.count()).select_from(Rubric))
    assert segments == len(SEGMENT_KEYWORDS)
    assert rubrics == len(RUBRIC_KEYWORDS)


# =====================================================================
# Сервис: классификация реального архива
# =====================================================================


async def _import_and_get_channel(db_session) -> Channel:
    await import_export(db_session, REAL_EXPORT, media_root=ORIGINAL_EXPORT)
    channel = await db_session.scalar(select(Channel))
    assert channel is not None
    return channel


async def test_classify_real_archive(db_session) -> None:
    channel = await _import_and_get_channel(db_session)
    service = ChannelAnalysisService(db_session)
    await service.ensure_base_segments()
    await service.ensure_base_rubrics()

    report = await service.classify_messages(channel.id)
    await db_session.commit()

    # Отчёт — только фактические данные
    assert report.total_messages == 2537
    assert report.messages_with_text == 1230
    assert report.messages_without_text == 1307
    assert report.messages_with_text + report.messages_without_text == 2537

    # Классификация честно помечена как эвристика
    assert report.classification_method == "keyword_heuristic"
    assert report.warnings

    # Суммы согласованы
    assert sum(report.rubric_distribution.values()) <= report.messages_classified
    assert report.messages_classified + report.unclassified == report.messages_with_text
    assert 0 <= report.classified_percent <= 100
    assert sum(report.segment_distribution.values()) <= report.messages_classified

    # Метки в БД: ровно по одной на классифицированное сообщение
    themes = await db_session.scalar(select(func.count()).select_from(MessageTheme))
    assert themes == report.messages_classified

    # Каждая метка ссылается на реальное сообщение архива
    rows = await db_session.execute(
        select(MessageTheme, ImportedMessage).join(
            ImportedMessage, ImportedMessage.id == MessageTheme.imported_message_id
        )
    )
    for theme, msg in rows.all():
        assert theme.channel_id == channel.id
        assert theme.source_ref == f"telegram_message_id={msg.telegram_message_id}"
        assert 0.0 <= float(theme.confidence) <= CONFIDENCE_MAX
        assert (msg.text or "").strip(), "метка не должна ссылаться на пустой текст"


async def test_reclassification_does_not_duplicate_themes(db_session) -> None:
    channel = await _import_and_get_channel(db_session)
    service = ChannelAnalysisService(db_session)
    await service.ensure_base_segments()
    await service.ensure_base_rubrics()

    first = await service.classify_messages(channel.id)
    await db_session.commit()
    count_first = await db_session.scalar(select(func.count()).select_from(MessageTheme))

    second = await service.classify_messages(channel.id)
    await db_session.commit()
    count_second = await db_session.scalar(select(func.count()).select_from(MessageTheme))

    assert count_first == count_second
    assert first.rubric_distribution == second.rubric_distribution
    assert first.segment_distribution == second.segment_distribution


async def test_brand_voice_profile_from_real_posts(db_session) -> None:
    channel = await _import_and_get_channel(db_session)
    report, profile = await analyze_channel(db_session, channel.id)
    await db_session.commit()

    assert report.messages_classified > 0
    assert profile.overall_character
    assert profile.undesirable_constructs
    assert profile.length_recommendation
    assert profile.structure_recommendation
    assert profile.is_active is True

    # Примеры ссылаются на реальные сообщения канала
    examples = (
        (
            await db_session.execute(
                select(BrandVoiceExample).where(BrandVoiceExample.profile_id == profile.id)
            )
        )
        .scalars()
        .all()
    )
    assert examples
    real_ids = set(
        (
            await db_session.execute(
                select(ImportedMessage.telegram_message_id).where(
                    ImportedMessage.channel_id == channel.id
                )
            )
        )
        .scalars()
        .all()
    )
    for example in examples:
        assert example.telegram_message_id in real_ids
        assert example.quote


async def test_brand_voice_rebuild_replaces_previous(db_session) -> None:
    channel = await _import_and_get_channel(db_session)
    service = ChannelAnalysisService(db_session)
    await service.ensure_base_segments()
    await service.ensure_base_rubrics()
    await service.classify_messages(channel.id)

    await service.build_brand_voice_profile(channel.id)
    await db_session.commit()
    first_count = await db_session.scalar(select(func.count()).select_from(BrandVoiceProfile))

    await service.build_brand_voice_profile(channel.id)
    await db_session.commit()
    second_count = await db_session.scalar(select(func.count()).select_from(BrandVoiceProfile))

    assert first_count == 1
    assert second_count == 1


# =====================================================================
# API
# =====================================================================


async def test_analysis_api_end_to_end(api_client) -> None:
    # 1) Импорт архива
    resp = await api_client.post("/api/v1/import", params={"media_root": str(ORIGINAL_EXPORT)})
    assert resp.status_code == 200, resp.text
    assert resp.json()["imported_messages"] == 2537

    channels = (await api_client.get("/api/v1/channels")).json()
    channel_id = channels[0]["id"]

    # 2) Bootstrap справочников
    resp = await api_client.post("/api/v1/analysis/bootstrap")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"segments": 3, "rubrics": 9}

    # Повторный bootstrap не дублирует
    resp = await api_client.post("/api/v1/analysis/bootstrap")
    assert resp.json() == {"segments": 3, "rubrics": 9}

    # 3) Классификация
    resp = await api_client.post("/api/v1/analysis/classify", params={"channel_id": channel_id})
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert report["total_messages"] == 2537
    assert report["messages_with_text"] == 1230
    assert report["classification_method"] == "keyword_heuristic"
    assert report["warnings"]

    # 4) Отчёт без побочных эффектов — те же числа
    resp = await api_client.get("/api/v1/analysis/report", params={"channel_id": channel_id})
    assert resp.status_code == 200
    assert resp.json()["messages_classified"] == report["messages_classified"]

    # 5) Справочники
    rubrics = (await api_client.get("/api/v1/analysis/rubrics")).json()
    segments = (await api_client.get("/api/v1/analysis/segments")).json()
    assert len(rubrics) == 9
    assert len(segments) == 3

    # 6) Метки с source_ref
    resp = await api_client.get(
        "/api/v1/analysis/themes",
        params={"channel_id": channel_id, "limit": 10},
    )
    assert resp.status_code == 200
    themes = resp.json()
    assert len(themes) == 10
    assert all(t["source_ref"].startswith("telegram_message_id=") for t in themes)

    # 7) Brand Voice Profile
    resp = await api_client.post("/api/v1/analysis/brand-voice", params={"channel_id": channel_id})
    assert resp.status_code == 200, resp.text
    profile = resp.json()
    assert profile["overall_character"]
    assert isinstance(profile["examples"], list)

    resp = await api_client.get("/api/v1/analysis/brand-voice", params={"channel_id": channel_id})
    assert resp.status_code == 200
    assert resp.json()["id"] == profile["id"]

    # 8) CRUD идей контента
    rubric_id = rubrics[0]["id"]
    segment_id = segments[0]["id"]
    resp = await api_client.post(
        "/api/v1/analysis/ideas",
        json={
            "channel_id": channel_id,
            "title": "Капсула на осень",
            "description": "Разбор сезонной капсулы для B2C.",
            "goal": "Вовлечение",
            "format": "подборка",
            "rubric_id": rubric_id,
            "segment_id": segment_id,
            "needs_image": True,
            "priority": 5,
        },
    )
    assert resp.status_code == 201, resp.text
    idea = resp.json()
    assert idea["channel_id"] == channel_id
    idea_id = idea["id"]

    resp = await api_client.get("/api/v1/analysis/ideas")
    assert resp.status_code == 200
    assert any(i["id"] == idea_id for i in resp.json())

    resp = await api_client.put(
        f"/api/v1/analysis/ideas/{idea_id}",
        json={"status": "accepted", "priority": 10},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "accepted"
    assert resp.json()["priority"] == 10

    resp = await api_client.delete(f"/api/v1/analysis/ideas/{idea_id}")
    assert resp.status_code == 204

    resp = await api_client.get(f"/api/v1/analysis/ideas/{idea_id}")
    assert resp.status_code == 404


async def test_analysis_unknown_channel_returns_404(api_client) -> None:
    missing = "00000000-0000-0000-0000-000000000000"

    resp = await api_client.post("/api/v1/analysis/classify", params={"channel_id": missing})
    assert resp.status_code == 404

    resp = await api_client.get("/api/v1/analysis/report", params={"channel_id": missing})
    assert resp.status_code == 404


async def test_create_idea_requires_valid_channel(api_client) -> None:
    resp = await api_client.post(
        "/api/v1/analysis/ideas",
        json={
            "channel_id": "00000000-0000-0000-0000-000000000000",
            "title": "Идея",
            "description": "Описание",
        },
    )
    assert resp.status_code == 404


async def test_rubric_crud_api(api_client) -> None:
    resp = await api_client.post(
        "/api/v1/analysis/rubrics",
        json={
            "name": "Сезонный обзор",
            "slug": "seasonal_review",
            "description": "Обзоры сезонных коллекций",
            "priority": 3,
            "content_share_percent": 15,
        },
    )
    assert resp.status_code == 201, resp.text
    rubric = resp.json()
    assert rubric["content_share_percent"] == 15
    rubric_id = rubric["id"]

    # Дубликат slug → 409
    resp = await api_client.post(
        "/api/v1/analysis/rubrics",
        json={"name": "Дубль", "slug": "seasonal_review"},
    )
    assert resp.status_code == 409

    resp = await api_client.put(f"/api/v1/analysis/rubrics/{rubric_id}", json={"is_active": False})
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False

    resp = await api_client.delete(f"/api/v1/analysis/rubrics/{rubric_id}")
    assert resp.status_code == 204

    resp = await api_client.get(f"/api/v1/analysis/rubrics/{rubric_id}")
    assert resp.status_code == 404


async def test_segment_crud_api(api_client) -> None:
    resp = await api_client.post(
        "/api/v1/analysis/segments",
        json={"code": "TEST_SEG", "name": "Тестовый сегмент"},
    )
    assert resp.status_code == 201, resp.text
    segment_id = resp.json()["id"]

    resp = await api_client.post(
        "/api/v1/analysis/segments",
        json={"code": "TEST_SEG", "name": "Дубль"},
    )
    assert resp.status_code == 409

    resp = await api_client.put(
        f"/api/v1/analysis/segments/{segment_id}", json={"name": "Обновлён"}
    )
    assert resp.status_code == 200
    assert resp.json()["name"] == "Обновлён"

    resp = await api_client.delete(f"/api/v1/analysis/segments/{segment_id}")
    assert resp.status_code == 204
