"""Тесты аналитики и расширенного мониторинга (Этап 10)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.domain.models import (
    Approval,
    Channel,
    ContentIdea,
    ImportedMessage,
    KnowledgeChunk,
    KnowledgeDocument,
    MediaAsset,
    MessageTheme,
    Post,
    PostVersion,
    PublishJob,
)
from app.services.auth import create_owner


async def test_analytics_overview_empty(api_client) -> None:
    resp = await api_client.get("/api/v1/analytics/overview")
    assert resp.status_code == 200
    body = resp.json()

    assert body["posts"]["total"] == 0
    assert body["publishing"]["jobs"] == 0
    assert body["publishing"]["success_rate_percent"] is None
    assert body["publishing"]["needs_review"] == 0
    assert body["approvals"] == {"active": 0, "invalidated": 0}
    assert body["media"]["total"] == 0
    assert len(body["publishing"]["daily"]) == 7
    assert body["limitations"]
    assert "Просмотры" in body["limitations"][0]


async def test_analytics_overview_real_data(db_session, api_client) -> None:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    db_session.add(channel)
    await db_session.flush()
    owner = await create_owner(db_session, email="owner@example.com", password="secret123")
    await db_session.flush()

    now = datetime.now(UTC)
    post_published = Post(channel_id=channel.id, title="P1", status="PUBLISHED")
    post_draft = Post(channel_id=channel.id, title="P2", status="DRAFT")
    post_failed = Post(channel_id=channel.id, title="P3", status="APPROVED")
    post_review = Post(channel_id=channel.id, title="P4", status="PUBLISHING")
    db_session.add_all([post_published, post_draft, post_failed, post_review])
    await db_session.flush()

    version = PostVersion(
        post_id=post_published.id,
        version_number=1,
        title="P1",
        content="Текст",
        content_hash="a" * 64,
    )
    db_session.add(version)
    await db_session.flush()

    approval_active = Approval(
        post_id=post_published.id,
        post_version_id=version.id,
        approved_by_id=owner.id,
        approved_at=now - timedelta(seconds=60),
        content_hash="a" * 64,
        channel_id=channel.id,
        status="active",
    )
    approval_invalid = Approval(
        post_id=post_draft.id,
        post_version_id=version.id,
        approved_by_id=owner.id,
        approved_at=now - timedelta(hours=2),
        content_hash="b" * 64,
        channel_id=channel.id,
        status="invalidated",
        invalidated_reason="Изменён контент",
        invalidated_at=now - timedelta(hours=1),
    )
    db_session.add_all([approval_active, approval_invalid])
    await db_session.flush()

    db_session.add_all(
        [
            PublishJob(
                post_id=post_published.id,
                approval_id=approval_active.id,
                channel_id=channel.id,
                content_hash="a" * 64,
                idempotency_key=str(uuid.uuid4()),
                status="published",
                telegram_message_id=10,
                finished_at=now,
            ),
            PublishJob(
                post_id=post_failed.id,
                channel_id=channel.id,
                content_hash="c" * 64,
                idempotency_key=str(uuid.uuid4()),
                status="failed",
                error="HTTP 400",
                finished_at=now,
            ),
            PublishJob(
                post_id=post_review.id,
                channel_id=channel.id,
                content_hash="d" * 64,
                idempotency_key=str(uuid.uuid4()),
                status="needs_review",
                error="timeout",
                telegram_target="@approved_test",
                started_at=now - timedelta(seconds=31),
                finished_at=now,
            ),
        ]
    )
    db_session.add(
        MediaAsset(
            channel_id=channel.id,
            identity="m1",
            kind="photo",
            source_type="generated",
            status="copied",
            local_path="aa/a.png",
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
    document = KnowledgeDocument(title="D", source_type="manual", content="x")
    db_session.add(document)
    await db_session.flush()
    db_session.add(KnowledgeChunk(document_id=document.id, chunk_index=0, content="x"))

    message = ImportedMessage(
        channel_id=channel.id,
        telegram_message_id=1,
        date=now,
        message_type="message",
        text="Гардероб",
    )
    empty = ImportedMessage(
        channel_id=channel.id,
        telegram_message_id=2,
        date=now,
        message_type="message",
        text="",
    )
    db_session.add_all([message, empty])
    await db_session.flush()
    db_session.add(
        MessageTheme(
            channel_id=channel.id,
            imported_message_id=message.id,
            confidence=0.8,
            source_ref="telegram_message_id=1",
        )
    )
    await db_session.commit()

    resp = await api_client.get("/api/v1/analytics/overview")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["posts"]["total"] == 4
    assert body["posts"]["by_status"] == {
        "PUBLISHED": 1,
        "DRAFT": 1,
        "APPROVED": 1,
        "PUBLISHING": 1,
    }
    assert body["publishing"]["jobs"] == 3
    assert body["publishing"]["success_rate_percent"] == 50.0
    assert body["publishing"]["needs_review"] == 1
    assert len(body["publishing"]["needs_review_jobs"]) == 1
    review_job = body["publishing"]["needs_review_jobs"][0]
    assert review_job["post_title"] == "P4"
    assert review_job["telegram_target"] == "@approved_test"
    assert review_job["started_at"] is not None
    assert body["publishing"]["avg_approval_to_publish_seconds"] == 60.0
    assert body["publishing"]["last_published_at"] is not None

    today = body["publishing"]["daily"][-1]
    assert today["published"] == 1
    assert today["failed"] == 1
    assert today["needs_review"] == 1

    assert body["approvals"] == {"active": 1, "invalidated": 1}
    assert body["media"]["total"] == 1
    assert body["media"]["by_rights"] == {"clear": 1}
    assert body["ideas"]["total"] == 1
    assert body["knowledge"]["documents"] == 1
    assert body["knowledge"]["chunks"] == 1
    assert body["channel"] == {"messages": 2, "with_text": 1, "classified": 1}


async def test_health_detailed_empty(api_client) -> None:
    resp = await api_client.get("/api/v1/health/detailed")
    assert resp.status_code == 200
    body = resp.json()

    assert body["status"] == "ok"
    components = body["components"]
    assert set(components) == {
        "database",
        "hermes",
        "telegram_bot",
        "publisher",
        "llm",
        "media",
    }
    assert components["database"]["status"] == "ok"
    assert components["database"]["latency_ms"] >= 0
    assert components["hermes"]["status"] in {"configured", "disabled"}
    assert body["jobs"] == {
        "needs_review": 0, "sending": 0, "outbox_needs_review": 0, "outbox_failed": 0,
    }
    assert body["attention"] is False
    assert "jwt_secret" not in str(body).lower()
