"""Два канала в одной базе. История сохраняется, показатели относятся только к MANU."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.config import get_settings
from app.domain.models import (
    AudienceSegment,
    BrandVoiceProfile,
    Channel,
    ContentIdea,
    ImportBatch,
    ImportedMessage,
    MediaAsset,
    MessageTheme,
    Post,
    PublishJob,
    Rubric,
)


@pytest.mark.parametrize(
    ("configured", "stored"),
    [(1224099327, -1001224099327), (-1001224099327, 1224099327)],
)
async def test_primary_channel_formats(db_session, api_client, monkeypatch, configured, stored):
    monkeypatch.setattr(get_settings(), "telegram_channel_id", configured)
    channel = Channel(telegram_id=stored, title="MANU")
    db_session.add(channel)
    await db_session.commit()
    assert (await api_client.get("/api/v1/channels/primary")).json()["id"] == str(channel.id)
    exact = Channel(telegram_id=configured, title="MANU")
    db_session.add(exact)
    await db_session.commit()
    assert (await api_client.get("/api/v1/channels/primary")).json()["id"] == str(exact.id)


async def test_channel_history_does_not_change_metrics(db_session, api_client):
    now = datetime.now(UTC)
    other = Channel(telegram_id=-1001271965874, title="Работа", created_at=now - timedelta(days=2))
    db_session.add(other)
    await db_session.flush()
    post = Post(channel_id=other.id, title="Архив", status="PUBLISHED")
    old_message = ImportedMessage(
        channel_id=other.id, telegram_message_id=1, date=now, message_type="service", text="Тест"
    )
    rubric = Rubric(name="Тест", slug="test")
    segment = AudienceSegment(code="TEST", name="Тест")
    db_session.add_all([post, old_message, rubric, segment])
    await db_session.flush()
    db_session.add_all(
        [
            MessageTheme(
                channel_id=other.id,
                imported_message_id=old_message.id,
                rubric_id=rubric.id,
                segment_id=segment.id,
                source_ref="test",
            ),
            BrandVoiceProfile(channel_id=other.id, overall_character="Тест", is_active=True),
            ContentIdea(channel_id=other.id, title="Тест", description="Тест", status="proposed"),
            MediaAsset(
                channel_id=other.id,
                identity="old",
                kind="photo",
                source_type="telegram_import",
                local_path="old.jpg",
                status="copied",
                is_active=True,
                rights_status="clear",
            ),
            ImportBatch(
                channel_id=other.id,
                status="failed",
                source_path="other",
                source_sha256="b" * 64,
                source_size_bytes=100,
                total_messages=2,
                created_at=now,
            ),
        ]
    )
    for status in ("published", "needs_review", "failed"):
        db_session.add(
            PublishJob(
                post_id=post.id,
                channel_id=other.id,
                status=status,
                finished_at=now,
                content_hash=uuid4().hex,
                idempotency_key=str(uuid4()),
            )
        )
    await db_session.commit()

    # Пока есть только «Работа», сводка не должна показывать её даже временно.
    assert (await api_client.get("/api/v1/channels/primary")).json() is None
    empty = (await api_client.get("/api/v1/dashboard/summary")).json()
    assert empty["channel"] is None and empty["messages"]["total"] == 0
    assert empty["import_stats"]["batches"] == 0
    assert empty["media"]["total"] == 0
    assert empty["activity"] == []
    assert (await api_client.get("/api/v1/analytics/overview")).json()["posts"]["total"] == 0

    main = Channel(telegram_id=-1001224099327, title="MANU", username="manustylist")
    db_session.add(main)
    await db_session.flush()
    db_session.add_all(
        [
            ImportedMessage(
                channel_id=main.id,
                telegram_message_id=1,
                date=now,
                message_type="message",
                text="",
            ),
            ImportBatch(
                channel_id=main.id,
                status="completed",
                source_path="main",
                source_sha256="a" * 64,
                source_size_bytes=50,
                total_messages=1,
                created_at=now - timedelta(days=1),
            ),
            MediaAsset(
                channel_id=main.id,
                identity="inactive",
                kind="photo",
                source_type="telegram_import",
                local_path="inactive.jpg",
                status="copied",
                is_active=False,
                rights_status="owned",
            ),
            Post(channel_id=main.id, title="MANU", status="DRAFT"),
        ]
    )
    await db_session.commit()

    dash = (await api_client.get("/api/v1/dashboard/summary")).json()
    assert dash["channel"]["id"] == str(main.id)
    assert dash["activity"] == [{"month": now.strftime("%Y-%m"), "total": 1, "with_text": 0}]
    assert dash["messages"] == {"total": 1, "with_text": 0, "by_type": {"message": 1}}
    assert dash["analysis"] == {"classified": 0, "rubrics": 0, "segments": 0, "brand_voice": False}
    assert dash["ideas"] == {"total": 0, "by_status": {}}
    assert dash["media"] == {"total": 0, "copied": 0, "by_rights": {}}
    assert dash["import_stats"]["batches"] == 1
    assert dash["import_stats"]["last_total"] == 1
    assert dash["import_stats"]["last_status"] == "completed"

    stats = (await api_client.get("/api/v1/analytics/overview")).json()
    assert stats["channel_title"] == "MANU"
    assert stats["channel"] == {"messages": 1, "with_text": 0, "classified": 0}
    assert stats["posts"] == {"total": 1, "by_status": {"DRAFT": 1}}
    assert stats["ideas"] == dash["ideas"]
    assert stats["media"] == dash["media"]
    jobs = stats["publishing"]
    assert jobs["jobs"] == 0 and jobs["by_status"] == {}
    assert jobs["needs_review_jobs"] == [] and jobs["last_published_at"] is None
    assert all(not (d["published"] or d["failed"] or d["needs_review"]) for d in jobs["daily"])

    # API истории и список каналов остаются доступными.
    channels = (await api_client.get("/api/v1/channels")).json()
    assert [c["title"] for c in channels] == ["Работа", "MANU"]
    history = await api_client.get("/api/v1/posts", params={"channel_id": str(other.id)})
    assert [p["id"] for p in history.json()] == [str(post.id)]
