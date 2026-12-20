"""Сквозной сценарий (§17): черновик → модерация → outbox → approval → публикация."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest
from sqlalchemy import select

from app.adapters.storage.local import LocalStorageAdapter
from app.adapters.telegram.publisher import PublishResult
from app.api.deps import get_storage_adapter, get_telegram_publisher
from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import (
    AuditLog,
    Channel,
    NotificationOutbox,
    Post,
    PublishJob,
    TelegramApprovalMessage,
    User,
)
from app.main import app
from app.services.app_settings import AppSettingsService
from app.services.auth import create_owner
from app.workers.tasks import _deliver_notification_outbox

BOT_TOKEN = "123456789:AAHfake_bot_token_for_e2e_0000"
PUB_TOKEN = "987654321:AAHfake_pub_token_for_e2e_00000"
OWNER_TG = 777
TARGET = "@e2e_channel"


class FakeBot:
    sent: ClassVar[list[dict]] = []

    def __init__(self, token: str, **kwargs) -> None:
        self.token = token

    async def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None) -> dict:
        message_id = 9000 + len(FakeBot.sent)
        FakeBot.sent.append({"chat_id": chat_id, "text": text, "message_id": message_id})
        return {"message_id": message_id}

    async def aclose(self) -> None:
        return None


class FakePublisher:
    calls: ClassVar[list[dict]] = []

    async def publish_post(self, *, channel, text, entities, media_paths):
        FakePublisher.calls.append({"channel": channel, "text": text})
        return PublishResult(message_id=4321, raw={"ok": True})

    async def aclose(self) -> None:
        return None


def _storage(tmp_path: Path) -> LocalStorageAdapter:
    return LocalStorageAdapter(
        tmp_path / "store", max_bytes=1024 * 1024, allowed_mime={"image/png", "image/jpeg"}
    )


def _auth(user: User) -> dict[str, str]:
    settings = get_settings()
    token, _ = create_access_token(
        user.id, secret=settings.jwt_secret, algorithm=settings.jwt_algorithm
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _clean_fakes():
    FakeBot.sent = []
    FakePublisher.calls = []
    yield
    app.dependency_overrides.pop(get_telegram_publisher, None)
    app.dependency_overrides.pop(get_storage_adapter, None)


async def test_full_publish_flow(db_session, api_client, monkeypatch, tmp_path) -> None:
    FakeBot.sent = []
    FakePublisher.calls = []
    monkeypatch.setattr("app.adapters.telegram.http_bot.HttpTelegramBot", FakeBot)
    app.dependency_overrides[get_telegram_publisher] = lambda: FakePublisher()
    app.dependency_overrides[get_storage_adapter] = lambda: _storage(tmp_path)

    owner = await create_owner(db_session, email="owner@example.com", password="secret123")
    channel = Channel(telegram_id=1284099327, title="MANU", channel_type="public_channel")
    db_session.add(channel)
    await db_session.flush()
    await AppSettingsService(db_session).save_telegram(
        bot_token=BOT_TOKEN, owner_user_id=OWNER_TG
    )
    await AppSettingsService(db_session).save_publishing(token=PUB_TOKEN, channel=TARGET)
    await db_session.commit()
    headers = _auth(owner)

    # 1. Черновик
    created = await api_client.post(
        "/api/v1/posts",
        json={
            "channel_id": str(channel.id),
            "title": "E2E пост",
            "content": "Текст сквозного сценария",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    post_id = created.json()["id"]

    # 2. На согласование → IN_REVIEW + outbox-событие, сеть не вызывается
    submitted = await api_client.post(f"/api/v1/posts/{post_id}/submit", headers=headers)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "IN_REVIEW"

    outbox = list(
        (
            await db_session.execute(
                select(NotificationOutbox)
                .where(NotificationOutbox.post_id == post_id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    assert len(outbox) == 1
    assert outbox[0].status == "pending"
    assert FakeBot.sent == []

    # 3. Worker доставляет карточку после commit
    report = await _deliver_notification_outbox()
    assert report["sent"] == 1
    assert len(FakeBot.sent) == 1
    assert FakeBot.sent[0]["chat_id"] == OWNER_TG
    card = await db_session.scalar(
        select(TelegramApprovalMessage)
        .where(TelegramApprovalMessage.post_id == post_id)
        .execution_options(populate_existing=True)
    )
    assert card is not None
    assert card.message_id == FakeBot.sent[0]["message_id"]

    # 4. OWNER одобряет
    approved = await api_client.post(f"/api/v1/posts/{post_id}/approve", headers=headers)
    assert approved.status_code == 200, approved.text
    # Одобрение без времени → автослот → SCHEDULED
    assert approved.json()["status"] == "SCHEDULED"
    assert approved.json()["scheduled_at"] is not None

    # 5. Публикация — единственный путь через PublishingService
    published = await api_client.post(f"/api/v1/publishing/posts/{post_id}", headers=headers)
    assert published.status_code == 200, published.text
    job = published.json()
    assert job["status"] == "published"
    assert job["telegram_message_id"] == 4321
    assert FakePublisher.calls == [
        {"channel": TARGET, "text": "Текст сквозного сценария"}
    ]

    # 6. Конечные состояния в БД
    post = await db_session.scalar(
        select(Post).where(Post.id == post_id).execution_options(populate_existing=True)
    )
    assert post is not None and post.status == "PUBLISHED"
    stored_job = await db_session.scalar(
        select(PublishJob)
        .where(PublishJob.post_id == post_id)
        .execution_options(populate_existing=True)
    )
    assert stored_job is not None and stored_job.status == "published"
    audit = await db_session.scalar(
        select(AuditLog).where(AuditLog.action == "publish_published")
    )
    assert audit is not None and audit.entity_id == post_id
    row = await db_session.scalar(
        select(NotificationOutbox)
        .where(NotificationOutbox.post_id == post_id)
        .execution_options(populate_existing=True)
    )
    assert row is not None and row.status == "sent"
