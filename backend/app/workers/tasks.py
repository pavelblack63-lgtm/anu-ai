"""Задачи Celery MANU AI.

Каждая задача — обёртка над сервисным слоем; бизнес-логика остаётся в
`app.services.*`, чтобы HTTP-роуты и фоновые задачи вели себя одинаково.

§6.12: публикация выполняется только PublishingService, поэтому задача
`sweep_scheduled_posts` не отправляет ничего сама — она лишь выбирает
посты, у которых наступило время, и передаёт их сервису. Проверка статуса,
approval, content hash и идемпотентности остаётся внутри сервиса.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


DEFAULT_TASK_TIMEOUT_SECONDS = 300.0


def run_async(coro, *, timeout: float = DEFAULT_TASK_TIMEOUT_SECONDS) -> Any:
    """Выполняет корутину в собственном event loop, затем закрывает пул БД.

    Celery worker (prefork) переиспользует процесс для следующих задач, поэтому
    нельзя оставлять соединения asyncpg, привязанные к закрытому loop: каждая
    задача получает новый loop, а пул SQLAlchemy освобождается в этом же loop.
    Сверху — таймаут (по умолчанию 300 с), чтобы зависшая задача не занимала
    prefork-слот бесконечно. Вызов из уже работающего event loop (скрипт/тест)
    выполняется в отдельном потоке со своим loop.
    """
    from concurrent.futures import ThreadPoolExecutor

    from app.db.session import dispose_engine

    def _runner() -> Any:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            return loop.run_until_complete(asyncio.wait_for(coro, timeout=timeout))
        finally:
            try:
                loop.run_until_complete(dispose_engine())
            except Exception:
                logger.exception("dispose_engine в Celery-задаче не удался")
            asyncio.set_event_loop(None)
            loop.close()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _runner()
    # Уже внутри работающего loop: новый loop в этом потоке не запустить.
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_runner).result()


@celery_app.task(name="app.workers.tasks.ping")
def ping() -> str:
    """Диагностическая задача: проверяет, что worker видит очередь."""
    return "pong"


@celery_app.task(name="app.workers.tasks.publish_due_posts")
def publish_due_posts() -> dict[str, Any]:
    """Публикует посты в статусе SCHEDULED, у которых наступило время.

    Возвращает отчёт: сколько найдено, что опубликовано, что упало и почему.
    Ошибка по одному посту не останавливает обработку остальных.
    """
    return run_async(_publish_due_posts())


@celery_app.task(name="app.workers.tasks.deliver_notification_outbox")
def deliver_notification_outbox() -> dict[str, Any]:
    """Доставляет transactional outbox уведомлений модерации.

    Запускается строго после commit транзакции submit: события, оставшиеся
    после rollback, доставлены не будут.
    """
    return run_async(_deliver_notification_outbox())


async def _deliver_notification_outbox() -> dict[str, Any]:
    from app.services.notification_outbox import deliver_pending_outbox

    return await deliver_pending_outbox()


async def _publish_due_posts() -> dict[str, Any]:
    # Импорты внутри функции: celery импортирует модуль до инициализации
    # окружения, а сервисы тянут настройки и БД.
    from app.adapters.telegram.http_publisher import HttpTelegramPublisher
    from app.db.session import get_session_factory
    from app.domain.models import Post
    from app.services.app_settings import AppSettingsService
    from app.services.media_storage import build_media_storage
    from app.services.publishing import PublishingService

    now = datetime.now(UTC)
    report: dict[str, Any] = {
        "due": 0, "published": [], "needs_review": [], "failed": {}, "skipped": [],
    }

    storage = build_media_storage()
    factory = get_session_factory()
    async with factory() as session:
        resolved = await AppSettingsService(session).publishing()
        stmt = (
            select(Post.id)
            .where(
                Post.status == "SCHEDULED",
                Post.scheduled_at.is_not(None),
                Post.scheduled_at <= now,
            )
            .order_by(Post.scheduled_at)
        )
        post_ids = list((await session.execute(stmt)).scalars().all())
    report["due"] = len(post_ids)
    if not post_ids:
        return report
    if not resolved.ready or not resolved.token:
        report["skipped"] = [str(post_id) for post_id in post_ids]
        logger.warning("publish_due_posts: публикация не настроена, due=%d", len(post_ids))
        return report

    publisher = HttpTelegramPublisher(resolved.token)
    try:
        for post_id in post_ids:
            # Отдельная сессия сохраняет независимость постов после rollback.
            async with factory() as session:
                service = PublishingService(session, publisher, storage, resolved.channel)
                try:
                    job = await service.publish(post_id)
                except Exception as exc:
                    logger.warning("publish_due_posts: post %s не опубликован: %s", post_id, exc)
                    report["failed"][str(post_id)] = f"{type(exc).__name__}: {exc}"
                    await session.rollback()
                else:
                    result = {"post_id": str(post_id), "job": job.status}
                    if job.status == "published":
                        report["published"].append(result)
                    elif job.status in {"needs_review", "sending"}:
                        report["needs_review"].append(result)
                    else:
                        report["failed"][str(post_id)] = f"job status: {job.status}"
    finally:
        await publisher.aclose()

    return report


@celery_app.task(name="app.workers.tasks.weekly_giveaways")
def weekly_giveaways() -> dict[str, Any]:
    return run_async(_weekly_giveaways())


async def _weekly_giveaways() -> dict[str, Any]:
    from html import escape

    from app.adapters.telegram.http_bot import HttpTelegramBot
    from app.core.config import get_settings
    from app.db.session import get_session_factory
    from app.domain.models import Giveaway
    from app.services.ai_runtime import build_orchestrator
    from app.services.app_settings import AppSettingsService
    from app.services.giveaway_ideas import generate_week, is_cycle_week, week_start
    from app.services.primary_channel import is_primary_channel

    settings = get_settings()
    channel_id = settings.giveaway_weekly_channel_id
    if not channel_id:
        return {"status": "disabled"}
    week = week_start()
    if not is_cycle_week(week, settings.giveaway_cycle_start, settings.giveaway_interval_weeks):
        return {"status": "outside_cycle"}
    async with get_session_factory()() as session:
        if not await is_primary_channel(session, channel_id):
            logger.warning("GIVEAWAY_WEEKLY_CHANNEL_ID не соответствует основному каналу")
            return {"status": "invalid_channel"}
        exists = await session.scalar(
            select(Giveaway.id).where(
                Giveaway.channel_id == channel_id, Giveaway.week_of == week
            )
        )
        if exists:
            return {"status": "exists"}
        runner = await build_orchestrator(session)
        try:
            batch = await generate_week(session, channel_id, runner)
            cfg = await AppSettingsService(session).telegram()
            await session.commit()
        finally:
            if runner.llm:
                await runner.llm.aclose()
    if (get_settings().telegram_bot_enabled and cfg.bot_token
            and cfg.owner_user_id and cfg.owner_user_id > 0):
        bot = HttpTelegramBot(cfg.bot_token)
        try:
            titles = "\n".join(f"• {escape(v['title'])}" for v in batch.variants)
            link = escape((cfg.dashboard_url or "").rstrip("/"))
            await bot.send_message(
                cfg.owner_user_id,
                f"🎁 Три идеи на неделю\n\n{titles}\n\nВыберите одну в MANU AI → "
                f"Розыгрыши.\n{link}/giveaways",
            )
        finally:
            await bot.aclose()
    return {"status": "created", "id": str(batch.id)}
