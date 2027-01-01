"""Тесты Dashboard-сводки и публичных настроек."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.config import get_settings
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
from app.services.model_configs import ModelConfigService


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


async def test_dashboard_uses_database_text_model_before_environment(
    db_session, api_client, monkeypatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_base_url", "https://env.example/v1")
    monkeypatch.setattr(settings, "llm_api_key", "test-env-key")
    monkeypatch.setattr(settings, "llm_model_text", "env-text")
    service = ModelConfigService(db_session)
    await service.create_config(
        name="dashboard-disabled", provider="openai", model="disabled",
        purpose="text", priority=1, enabled=False,
    )
    await service.create_config(
        name="dashboard-text", provider="openai", model="db-text",
        purpose="text", priority=2, api_key="test-dashboard-key",
    )
    await db_session.commit()

    resp = await api_client.get("/api/v1/dashboard/summary")
    assert resp.status_code == 200
    status = resp.json()["status"]
    assert status["llm_configured"] is True
    assert status["llm_source"] == "database"
    assert status["llm_model"] == "db-text"
    assert "test-dashboard-key" not in resp.text
    assert "test-env-key" not in resp.text


async def test_dashboard_uses_anymodel_environment_fallback(api_client, monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "anymodel_base_url", "https://env.example/v1")
    monkeypatch.setattr(settings, "anymodel_api_key", "test-env-key")
    monkeypatch.setattr(settings, "anymodel_text_model", "env-text-only")
    monkeypatch.setattr(settings, "llm_base_url", "")
    monkeypatch.setattr(settings, "llm_api_key", "")

    resp = await api_client.get("/api/v1/dashboard/summary")
    assert resp.status_code == 200
    status = resp.json()["status"]
    assert status["llm_configured"] is True
    assert status["llm_source"] == "env"
    assert status["llm_model"] == "env-text-only"


async def test_dashboard_does_not_count_text_model_without_key(
    db_session, api_client, monkeypatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "anymodel_api_key", "")
    await ModelConfigService(db_session).create_config(
        name="dashboard-no-key", provider="openai", model="no-key", purpose="text",
    )
    await db_session.commit()

    resp = await api_client.get("/api/v1/dashboard/summary")
    assert resp.status_code == 200
    status = resp.json()["status"]
    assert status["llm_configured"] is False
    assert status["llm_source"] is None
    assert status["llm_model"] is None


async def test_public_settings_shape(api_client) -> None:
    resp = await api_client.get("/api/v1/settings/public")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {
        "environment",
        "auth_required",
        "codex_configured",
        "llm_configured",
        "image_search_configured",
        "image_generation_configured",
        "telegram_bot_configured",
        "publishing_configured",
    }
    # Секретов в ответе нет
    assert "jwt_secret" not in body
    assert "api_key" not in str(body).lower()


async def test_unreadable_db_model_key_does_not_report_configured(
    db_session, api_client, monkeypatch
):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "anymodel_api_key", "")
    config = await ModelConfigService(db_session).create_config(
        name="broken-key", provider="openai", model="test", purpose="text", api_key="test-key",
    )
    config.api_key_ciphertext = "invalid-fernet-value"
    await db_session.commit()
    response = await api_client.get("/api/v1/dashboard/summary")
    assert response.status_code == 200
    assert response.json()["status"]["llm_configured"] is False


async def test_activity_groups_only_months_in_archive(db_session, api_client):
    channel = Channel(telegram_id=1224099327, title="MANU")
    db_session.add(channel)
    await db_session.flush()
    for mid, (date, text) in enumerate(
        [("2026-03-01", "  "), ("2025-12-31", "Текст"), ("2026-03-03", "Пост")], start=1
    ):
        db_session.add(
            ImportedMessage(
                channel_id=channel.id,
                telegram_message_id=mid,
                date=datetime.fromisoformat(date).replace(tzinfo=UTC),
                message_type="message",
                text=text,
            )
        )
    await db_session.commit()
    data = (await api_client.get("/api/v1/dashboard/summary")).json()
    assert data["activity"] == [
        {"month": "2025-12", "total": 1, "with_text": 1},
        {"month": "2026-03", "total": 2, "with_text": 1},
    ]
