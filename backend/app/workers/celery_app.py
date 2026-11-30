"""Celery-приложение MANU AI.

Основание: MASTER PROMPT §11 (стек: Celery + Redis), ADR-003 (background jobs),
§6.12 (публикация по расписанию), §16 (Docker Compose: сервисы worker и beat).

Брокер и backend результата берутся из настроек: `CELERY_BROKER_URL`,
`CELERY_RESULT_BACKEND`, иначе — `REDIS_URL`.
"""

from __future__ import annotations

from celery import Celery

from app.core.config import get_settings

_settings = get_settings()
_BROKER = _settings.celery_broker_url or _settings.redis_url
_BACKEND = _settings.celery_result_backend or _settings.redis_url

celery_app = Celery("manu", broker=_BROKER, backend=_BACKEND)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    # Экспорт задач: worker должен импортировать модуль до autodiscover.
    imports=("app.workers.tasks",),
    beat_schedule={
        # Свип запланированных публикаций (§6.12): публикует только те посты,
        # у которых approval актуален — проверка выполняется внутри
        # PublishingService.publish (assert_publishable + content hash).
        "publish-due-posts": {
            "task": "app.workers.tasks.publish_due_posts",
            "schedule": float(_settings.publish_sweep_interval),
        },
    },
)
