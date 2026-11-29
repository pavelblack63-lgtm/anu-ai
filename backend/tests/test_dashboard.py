"""Тесты Dashboard-сводки и публичных настроек."""

from __future__ import annotations

from datetime import UTC, datetime

from app.domain.models import (
    AudienceSegment,
    BrandVoiceProfile,
    Channel,
    ContentIdea,
    ImportedMessage,
    KnowledgeChunk,
    KnowledgeDocument,
    MediaAsset,
    MessageTheme,
    Rubric,
)


async def test_dashboard_empty(api_client) -> None:
    resp = await api_client.get("/api/v1/dashboard/summary")
    assert resp.status_code == 200
    body = resp.json()
    assert body["channel"] is None
    assert body["messages"]["total"] == 0
    assert body["messages"]["with_text"] == 0
    assert body["analysis"]["classified"] == 0
    assert body["analysis"]["brand_voice"] is False
    assert body["media"]["total"] == 0
    assert body["ideas"]["total"] == 0
    assert body["knowledge"] == {"documents": 0, "chunks": 0}
    assert body["status"]["database"] == "ok"
    assert body["status"]["auth_required"] is False


async def test_dashboard_reflects_real_data(db_session, api_client) -> None:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    db_session.add(channel)
    await db_session.flush()

    msg_with_text = ImportedMessage(
        channel_id=channel.id,
        telegram_message_id=1,
        date=datetime.now(UTC),
        message_type="message",
        text="Гардероб на осень",
    )
    msg_empty = ImportedMessage(
        channel_id=channel.id,
        telegram_message_id=2,
        date=datetime.now(UTC),
        message_type="message",
        text="",
    )
    rubric = Rubric(name="Гардероб", slug="garderob-dash")
    segment = AudienceSegment(code="B2C_STYLE", name="B2C")
    db_session.add_all([msg_with_text, msg_empty, rubric, segment])
    await db_session.flush()

    db_session.add(
        MessageTheme(
            channel_id=channel.id,
            imported_message_id=msg_with_text.id,
            rubric_id=rubric.id,
            segment_id=segment.id,
            confidence=0.8,
            source_ref="telegram_message_id=1",
        )
    )
    db_session.add(
        BrandVoiceProfile(
            channel_id=channel.id,
            overall_character="Экспертный голос",
            is_active=True,
        )
    )
    db_session.add(
        MediaAsset(
            channel_id=channel.id,
            identity="1:photo:a.jpg",
            telegram_message_id=1,
            kind="photo",
            source_type="telegram_import",
            status="copied",
            local_path="aa/a.jpg",
            rights_status="clear",
            is_active=True,
        )
    )
    db_session.add(
        ContentIdea(
            channel_id=channel.id,
            title="Идея",
            description="Описание",
            status="proposed",
        )
    )
    document = KnowledgeDocument(title="Документ", source_type="manual", content="текст")
    db_session.add(document)
    await db_session.flush()
    db_session.add(KnowledgeChunk(document_id=document.id, chunk_index=0, content="текст"))
    await db_session.commit()

    resp = await api_client.get("/api/v1/dashboard/summary")
    assert resp.status_code == 200
    body = resp.json()

    assert body["channel"]["telegram_id"] == 1224099327
    assert body["messages"]["total"] == 2
    assert body["messages"]["with_text"] == 1
    assert body["messages"]["by_type"] == {"message": 2}

    assert body["analysis"] == {
        "classified": 1,
        "rubrics": 1,
        "segments": 1,
        "brand_voice": True,
    }
    assert body["media"] == {
        "total": 1,
        "copied": 1,
        "by_rights": {"clear": 1},
    }
    assert body["ideas"] == {"total": 1, "by_status": {"proposed": 1}}
    assert body["knowledge"] == {"documents": 1, "chunks": 1}


async def test_public_settings_shape(api_client) -> None:
    resp = await api_client.get("/api/v1/settings/public")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {
        "environment",
        "auth_required",
        "hermes_enabled",
        "llm_configured",
        "image_search_configured",
        "image_generation_configured",
        "telegram_bot_configured",
        "publishing_configured",
    }
    # Секретов в ответе нет
    assert "jwt_secret" not in body
    assert "api_key" not in str(body).lower()
