"""Очередь карточек согласования. Сначала фиксируем захват в БД, потом отправляем."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterResponseError, AdapterUnavailable
from app.adapters.telegram.base import TelegramBot
from app.db.session import get_session_factory
from app.domain.models import NotificationOutbox, Post, PostVersion, TelegramApprovalMessage

logger = logging.getLogger("manu.notification_outbox")

EVENT_REVIEW_CARD = "review_card"


async def enqueue_review_notifications(
    session: AsyncSession,
    *,
    post: Post,
    version: PostVersion,
) -> list[NotificationOutbox]:
    """Добавляет события «карточка согласования» в outbox (без сети).

    Получатели те же, что и раньше: OWNER (с правом одобрения) и EDITOR.
    Если бот не настроен или нет получателей — событий нет.
    """
    from app.services.app_settings import AppSettingsService
    from app.services.approval_bot import approval_recipients

    resolved = await AppSettingsService(session).telegram()
    if not resolved.bot_token or resolved.owner_user_id is None:
        return []

    rows: list[NotificationOutbox] = []
    for chat_id, can_approve in await approval_recipients(session, resolved.owner_user_id):
        row = NotificationOutbox(
            event_type=EVENT_REVIEW_CARD,
            post_id=post.id,
            post_version_id=version.id,
            chat_id=chat_id,
            can_approve=can_approve,
            status="pending",
        )
        session.add(row)
        rows.append(row)
    if rows:
        await session.flush()
    return rows


async def get_or_enqueue_review_event(
    session: AsyncSession, *, post: Post, version: PostVersion, chat_id: int, can_approve: bool
) -> NotificationOutbox:
    """Ручной запрос использует ту же карточку; вызывающий держит блокировку поста."""
    row = await session.scalar(
        select(NotificationOutbox)
        .where(
            NotificationOutbox.event_type == EVENT_REVIEW_CARD,
            NotificationOutbox.post_id == post.id,
            NotificationOutbox.post_version_id == version.id,
            NotificationOutbox.chat_id == chat_id,
        )
        .order_by(NotificationOutbox.created_at.desc(), NotificationOutbox.id.desc())
        .limit(1)
    )
    if row is None:
        row = NotificationOutbox(
            event_type=EVENT_REVIEW_CARD,
            post_id=post.id,
            post_version_id=version.id,
            chat_id=chat_id,
            can_approve=can_approve,
            status="pending",
        )
        session.add(row)
        await session.flush()
    return row


async def deliver_review_event(
    row_id: uuid.UUID, bot: TelegramBot, dashboard_url: str, *, max_attempts: int = 5
) -> tuple[str, TelegramApprovalMessage | None]:
    from app.services.approval_bot import ApprovalBotService
    from app.services.posts import PostNotFound, PostService, PostStateError, ReviewPhotoRequired

    factory = get_session_factory()
    async with factory() as session:
        # Только один worker или ручной запрос может перевести pending → sending.
        claimed = await session.scalar(
            update(NotificationOutbox)
            .where(NotificationOutbox.id == row_id, NotificationOutbox.status == "pending")
            .values(status="sending", attempts=NotificationOutbox.attempts + 1)
            .returning(NotificationOutbox.id)
        )
        if claimed is None:
            row = await session.get(NotificationOutbox, row_id)
            if row is not None and row.status == "sent":
                message = await session.scalar(
                    select(TelegramApprovalMessage)
                    .where(
                        TelegramApprovalMessage.post_version_id == row.post_version_id,
                        TelegramApprovalMessage.chat_id == row.chat_id,
                        TelegramApprovalMessage.created_at >= row.created_at,
                    )
                    .order_by(TelegramApprovalMessage.created_at.desc())
                    .limit(1)
                )
                return "already_sent", message
            return (row.status if row is not None else "skipped"), None
        await session.commit()

        # Сетевой вызов не вернёт событие в pending при падении процесса.
        # Блокировка защищает от перевода зависших задач на ручную сверку в ходе отправки.
        row = await session.scalar(
            select(NotificationOutbox)
            .where(NotificationOutbox.id == row_id, NotificationOutbox.status == "sending")
            .with_for_update()
        )
        if row is None:
            return "skipped", None

        try:
            async with session.begin_nested():
                posts = PostService(session)
                post = await session.scalar(
                    select(Post).where(Post.id == row.post_id).with_for_update()
                )
                version = await posts.current_version(row.post_id)
                if (
                    post is None
                    or post.status != "IN_REVIEW"
                    or version is None
                    or version.id != row.post_version_id
                ):
                    raise PostStateError("Версия или статус поста изменились до отправки")
                message = await ApprovalBotService(session, bot).notify_post(
                    row.post_id,
                    chat_id=row.chat_id,
                    dashboard_url=dashboard_url,
                    allow_approve=row.can_approve,
                    expected_version_id=row.post_version_id,
                )
        except ReviewPhotoRequired:
            row.status = "failed"
            row.last_error = "Фото недоступно или права не подтверждены"
            outcome = "failed"
        except (PostNotFound, PostStateError):
            row.status = "failed"
            row.last_error = "stale: статус поста или версия изменились до отправки"
            outcome = "skipped"
        except (AdapterUnavailable, AdapterResponseError) as exc:
            # Telegram явно отказал или соединение не было установлено.
            row.status = "failed" if row.attempts >= max_attempts else "pending"
            row.last_error = type(exc).__name__
            outcome = "failed" if row.status == "failed" else "retry"
        except Exception as exc:
            # Если неизвестно, дошло ли сообщение, повтор может создать дубль.
            row.status = "needs_review"
            row.last_error = f"uncertain: {type(exc).__name__}"
            outcome = "needs_review"
        else:
            row.status = "sent"
            row.sent_at = datetime.now(UTC)
            row.last_error = None
            await session.commit()
            return "sent", message

        await session.commit()
        if outcome != "skipped":
            logger.warning("notification outbox %s: %s (%s)", row_id, outcome, row.last_error)
        return outcome, None


async def deliver_pending_outbox(
    *, limit: int = 50, max_attempts: int = 5
) -> dict[str, int]:
    from app.adapters.telegram.http_bot import HttpTelegramBot
    from app.services.app_settings import AppSettingsService

    report = dict.fromkeys(("pending", "sent", "retry", "failed", "skipped", "needs_review"), 0)
    async with get_session_factory()() as session:
        # Восстановление после аварии: нельзя определить, был ли Telegram-вызов.
        stale = list(await session.scalars(
            select(NotificationOutbox)
            .where(
                NotificationOutbox.status == "sending",
                NotificationOutbox.updated_at < datetime.now(UTC) - timedelta(minutes=10),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        ))
        for row in stale:
            row.status = "needs_review"
            row.last_error = "uncertain: worker не завершил отправку"
            logger.warning("notification outbox %s: требуется сверка после сбоя", row.id)
        report["needs_review"] = len(stale)
        await session.commit()

        resolved = await AppSettingsService(session).telegram()
        row_ids = list(await session.scalars(
            select(NotificationOutbox.id)
            .where(NotificationOutbox.status == "pending")
            .order_by(NotificationOutbox.created_at)
            .limit(limit)
        ))
    report["pending"] = len(row_ids)
    if not row_ids:
        return report
    if not resolved.bot_token:
        logger.warning("notification outbox: бот не настроен, ожидают %d событий", len(row_ids))
        return report

    bot = HttpTelegramBot(resolved.bot_token, timeout=30)
    try:
        for row_id in row_ids:
            outcome, _ = await deliver_review_event(
                row_id, bot, resolved.dashboard_url or "", max_attempts=max_attempts
            )
            if outcome in report:
                report[outcome] += 1
    finally:
        await bot.aclose()
    return report
