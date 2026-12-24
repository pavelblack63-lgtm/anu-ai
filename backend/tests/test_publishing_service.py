"""Тесты Publishing Engine: идемпотентность, сверка, права медиа."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

import app.api.routes.publishing as publishing_routes
from app.adapters.errors import AdapterResponseError, AdapterTimeout
from app.adapters.storage.local import LocalStorageAdapter
from app.adapters.telegram.publisher import PublishResult
from app.api.deps import get_storage_adapter, get_telegram_publisher
from app.core.config import Settings, get_settings
from app.core.security import create_access_token
from app.db.session import get_session_factory
from app.domain.models import AuditLog, Channel, MediaAsset, Post, PublishJob, User
from app.main import app
from app.services.auth import create_owner
from app.services.posts import PostService, PublishBlocked
from app.services.publishing import (
    PUBLISH_STALE_AFTER,
    PublisherNotConfigured,
    PublishFailed,
    PublishingService,
)


class FakePublisher:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.error: Exception | None = None
        self.next_message_id = 777

    async def publish_post(self, *, channel, text, entities, media_paths):
        self.calls.append(
            {
                "channel": channel,
                "text": text,
                "entities": entities,
                "media_paths": list(media_paths),
            }
        )
        if self.error is not None:
            raise self.error
        return PublishResult(message_id=self.next_message_id, raw={"ok": True})

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
def configured_publish_target(monkeypatch):
    # Согласование тестового адресата; без токена и реальной отправки.
    monkeypatch.setattr(get_settings(), "telegram_publish_channel", "@test")


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    return channel


async def _owner(session) -> User:
    owner = await create_owner(session, email="owner@example.com", password="secret123")
    await session.flush()
    return owner


async def _approved_post(
    session,
    channel_id,
    owner,
    *,
    content: str = "Текст публикации",
    media_ids: list[str] | None = None,
    scheduled_at: datetime | None = None,
) -> Post:
    posts = PostService(session)
    post, _ = await posts.create(
        channel_id=channel_id,
        title="Пост",
        content=content,
        media_ids=media_ids,
        scheduled_at=scheduled_at,
    )
    await posts.submit(post.id)
    await posts.approve(post.id, owner)
    return post


def _storage(tmp_path: Path) -> LocalStorageAdapter:
    return LocalStorageAdapter(
        tmp_path / "store",
        max_bytes=1024 * 1024,
        allowed_mime={"image/png", "image/jpeg"},
    )


# =====================================================================
# Основной поток
# =====================================================================


async def test_publish_approved_post(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    publisher = FakePublisher()
    service = PublishingService(db_session, publisher, _storage(tmp_path), "@test")

    job = await service.publish(post.id)

    assert job.status == "published"
    assert job.telegram_message_id == 777
    assert post.status == "PUBLISHED"
    assert len(publisher.calls) == 1
    assert publisher.calls[0]["channel"] == "@test"
    assert publisher.calls[0]["text"] == "Текст публикации"


async def test_publish_is_idempotent(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    publisher = FakePublisher()
    service = PublishingService(db_session, publisher, _storage(tmp_path), "@test")

    first = await service.publish(post.id)
    second = await service.publish(post.id)

    assert first.id == second.id
    assert len(publisher.calls) == 1
    count = len((await db_session.execute(select(PublishJob))).scalars().all())
    assert count == 1


async def test_draft_cannot_publish(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    posts = PostService(db_session)
    post, _ = await posts.create(channel_id=channel.id, title="Т", content="A")
    service = PublishingService(db_session, FakePublisher(), _storage(tmp_path), "@test")
    with pytest.raises(PublishBlocked):
        await service.publish(post.id)


async def test_changed_after_approval_cannot_publish(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    posts = PostService(db_session)
    await posts.update_content(post.id, content="Изменено")
    service = PublishingService(db_session, FakePublisher(), _storage(tmp_path), "@test")
    with pytest.raises(PublishBlocked):
        await service.publish(post.id)


async def test_without_publisher(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    service = PublishingService(db_session, None, _storage(tmp_path), "@test")
    with pytest.raises(PublisherNotConfigured):
        await service.publish(post.id)


# =====================================================================
# Неопределённый результат и сверка
# =====================================================================


async def test_timeout_needs_review_and_blocks_retry(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    publisher = FakePublisher()
    publisher.error = AdapterTimeout("timeout")
    service = PublishingService(db_session, publisher, _storage(tmp_path), "@test")

    job = await service.publish(post.id)
    assert job.status == "needs_review"
    assert post.status == "PUBLISHING"

    # Слепой повтор запрещён
    with pytest.raises(PublishBlocked):
        await service.publish(post.id)
    assert len(publisher.calls) == 1

    # Ручная сверка: подтверждаем публикацию
    resolved = await service.resolve(
        job.id, outcome="published", telegram_message_id=555, note="Проверено вручную"
    )
    assert resolved.status == "published"
    assert resolved.telegram_message_id == 555
    assert post.status == "PUBLISHED"


async def test_definite_failure_allows_retry(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    publisher = FakePublisher()
    publisher.error = AdapterResponseError("HTTP 400")
    service = PublishingService(db_session, publisher, _storage(tmp_path), "@test")

    with pytest.raises(PublishFailed) as exc_info:
        await service.publish(post.id)
    job = exc_info.value.job
    assert job.status == "failed"
    assert post.status == "APPROVED"

    publisher.error = None
    retried = await service.publish(post.id)
    assert retried.id == job.id
    assert retried.status == "published"
    assert retried.attempt == 2
    assert post.status == "PUBLISHED"


async def test_manual_resolve_failed(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    publisher = FakePublisher()
    publisher.error = AdapterTimeout("timeout")
    service = PublishingService(db_session, publisher, _storage(tmp_path), "@test")
    job = await service.publish(post.id)

    resolved = await service.resolve(job.id, outcome="failed", note="Не дошло")
    assert resolved.status == "failed"
    assert post.status == "APPROVED"


async def test_worker_recovers_crashed_sending_and_owner_can_resolve(
    db_session, tmp_path, monkeypatch, api_client
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()
    publisher = FakePublisher()
    publisher.error = asyncio.CancelledError()
    factory = get_session_factory()

    # Отмена после долговечного commit sending моделирует смерть процесса.
    async with factory() as worker:
        with pytest.raises(asyncio.CancelledError):
            await PublishingService(worker, publisher, _storage(tmp_path), "@test").publish(
                post.id
            )
        await worker.rollback()
    job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
    assert job is not None and job.status == "sending"
    await db_session.refresh(post)
    assert post.status == "PUBLISHING"

    recovery = PublishingService(db_session, None, None, None)
    assert await recovery.recover_stale() == []  # ещё свежая попытка
    job.started_at = datetime.now(UTC) - PUBLISH_STALE_AFTER - timedelta(seconds=1)
    await db_session.commit()

    from app.adapters.telegram import http_publisher as http_publisher_module
    from app.workers import tasks as tasks_module

    def unexpected_publisher(*args, **kwargs):
        raise AssertionError("Сверка не должна вызывать Telegram")

    monkeypatch.setattr(http_publisher_module, "HttpTelegramPublisher", unexpected_publisher)
    monkeypatch.setattr(get_settings(), "publishing_enabled", False)
    report = await tasks_module._publish_due_posts()
    assert report["due"] == 0
    assert report["needs_review"] == [{"post_id": str(post.id), "job": "needs_review"}]
    await db_session.refresh(job)
    assert job.status == "needs_review"
    assert job.finished_at is not None and job.error
    assert job.telegram_target == "@test"
    assert await recovery.recover_stale() == []
    audit = await db_session.scalar(
        select(AuditLog).where(AuditLog.action == "publish_recovered_needs_review")
    )
    assert audit is not None and audit.entity_id == str(job.id)

    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    response = await api_client.post(
        f"/api/v1/publishing/jobs/{job.id}/resolve",
        headers=headers,
        json={"outcome": "published", "telegram_message_id": 1212},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "published"
    assert response.json()["telegram_message_id"] == 1212
    await db_session.refresh(post)
    assert post.status == "PUBLISHED"
    assert len(publisher.calls) == 1


async def test_stale_sweep_skips_live_transport_and_keeps_real_result(
    db_session, tmp_path
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()
    factory = get_session_factory()
    entered, release = asyncio.Event(), asyncio.Event()

    class LivePublisher(FakePublisher):
        async def publish_post(self, **kwargs):
            entered.set()
            await release.wait()
            return await super().publish_post(**kwargs)

    publisher = LivePublisher()

    async def send():
        async with factory() as session:
            return await PublishingService(
                session, publisher, _storage(tmp_path), "@test"
            ).publish(post.id)

    task = asyncio.create_task(send())
    try:
        await asyncio.wait_for(entered.wait(), 5)
        future = datetime.now(UTC) + PUBLISH_STALE_AFTER + timedelta(seconds=1)
        async with factory() as session:
            recovery = PublishingService(session, None, None, None)
            assert await asyncio.wait_for(recovery.recover_stale(now=future), 5) == []
            job = await session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
            assert job is not None and job.status == "sending"
    finally:
        release.set()
        result = await asyncio.wait_for(task, 5)
    assert result.status == "published" and result.telegram_message_id == 777
    assert len(publisher.calls) == 1


async def test_resumed_claim_cannot_send_after_recovery_and_retry(
    db_session, tmp_path, monkeypatch
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    factory = get_session_factory()
    entered, release = asyncio.Event(), asyncio.Event()
    first, second = FakePublisher(), FakePublisher()
    original_lock = PostService.get_for_update
    async with factory() as old_session:
        async def pause_before_lock(self, post_id):
            if self.session is old_session:
                entered.set()
                await release.wait()
            return await original_lock(self, post_id)

        monkeypatch.setattr(PostService, "get_for_update", pause_before_lock)
        old_service = PublishingService(old_session, first, _storage(tmp_path), "@test")
        task = asyncio.create_task(old_service.publish(post.id))
        try:
            # claim sending уже коммитнут, но процесс ещё не взял второй lock.
            await asyncio.wait_for(entered.wait(), 5)
            future = datetime.now(UTC) + PUBLISH_STALE_AFTER + timedelta(seconds=1)
            async with factory() as session:
                service = PublishingService(session, second, _storage(tmp_path), "@test")
                jobs = await service.recover_stale(now=future)
                assert len(jobs) == 1
                with pytest.raises(PublishBlocked):
                    await service.publish(post.id)
                await service.resolve(jobs[0].id, outcome="failed", note="Проверено: не дошло")
                retried = await service.publish(post.id)
                assert retried.status == "published" and retried.attempt == 2
        finally:
            release.set()
            with pytest.raises(PublishBlocked, match="больше не активна"):
                await asyncio.wait_for(task, 5)
            await old_session.rollback()

    assert first.calls == []
    assert len(second.calls) == 1


async def test_transport_total_timeout_is_uncertain(db_session, tmp_path, monkeypatch) -> None:
    from app.services import publishing as publishing_service

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    monkeypatch.setattr(publishing_service, "PUBLISH_SEND_TIMEOUT_SECONDS", 0.01)

    class SlowPublisher(FakePublisher):
        async def publish_post(self, **kwargs):
            await asyncio.Event().wait()

    service = PublishingService(db_session, SlowPublisher(), _storage(tmp_path), "@test")
    job = await service.publish(post.id)
    assert job.status == "needs_review"
    assert job.error and "срок отправки" in job.error
    assert post.status == "PUBLISHING"


# =====================================================================
# Медиа и права
# =====================================================================


async def test_media_without_rights_blocks(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    asset = MediaAsset(
        channel_id=channel.id,
        identity=f"test:{uuid.uuid4()}",
        kind="photo",
        source_type="telegram_import",
        status="copied",
        rights_status=None,
    )
    db_session.add(asset)
    await db_session.flush()
    post = await _approved_post(db_session, channel.id, owner, media_ids=[str(asset.id)])
    publisher = FakePublisher()
    service = PublishingService(db_session, publisher, _storage(tmp_path), "@test")

    with pytest.raises(PublishBlocked, match="Медиа"):
        await service.publish(post.id)
    assert publisher.calls == []


async def test_media_with_rights_passed_to_publisher(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    storage = _storage(tmp_path)
    stored = await storage.save_bytes(b"png", filename="a.png", mime_type="image/png")
    asset = MediaAsset(
        channel_id=channel.id,
        identity=f"test:{uuid.uuid4()}",
        kind="photo",
        source_type="generated",
        status="copied",
        rights_status="owned",
        local_path=stored.relative_path,
        sha256=stored.sha256,
    )
    db_session.add(asset)
    await db_session.flush()
    post = await _approved_post(db_session, channel.id, owner, media_ids=[str(asset.id)])
    publisher = FakePublisher()
    service = PublishingService(db_session, publisher, storage, "@test")

    job = await service.publish(post.id)
    assert job.status == "published"
    assert len(publisher.calls[0]["media_paths"]) == 1
    assert publisher.calls[0]["media_paths"][0].is_file()


# =====================================================================
# API
# =====================================================================


def _owner_token(user: User) -> str:
    settings = get_settings()
    token, _ = create_access_token(
        user.id, secret=settings.jwt_secret, algorithm=settings.jwt_algorithm
    )
    return token


@pytest.fixture
def publisher_override(monkeypatch, tmp_path):
    publisher = FakePublisher()
    storage = _storage(tmp_path)
    real = get_settings()
    forced = Settings(
        environment="test",
        database_url=real.database_url,
        jwt_secret=real.jwt_secret,
        telegram_publish_token="token",
        telegram_publish_channel="@test",
    )
    monkeypatch.setattr(publishing_routes, "get_settings", lambda: forced, raising=False)
    from app.services import app_settings as app_settings_service

    monkeypatch.setattr(app_settings_service, "get_settings", lambda: forced)
    app.dependency_overrides[get_telegram_publisher] = lambda: publisher
    app.dependency_overrides[get_storage_adapter] = lambda: storage
    yield publisher
    app.dependency_overrides.pop(get_telegram_publisher, None)
    app.dependency_overrides.pop(get_storage_adapter, None)


async def test_api_publish_and_jobs(db_session, api_client, publisher_override) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    assert resp.status_code == 200, resp.text
    job = resp.json()
    assert job["status"] == "published"
    assert job["telegram_message_id"] == 777

    resp = await api_client.get("/api/v1/publishing/jobs", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()) == 1

    # Повтор — та же задача
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["id"] == job["id"]
    assert len(publisher_override.calls) == 1

    audit = await db_session.scalar(select(AuditLog).where(AuditLog.action == "publish_published"))
    assert audit is not None
    assert audit.entity_id == str(post.id)


async def test_api_publish_failure_writes_audit(db_session, api_client, publisher_override) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    publisher_override.error = AdapterResponseError("HTTP 400: Bad Request")
    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    assert resp.status_code == 502, resp.text

    audit = await db_session.scalar(select(AuditLog).where(AuditLog.action == "publish_failed"))
    assert audit is not None
    assert audit.entity_id == str(post.id)
    assert "job_id" in (audit.detail or {})

    job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
    assert job is not None
    assert job.status == "failed"
    assert job.finished_at is not None


async def test_api_publish_requires_owner(db_session, api_client, publisher_override) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}")
    assert resp.status_code == 401


async def test_api_publish_without_token_returns_503(db_session, api_client) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    assert resp.status_code == 503


async def test_api_status(db_session, api_client, publisher_override) -> None:
    owner = await _owner(db_session)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}

    resp = await api_client.get("/api/v1/publishing/status", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["configured"] is True
