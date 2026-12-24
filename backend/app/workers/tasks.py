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
    report: dict[str, Any] = {"due": 0, "published": [], "failed": {}, "skipped": []}

    # Storage по общим правилам (вне FastAPI DI)
    storage = build_media_storage()

    factory = get_session_factory()
    async with factory() as session:
        # Единый источник настроек: AppSettingsService (БД → .env), поле за полем.
        resolved = await AppSettingsService(session).publishing()
        publisher = (
            HttpTelegramPublisher(resolved.token) if resolved.ready and resolved.token else None
        )
        stmt = (
            select(Post)
            .where(
                Post.status == "SCHEDULED",
                Post.scheduled_at.is_not(None),
                Post.scheduled_at <= now,
            )
            .order_by(Post.scheduled_at)
        )
        posts = (await session.execute(stmt)).scalars().all()
        report["due"] = len(posts)
        if not posts:
            return report

        # Флаг читается здесь, в момент выполнения задачи: посты, поставленные
        # в очередь при включённом флаге, при выключенном не публикуются.
        if not resolved.ready:
            report["skipped"] = [str(post.id) for post in posts]
            logger.warning(
                "publish_due_posts: пропуск — публикация не готова "
                "(enabled=%s, token=%s, channel=%s, due=%d)",
                resolved.enabled,
                bool(resolved.token),
                bool(resolved.channel),
                len(posts),
            )
            return report

        service = PublishingService(
            session,
            publisher,
            storage,
            resolved.channel,
        )
        for post in posts:
            try:
                job = await service.publish(post.id)
            except Exception as exc:  # отчёт по каждому посту, не роняем свип
                # Публикация не прошла: approval/идемпотентность/Telegram.
                # Статус не подменяем — сервис уже отразил его честно.
                logger.warning("publish_due_posts: post %s не опубликован: %s", post.id, exc)
                report["failed"][str(post.id)] = f"{type(exc).__name__}: {exc}"
                await session.rollback()
            else:
                report["published"].append({"post_id": str(post.id), "job": job.status})

    return report
