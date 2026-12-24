"""Этап 5: transactional outbox уведомлений модерации.

Событие «карточка согласования» пишется в БД вместе с IN_REVIEW; воркер
доставляет его в Telegram только после commit и повторяет при временных
ошибках. При rollback уведомление не отправляется.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from sqlalchemy import select

from app.adapters.errors import AdapterUnavailable, AdapterUncertain
from app.domain.models import (
    Channel,
    NotificationOutbox,
    Post,
    TelegramApprovalMessage,
)
from app.services.app_settings import AppSettingsService
from app.services.posts import PostService
from app.workers.tasks import _deliver_notification_outbox

BOT_TOKEN = "123456789:AAHfake_bot_token_for_tests_000"
OWNER_TELEGRAM_ID = 555


class FakeBot:
    sent: ClassVar[list[dict]] = []
    error: ClassVar[Exception | None] = None
    next_message_id: ClassVar[int] = 5000

    def __init__(self, token: str, **kwargs) -> None:
        self.token = token

    async def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None) -> dict:
        if FakeBot.error is not None:
            raise FakeBot.error
        FakeBot.next_message_id += 1
        FakeBot.sent.append(
            {
                "chat_id": chat_id,
                "text": text,
                "reply_markup": reply_markup,
                "message_id": FakeBot.next_message_id,
            }
        )
        return {"message_id": FakeBot.next_message_id}

    async def aclose(self) -> None:
        return None


@pytest.fixture
def fake_bot(monkeypatch):
    FakeBot.sent = []
    FakeBot.error = None
    FakeBot.next_message_id = 5000
    monkeypatch.setattr("app.adapters.telegram.http_bot.HttpTelegramBot", FakeBot)
    return FakeBot


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=1264099327, title="MANU", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    return channel


async def _prepare_telegram(session) -> None:
    await AppSettingsService(session).save_telegram(
        bot_token=BOT_TOKEN, owner_user_id=OWNER_TELEGRAM_ID
    )
    await session.flush()


async def _draft(session, channel_id) -> Post:
    posts = PostService(session)
    post, _ = await posts.create(
        channel_id=channel_id, title="Пост", content="Текст публикации", media_ids=None
    )
    return post


async def _outbox_rows(db_session, post_id):
    result = await db_session.execute(
        select(NotificationOutbox)
        .where(NotificationOutbox.post_id == post_id)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


# =====================================================================
# Транзакционные границы
# =====================================================================


async def test_submit_writes_outbox_in_same_transaction_without_network(
    db_session, fake_bot
) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)

    await PostService(db_session).submit(post.id)

    rows = await _outbox_rows(db_session, post.id)
    assert len(rows) == 1
    assert rows[0].status == "pending"
    assert rows[0].chat_id == OWNER_TELEGRAM_ID
    assert rows[0].can_approve is True
    assert rows[0].event_type == "review_card"
    assert fake_bot.sent == []  # внутри submit сеть не вызывается


async def test_rollback_leaves_no_outbox_event(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await db_session.commit()

    post_id = post.id
    posts = PostService(db_session)
    await posts.submit(post_id)
    await db_session.rollback()

    rows = await _outbox_rows(db_session, post_id)
    assert rows == []
    refreshed = await db_session.scalar(
        select(Post).where(Post.id == post_id).execution_options(populate_existing=True)
    )
    assert refreshed is not None and refreshed.status == "DRAFT"
    assert fake_bot.sent == []


async def test_worker_does_not_send_before_commit(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await PostService(db_session).submit(post.id)
    # commit не сделан — событие не видно воркеру в отдельной сессии

    report = await _deliver_notification_outbox()

    assert report["pending"] == 0
    assert fake_bot.sent == []
    await db_session.rollback()


# =====================================================================
# Доставка воркером
# =====================================================================


async def test_worker_delivers_after_commit(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await PostService(db_session).submit(post.id)
    await db_session.commit()

    report = await _deliver_notification_outbox()

    assert report["pending"] == 1
    assert report["sent"] == 1
    assert len(fake_bot.sent) == 1
    assert fake_bot.sent[0]["chat_id"] == OWNER_TELEGRAM_ID

    rows = await _outbox_rows(db_session, post.id)
    assert rows[0].status == "sent"
    assert rows[0].sent_at is not None

    message = await db_session.scalar(
        select(TelegramApprovalMessage)
        .where(TelegramApprovalMessage.post_id == post.id)
        .execution_options(populate_existing=True)
    )
    assert message is not None
    assert message.message_id == fake_bot.sent[0]["message_id"]
    assert message.post_version_id == rows[0].post_version_id


async def test_telegram_error_keeps_event_for_retry(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await PostService(db_session).submit(post.id)
    await db_session.commit()

    fake_bot.error = AdapterUnavailable("telegram unavailable")
    report = await _deliver_notification_outbox()

    assert report["retry"] == 1
    assert report["sent"] == 0
    rows = await _outbox_rows(db_session, post.id)
    assert rows[0].status == "pending"
    assert rows[0].attempts == 1
    assert rows[0].last_error == "AdapterUnavailable"

    # Telegram восстановился — событие доставлено повторной попыткой
    fake_bot.error = None
    report = await _deliver_notification_outbox()
    assert report["sent"] == 1
    rows = await _outbox_rows(db_session, post.id)
    assert rows[0].status == "sent"
    assert rows[0].attempts == 2


async def test_event_failed_after_max_attempts(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await PostService(db_session).submit(post.id)
    await db_session.commit()

    fake_bot.error = AdapterUnavailable("down")
    for _ in range(5):
        await _deliver_notification_outbox()

    rows = await _outbox_rows(db_session, post.id)
    assert rows[0].status == "failed"
    assert rows[0].attempts == 5


async def test_repeat_processing_does_not_duplicate(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await PostService(db_session).submit(post.id)
    await db_session.commit()

    await _deliver_notification_outbox()
    assert len(fake_bot.sent) == 1

    report = await _deliver_notification_outbox()
    assert report["pending"] == 0
    assert len(fake_bot.sent) == 1


async def test_stale_event_not_delivered(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    posts = PostService(db_session)
    await posts.submit(post.id)
    await db_session.commit()

    # Контент изменён → новая версия, пост ушёл из IN_REVIEW
    await posts.update_content(post.id, content="Новый текст")
    await db_session.commit()

    report = await _deliver_notification_outbox()

    assert report["sent"] == 0
    assert report["skipped"] == 1
    assert fake_bot.sent == []
    rows = await _outbox_rows(db_session, post.id)
    assert rows[0].status == "failed"
    assert "stale" in (rows[0].last_error or "")


async def test_two_workers_claim_one_review_event(db_session, fake_bot, monkeypatch) -> None:
    first_send = asyncio.Event()
    release = asyncio.Event()
    saved_send = fake_bot.send_message

    async def hold_first_send(self, *args, **kwargs):
        message = await saved_send(self, *args, **kwargs)
        first_send.set()
        await release.wait()
        return message

    monkeypatch.setattr(fake_bot, "send_message", hold_first_send)
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await PostService(db_session).submit(post.id)
    await db_session.commit()

    worker = asyncio.create_task(_deliver_notification_outbox())
    try:
        await asyncio.wait_for(first_send.wait(), timeout=5)
        other = await asyncio.wait_for(_deliver_notification_outbox(), timeout=5)
        assert other["sent"] == 0
    finally:
        release.set()
        first = await asyncio.wait_for(worker, timeout=5)
    assert first["sent"] == 1
    assert len(fake_bot.sent) == 1


async def test_indeterminate_send_never_retries(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await PostService(db_session).submit(post.id)
    await db_session.commit()

    fake_bot.error = AdapterUncertain("No confirmation")
    assert (await _deliver_notification_outbox())["needs_review"] == 1
    fake_bot.error = None
    assert (await _deliver_notification_outbox())["sent"] == 0
    assert fake_bot.sent == []
    row, = await _outbox_rows(db_session, post.id)
    assert row.status == "needs_review"
    assert row.attempts == 1


async def test_interrupted_claim_requires_manual_review(db_session, fake_bot) -> None:
    channel = await _channel(db_session)
    await _prepare_telegram(db_session)
    post = await _draft(db_session, channel.id)
    await PostService(db_session).submit(post.id)
    row, = await _outbox_rows(db_session, post.id)
    row.status = "sending"
    row.updated_at = datetime.now(UTC) - timedelta(minutes=11)
    await db_session.commit()

    report = await _deliver_notification_outbox()
    assert report["needs_review"] == 1
    assert fake_bot.sent == []
    row, = await _outbox_rows(db_session, post.id)
    assert row.status == "needs_review"
