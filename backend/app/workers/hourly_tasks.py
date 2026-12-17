"""Celery задачи для часовой генерации постов."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.workers.hourly_tasks.generate_hourly_posts")
def generate_hourly_posts() -> dict[str, Any]:
    """Создаёт посты из шаблонов и ставит их в пайплайн согласования/публикации.

    Возвращает отчёт: сколько шаблонов обработано, сколько постов создано,
    какие ошибки возникли.
    """
    return asyncio.run(_generate_hourly_posts())


async def _generate_hourly_posts() -> dict[str, Any]:
    from app.db.session import dispose_engine, get_session_factory
    from app.services.hourly_post_generator import HourlyPostGenerator

    report: dict[str, Any] = {"templates_processed": 0, "posts_created": 0, "errors": {}}

    try:
        factory = get_session_factory()
        async with factory() as session:
            generator = HourlyPostGenerator(session)
            result = await generator.generate_and_schedule()
            report.update(result)
            await session.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("generate_hourly_posts failed")
        report["errors"]["fatal"] = f"{type(exc).__name__}: {exc}"
    finally:
        await dispose_engine()

    return report


@celery_app.task(name="app.workers.hourly_tasks.ping")
def hourly_ping() -> str:
    """Диагностическая задача: проверяет, что hourly worker видит очередь."""
    return "hourly-pong"
