"""Единый источник настроек Telegram-публикации (БД → .env).

Ручная публикация (`/api/v1/publishing/...`) и Celery-задача
`publish_due_posts` читают токен и канал через `AppSettingsService`,
поэтому канал из UI (БД) имеет приоритет над `.env`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

import app.api.routes.publishing as publishing_routes
from app.adapters.storage.local import LocalStorageAdapter
from app.adapters.telegram.publisher import PublishResult
from app.api.deps import get_storage_adapter, get_telegram_publisher
from app.core.config import Settings, get_settings
from app.core.security import create_access_token
from app.domain.models import Channel, Post, PublishJob, User
from app.main import app
from app.services.app_settings import AppSettingsService
from app.services.auth import create_owner
from app.services.posts import PostService

DB_TOKEN = "111111111:AAHdb_publish_token_000000000"
ENV_TOKEN = "222222222:AAHenv_publish_token_00000000"
DB_CHANNEL = "@db_channel"
DB_CHANNEL_2 = "@db_channel_two"
ENV_CHANNEL = "@env_channel"


class FakePublisher:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.next_message_id = 4242

    async def publish_post(self, *, channel, text, entities, media_paths):
        self.calls.append(
            {
                "channel": channel,
                "text": text,
                "entities": entities,
                "media_paths": list(media_paths),
            }
        )
        return PublishResult(message_id=self.next_message_id, raw={"ok": True})

    async def aclose(self) -> None:
        return None


def _forced_settings(**overrides) -> Settings:
    real = get_settings()
    base = {
        "environment": "test",
        "database_url": real.database_url,
        "jwt_secret": real.jwt_secret,
        "telegram_publish_token": ENV_TOKEN,
        "telegram_publish_channel": ENV_CHANNEL,
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
def forced_env(monkeypatch):
    """`.env`-настройки: другой канал и токен, чем в БД."""
    forced = _forced_settings()
    from app.services import app_settings as app_settings_service

    monkeypatch.setattr(publishing_routes, "get_settings", lambda: forced, raising=False)
    monkeypatch.setattr(app_settings_service, "get_settings", lambda: forced)
    monkeypatch.setattr("app.core.config.get_settings", lambda: forced)
    return forced


def _storage(tmp_path: Path) -> LocalStorageAdapter:
    return LocalStorageAdapter(
        tmp_path / "store",
        max_bytes=1024 * 1024,
        allowed_mime={"image/png", "image/jpeg"},
    )


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=1244099327, title="MANU", channel_type="public_channel")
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


@pytest.fixture
def publisher_override(tmp_path):
    publisher = FakePublisher()
    storage = _storage(tmp_path)
    app.dependency_overrides[get_telegram_publisher] = lambda: publisher
    app.dependency_overrides[get_storage_adapter] = lambda: storage
    yield publisher
    app.dependency_overrides.pop(get_telegram_publisher, None)
    app.dependency_overrides.pop(get_storage_adapter, None)


# =====================================================================
# Ручная публикация
# =====================================================================


async def test_manual_publish_uses_database_channel(
    db_session, api_client, forced_env, publisher_override
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "published"
    assert len(publisher_override.calls) == 1
    # Канал взят из БД, а не из .env (@env_channel)
    assert publisher_override.calls[0]["channel"] == DB_CHANNEL


async def test_channel_change_reflected_in_next_publication(
    db_session, api_client, forced_env, publisher_override
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    settings_service = AppSettingsService(db_session)
    await settings_service.save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    post_1 = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    resp = await api_client.post(f"/api/v1/publishing/posts/{post_1.id}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert publisher_override.calls[0]["channel"] == DB_CHANNEL

    # Меняем канал в UI (БД) — следующие публикации идут в новый канал
    await settings_service.save_publishing(channel=DB_CHANNEL_2)
    await db_session.commit()
    post_2 = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    resp = await api_client.post(f"/api/v1/publishing/posts/{post_2.id}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert publisher_override.calls[1]["channel"] == DB_CHANNEL_2


async def test_change_target_after_approval_blocks_send_until_reapproved(
    db_session, api_client, forced_env, publisher_override
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    settings_service = AppSettingsService(db_session)
    await settings_service.save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    post = await _approved_post(db_session, channel.id, owner)
    posts = PostService(db_session)
    approval = await posts.active_approval(post.id)
    assert approval is not None and approval.telegram_target == DB_CHANNEL
    await db_session.commit()

    await settings_service.save_publishing(channel=DB_CHANNEL_2)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    check = await api_client.get(f"/api/v1/posts/{post.id}/publish-check", headers=headers)
    assert check.status_code == 200 and check.json()["allowed"] is False
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    assert resp.status_code == 409, resp.text
    assert publisher_override.calls == []
    job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
    assert job is None

    # Повторное согласование новой версии уже фиксирует новый адресат.
    await posts.update_content(post.id, content="Повторно согласованный текст")
    await posts.submit(post.id)
    await posts.approve(post.id, owner)
    await db_session.commit()
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["telegram_target"] == DB_CHANNEL_2
    assert publisher_override.calls[0]["channel"] == DB_CHANNEL_2


async def test_legacy_approval_without_target_cannot_send(
    db_session, api_client, forced_env, publisher_override
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    post = await _approved_post(db_session, channel.id, owner)
    approval = await PostService(db_session).active_approval(post.id)
    assert approval is not None
    approval.telegram_target = None
    await db_session.commit()

    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    assert resp.status_code == 409, resp.text
    assert publisher_override.calls == []


async def test_same_target_different_spelling_can_send(
    db_session, api_client, forced_env, publisher_override
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    settings_service = AppSettingsService(db_session)
    await settings_service.save_publishing(token=DB_TOKEN, channel="https://t.me/DB_CHANNEL")
    post = await _approved_post(db_session, channel.id, owner)
    await settings_service.save_publishing(channel=DB_CHANNEL)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["telegram_target"] == DB_CHANNEL
    assert publisher_override.calls[0]["channel"] == DB_CHANNEL


async def test_missing_channel_blocks_sending(
    db_session, api_client, monkeypatch, tmp_path
) -> None:
    forced = _forced_settings(telegram_publish_channel="")
    from app.services import app_settings as app_settings_service

    monkeypatch.setattr(publishing_routes, "get_settings", lambda: forced, raising=False)
    monkeypatch.setattr(app_settings_service, "get_settings", lambda: forced)
    app.dependency_overrides[get_storage_adapter] = lambda: _storage(tmp_path)
    try:
        channel = await _channel(db_session)
        owner = await _owner(db_session)
        # Токен есть (БД), канала нет ни в БД, ни в .env
        await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel="")
        post = await _approved_post(db_session, channel.id, owner)
        await db_session.commit()

        headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
        resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)

        assert resp.status_code == 503
        job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
        assert job is None
    finally:
        app.dependency_overrides.pop(get_storage_adapter, None)


async def test_missing_token_blocks_sending(db_session, api_client, monkeypatch, tmp_path) -> None:
    forced = _forced_settings(telegram_publish_token="")
    from app.services import app_settings as app_settings_service

    monkeypatch.setattr(publishing_routes, "get_settings", lambda: forced, raising=False)
    monkeypatch.setattr(app_settings_service, "get_settings", lambda: forced)
    app.dependency_overrides[get_storage_adapter] = lambda: _storage(tmp_path)
    try:
        channel = await _channel(db_session)
        owner = await _owner(db_session)
        await AppSettingsService(db_session).save_publishing(token="", channel=DB_CHANNEL)
        post = await _approved_post(db_session, channel.id, owner)
        await db_session.commit()

        headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
        resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)

        assert resp.status_code == 503
        job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
        assert job is None
    finally:
        app.dependency_overrides.pop(get_storage_adapter, None)


async def test_secret_not_leaked_in_api_responses(
    db_session, api_client, forced_env, publisher_override
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    post = await _approved_post(db_session, channel.id, owner)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    publish_resp = await api_client.post(f"/api/v1/publishing/posts/{post.id}", headers=headers)
    status_resp = await api_client.get("/api/v1/publishing/status", headers=headers)
    public_resp = await api_client.get("/api/v1/settings/public")

    for resp in (publish_resp, status_resp, public_resp):
        assert DB_TOKEN not in resp.text
        assert ENV_TOKEN not in resp.text

    status_body = status_resp.json()
    assert status_body["token_configured"] is True
    assert status_body["token_hint"] == "…0000"
    assert status_body["channel"] == DB_CHANNEL
    assert status_body["configured"] is True


# =====================================================================
# Celery worker: publish_due_posts
# =====================================================================


async def test_worker_publish_due_uses_database_channel(
    db_session, forced_env, monkeypatch
) -> None:
    from app.adapters.telegram import http_publisher as http_publisher_module
    from app.workers import tasks as tasks_module

    publisher = FakePublisher()
    monkeypatch.setattr(http_publisher_module, "HttpTelegramPublisher", lambda token: publisher)

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await AppSettingsService(db_session).save_publishing(token=DB_TOKEN, channel=DB_CHANNEL)
    due = datetime.now(UTC) - timedelta(minutes=5)
    post = await _approved_post(db_session, channel.id, owner, scheduled_at=due)
    await db_session.commit()

    report = await tasks_module._publish_due_posts()

    assert report["due"] == 1, report
    assert report["published"] == [{"post_id": str(post.id), "job": "published"}]
    assert len(publisher.calls) == 1
    assert publisher.calls[0]["channel"] == DB_CHANNEL

    job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
    assert job is not None and job.status == "published"
    assert job.telegram_message_id == 4242


async def test_worker_publish_due_without_token_or_channel_does_not_send(
    db_session, monkeypatch
) -> None:
    from app.adapters.telegram import http_publisher as http_publisher_module
    from app.services import app_settings as app_settings_service
    from app.workers import tasks as tasks_module

    # Ни БД, ни .env не задают токен/канал
    forced = _forced_settings(telegram_publish_token="", telegram_publish_channel="")
    monkeypatch.setattr(app_settings_service, "get_settings", lambda: forced)
    monkeypatch.setattr("app.core.config.get_settings", lambda: forced)

    publisher = FakePublisher()
    monkeypatch.setattr(http_publisher_module, "HttpTelegramPublisher", lambda token: publisher)

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    due = datetime.now(UTC) - timedelta(minutes=5)
    post = await _approved_post(db_session, channel.id, owner, scheduled_at=due)
    await db_session.commit()

    # Ни БД, ни .env не задают канал → publisher не создаётся
    report = await tasks_module._publish_due_posts()

    assert report["due"] == 1
    assert report["published"] == []
    assert report["skipped"] == [str(post.id)]
    assert publisher.calls == []
    # Задача публикации не создавалась — отправки не было
    job = await db_session.scalar(select(PublishJob).where(PublishJob.post_id == post.id))
    assert job is None
