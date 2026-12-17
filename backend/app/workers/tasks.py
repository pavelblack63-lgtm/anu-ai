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
import greenlet
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def run_async(coro):
    """Run async coroutine properly handling event loop context."""
    try:
        loop = asyncio.get_running_loop()
        # We're in an event loop, run in a separate thread
        import concurrent.futures
        def run_coro():
            return asyncio.run(coro)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(run_coro)
            return future.result(timeout=300)
    except RuntimeError:
        # No running event loop, safe to use asyncio.run()
        return asyncio.run(coro)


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


async def _publish_due_posts() -> dict[str, Any]:
    # Импорты внутри функции: celery импортирует модуль до инициализации
    # окружения, а сервисы тянут настройки и БД.
    from app.adapters.storage.local import LocalStorageAdapter
    from app.adapters.telegram.http_publisher import HttpTelegramPublisher
    from app.api.deps import get_media_root
    from app.core.config import get_settings
    from app.db.session import dispose_engine, get_session_factory
    from app.domain.models import Post
    from app.services.app_settings import AppSettingsService
    from app.services.publishing import PublishingService

    settings = get_settings()
    now = datetime.now(UTC)
    report: dict[str, Any] = {"due": 0, "published": [], "failed": {}}

    # Создаём storage вручную (вне FastAPI DI)
    allowed = {item.strip() for item in settings.media_allowed_mime.split(",")}
    storage = LocalStorageAdapter(
        get_media_root(),
        max_bytes=settings.media_max_file_bytes,
        allowed_mime=allowed,
    )

    factory = get_session_factory()
    async with factory() as session:
        from app.services.app_settings import AppSettingsService
        resolved = await AppSettingsService(session).publishing()
        publisher = HttpTelegramPublisher(resolved.token) if resolved.token and resolved.channel else None

    try:
        factory = get_session_factory()
        async with factory() as session:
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

            service = PublishingService(
                session,
                publisher,
                storage,
                settings.telegram_publish_channel or None,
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
    finally:
        # Don't dispose engine here - let the worker manage the engine lifecycle
        pass

    return report
