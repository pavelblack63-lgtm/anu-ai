"""Этап 3: `publishing_enabled` — единый guard в момент выполнения.

Флаг читается непосредственно перед отправкой (в PublishingService.publish
и в воркере), поэтому пост, поставленный в очередь при включённом флаге,
не публикуется после его выключения.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

import app.api.routes.publishing as publishing_routes
from app.adapters.errors import AdapterResponseError, AdapterTimeout
from app.adapters.storage.local import LocalStorageAdapter
from app.adapters.telegram.publisher import PublishResult
from app.api.deps import get_storage_adapter
from app.core.config import Settings, get_settings
from app.core.security import create_access_token
from app.domain.models import Channel, Post, PublishJob, User
from app.main import app
from app.services.app_settings import AppSettingsService
from app.services.auth import create_owner
from app.services.posts import PostService, PublishBlocked
from app.services.publishing import PublisherNotConfigured, PublishFailed, PublishingService

DB_TOKEN = "111111111:AAHdb_publish_token_000000000"
DB_CHANNEL = "@db_channel"


class FakePublisher:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.error: Exception | None = None

    async def publish_post(self, *, channel, text, entities, media_paths):
        self.calls.append({"channel": channel, "text": text})
        if self.error is not None:
            raise self.error
        return PublishResult(message_id=909, raw={"ok": True})

    async def aclose(self) -> None:
        return None


def _forced_settings(**overrides) -> Settings:
    real = get_settings()
    base = {
        "environment": "test",
        "database_url": real.database_url,
        "jwt_secret": real.jwt_secret,
        "telegram_publish_token": DB_TOKEN,
        "telegram_publish_channel": DB_CHANNEL,
        "publishing_enabled": True,
    }
    base.update(overrides)
    return Settings(**base)


def _storage(tmp_path: Path) -> LocalStorageAdapter:
    return LocalStorageAdapter(
        tmp_path / "store",
        max_bytes=1024 * 1024,
        allowed_mime={"image/png", "image/jpeg"},
    )


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=1254099327, title="MANU", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    return channel


async def _owner(session) -> User:
    owner = await create_owner(session, email="owner@example.com", password="secret123")
    await session.flush()
    return owner


async def _approved_post(session, channel_id, owner, *, scheduled_at=None) -> Post:
    posts = PostService(session)
    post, _ = await posts.create(
        channel_id=channel_id,
        title="Пост",
        content="Текст публикации",
        media_ids=None,
        scheduled_at=scheduled_at,
    )
    await posts.submit(post.id)
    await posts.approve(post.id, owner)
    if scheduled_at is not None:
        await posts.mark_scheduled(post.id)
    return post


def _owner_token(owner: User) -> str:
    settings = get_settings()
    token, _ = create_access_token(
        owner.id, secret=settings.jwt_secret, algorithm=settings.jwt_algorithm
    )
    return token


def _patch_all_settings(monkeypatch, forced: Settings) -> None:
    from app.services import app_settings as app_settings_service
    from app.services import publishing as publishing_service

    monkeypatch.setattr(publishing_routes, "get_settings", lambda: forced, raising=False)
    monkeypatch.setattr(app_settings_service, "get_settings", lambda: forced)
    monkeypatch.setattr(publishing_service, "get_settings", lambda: forced)
    monkeypatch.setattr("app.core.config.get_settings", lambda: forced)


# =====================================================================
# Сервис: guard перед отправкой
# =====================================================================


async def test_service_guard_blocks_publish_when_flag_off(
    db_session, tmp_path, monkeypatch
) -> None:
    _patch_all_settings(monkeypatch, _forced_settings(publishing_enabled=False))
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    publisher = FakePublisher()

    service = PublishingService(db_session, publisher, _storage(tmp_path), DB_CHANNEL)
    with pytest.raises(PublisherNotConfigured):
        await service.publish(post.id)

    assert publisher.calls == []
    assert post.status == "APPROVED"
    job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
    assert job is None


async def test_service_publishes_when_flag_on(db_session, tmp_path, monkeypatch) -> None:
    _patch_all_settings(monkeypatch, _forced_settings(publishing_enabled=True))
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    publisher = FakePublisher()

    service = PublishingService(db_session, publisher, _storage(tmp_path), DB_CHANNEL)
    job = await service.publish(post.id)

    assert job.status == "published"
    assert len(publisher.calls) == 1 and publisher.calls[0]["channel"] == DB_CHANNEL
    assert post.status == "PUBLISHED"


async def test_unapproved_post_is_not_published(db_session, tmp_path, monkeypatch) -> None:
    _patch_all_settings(monkeypatch, _forced_settings(publishing_enabled=True))
    channel = await _channel(db_session)
    posts = PostService(db_session)
    draft, _ = await posts.create(
        channel_id=channel.id, title="Черновик", content="Текст", media_ids=None
    )
    publisher = FakePublisher()

    service = PublishingService(db_session, publisher, _storage(tmp_path), DB_CHANNEL)
    with pytest.raises(PublishBlocked):
        await service.publish(draft.id)

    assert publisher.calls == []
    assert draft.status == "DRAFT"


async def test_telegram_error_never_marks_published(db_session, tmp_path, monkeypatch) -> None:
    _patch_all_settings(monkeypatch, _forced_settings(publishing_enabled=True))
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    publisher = FakePublisher()
    publisher.error = AdapterResponseError("HTTP 400: Bad Request")

    service = PublishingService(db_session, publisher, _storage(tmp_path), DB_CHANNEL)
    with pytest.raises(PublishFailed) as exc_info:
        await service.publish(post.id)

    assert exc_info.value.job.status == "failed"
    assert post.status == "APPROVED"
    job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
    assert job is not None and job.status == "failed"


# =====================================================================
# API: ручная публикация при выключенном флаге
# =====================================================================


async def test_api_publish_blocked_when_flag_off(
    db_session, api_client, tmp_path, monkeypatch
) -> None:
    _patch_all_settings(monkeypatch, _forced_settings(publishing_enabled=False))
    app.dependency_overrides[get_storage_adapter] = lambda: _storage(tmp_path)
    try:
        channel = await _channel(db_session)
        owner = await _owner(db_session)
        await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
        post = await _approved_post(db_session, channel.id, owner)
        await db_session.commit()

        headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
        resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)

        assert resp.status_code == 503
        assert "отключена" in resp.text or "не настроена" in resp.text
        job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
        assert job is None
    finally:
        app.dependency_overrides.pop(get_storage_adapter, None)


# =====================================================================
# Worker: флаг выключен после постановки в очередь
# =====================================================================


async def test_worker_skips_due_posts_when_flag_off(db_session, monkeypatch) -> None:
    from app.adapters.telegram import http_publisher as http_publisher_module
    from app.workers import tasks as tasks_module

    forced = _forced_settings(publishing_enabled=False)
    _patch_all_settings(monkeypatch, forced)
    publisher = FakePublisher()
    monkeypatch.setattr(http_publisher_module, "HttpTelegramPublisher", lambda token: publisher)

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    due = datetime.now(UTC) - timedelta(minutes=5)
    post = await _approved_post(db_session, channel.id, owner, scheduled_at=due)
    await db_session.commit()

    report = await tasks_module._publish_due_posts()

    assert report["due"] == 1
    assert report["skipped"] == [str(post.id)]
    assert report["published"] == []
    assert publisher.calls == []
    await db_session.refresh(post)
    assert post.status == "SCHEDULED"
    job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
    assert job is None


async def test_worker_publishes_due_post_when_flag_on(db_session, monkeypatch) -> None:
    from app.adapters.telegram import http_publisher as http_publisher_module
    from app.workers import tasks as tasks_module

    _patch_all_settings(monkeypatch, _forced_settings(publishing_enabled=True))
    publisher = FakePublisher()
    monkeypatch.setattr(http_publisher_module, "HttpTelegramPublisher", lambda token: publisher)

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    due = datetime.now(UTC) - timedelta(minutes=5)
    post = await _approved_post(db_session, channel.id, owner, scheduled_at=due)
    await db_session.commit()

    report = await tasks_module._publish_due_posts()

    assert report["published"] == [{"post_id": str(post.id), "job": "published"}]
    assert len(publisher.calls) == 1
    assert publisher.calls[0]["channel"] == DB_CHANNEL


async def test_worker_reports_uncertain_and_continues(db_session, monkeypatch) -> None:
    from app.adapters.telegram import http_publisher as http_publisher_module
    from app.workers import tasks as tasks_module

    _patch_all_settings(monkeypatch, _forced_settings(publishing_enabled=True))
    publisher = FakePublisher()
    monkeypatch.setattr(http_publisher_module, "HttpTelegramPublisher", lambda token: publisher)
    original = publisher.publish_post

    async def publish_post(**kwargs):
        if not publisher.calls:
            publisher.error = AdapterTimeout("uncertain")
        else:
            publisher.error = None
        return await original(**kwargs)

    monkeypatch.setattr(publisher, "publish_post", publish_post)
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    due = datetime.now(UTC) - timedelta(minutes=10)
    first = await _approved_post(db_session, channel.id, owner, scheduled_at=due)
    second = await _approved_post(
        db_session, channel.id, owner, scheduled_at=due + timedelta(minutes=1)
    )
    await db_session.commit()
    report = await tasks_module._publish_due_posts()
    assert report["needs_review"] == [{"post_id": str(first.id), "job": "needs_review"}]
    assert report["published"] == [{"post_id": str(second.id), "job": "published"}]
    assert report["failed"] == {}
    assert len(publisher.calls) == 2
