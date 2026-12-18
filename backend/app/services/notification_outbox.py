"""Transactional outbox уведомлений модерации (Этап 5).

`enqueue_review_notifications()` вызывается из `PostService.submit()` и лишь
добавляет строки в БД — в той же транзакции, что и перевод поста в IN_REVIEW.
Отправка идёт отдельным воркером (`deliver_pending_outbox`) строго после
commit: при rollback вызывающего кода событие не остаётся, а Telegram не
получает уведомление о незафиксированном посте.

Гарантии:
  * событие помечается `sent` только после подтверждённого ответа Telegram
    (message_id в TelegramApprovalMessage);
  * временная ошибка Telegram оставляет событие `pending` до `max_attempts`;
  * устаревшее событие (пост уже не IN_REVIEW или версия изменилась) не
    отправляется — статус `failed`, причина в `last_error`.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import NotificationOutbox, Post, PostVersion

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


async def deliver_pending_outbox(
    *,
    limit: int = 50,
    max_attempts: int = 5,
) -> dict[str, int]:
    """Доставляет pending-события outbox в Telegram.

    Вызывается воркером. Каждое событие обрабатывается в отдельной сессии и
    транзакции: успешная отправка (TelegramApprovalMessage + статус sent)
    коммитится целиком.
    """
    from app.adapters.telegram.http_bot import HttpTelegramBot
    from app.db.session import get_session_factory
    from app.services.app_settings import AppSettingsService
    from app.services.approval_bot import ApprovalBotService
    from app.services.posts import PostNotFound, PostService

    report = {"pending": 0, "sent": 0, "retry": 0, "failed": 0, "skipped": 0}
    factory = get_session_factory()

    async with factory() as session:
        resolved = await AppSettingsService(session).telegram()
        bot_token = resolved.bot_token
        dashboard_url = resolved.dashboard_url or ""
        row_ids = list(
            (
                await session.execute(
                    select(NotificationOutbox.id)
                    .where(NotificationOutbox.status == "pending")
                    .order_by(NotificationOutbox.created_at)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )

    report["pending"] = len(row_ids)
    if not row_ids:
        return report
    if not bot_token:
        logger.warning(
            "notification outbox: Telegram-бот не настроен — %d событий ждут доставки",
            len(row_ids),
        )
        return report

    bot = HttpTelegramBot(bot_token, timeout=30)
    try:
        for row_id in row_ids:
            async with factory() as session:
                row = await session.get(NotificationOutbox, row_id)
                if row is None or row.status != "pending":
                    continue

                posts = PostService(session)
                try:
                    post = await posts.get(row.post_id)
                except PostNotFound:
                    row.status = "failed"
                    row.last_error = "post_not_found"
                    await session.commit()
                    report["skipped"] += 1
                    continue

                version = await posts.current_version(row.post_id)
                if (
                    post.status != "IN_REVIEW"
                    or version is None
                    or version.id != row.post_version_id
                ):
                    row.status = "failed"
                    row.last_error = "stale: статус поста или версия изменились до отправки"
                    await session.commit()
                    report["skipped"] += 1
                    continue

                service = ApprovalBotService(session, bot)
                try:
                    await service.notify_post(
                        row.post_id,
                        chat_id=row.chat_id,
                        dashboard_url=dashboard_url,
                        allow_approve=row.can_approve,
                    )
                except Exception as exc:  # временная ошибка — повторим позже
                    await session.rollback()
                    row = await session.get(NotificationOutbox, row_id)
                    if row is not None:
                        row.attempts += 1
                        row.last_error = f"{type(exc).__name__}: {exc}"[:1000]
                        if row.attempts >= max_attempts:
                            row.status = "failed"
                            report["failed"] += 1
                        else:
                            report["retry"] += 1
                        await session.commit()
                    logger.warning(
                        "notification outbox %s: ошибка отправки в чат %s: %s",
                        row_id,
                        row.chat_id if row is not None else "?",
                        exc,
                    )
                    continue

                row.status = "sent"
                row.sent_at = datetime.now(UTC)
                await session.commit()
                report["sent"] += 1
    finally:
        await bot.aclose()

    return report
