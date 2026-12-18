"""Celery-приложение MANU AI.

Основание: MASTER PROMPT §11 (стек: Celery + Redis), ADR-003 (background jobs),
§6.12 (публикация по расписанию), §16 (Docker Compose: сервисы worker и beat).

Брокер и backend результата берутся из настроек: `CELERY_BROKER_URL`,
`CELERY_RESULT_BACKEND`, иначе — `REDIS_URL`.
"""

from __future__ import annotations

import os
import sys

def _is_celery_process() -> bool:
    """True только для процессов Celery (worker/beat)."""
    if os.environ.get("ENVIRONMENT", "").lower() == "test":
        return False
    argv = " ".join(sys.argv[:3]).lower()
    return "celery" in os.path.basename(sys.argv[0]).lower() or "celery" in argv


# gevent monkey-patching нужен процессам Celery (worker/beat): зелёные потоки
# дают asyncpg свой контекст. В backend (uvicorn) и тестах патч, наоборот,
# ломает asyncio/httpx и sync-зависимости FastAPI (threadpool) — не применяем.
if _is_celery_process():
    import gevent.monkey

    gevent.monkey.patch_all()

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

_settings = get_settings()
_BROKER = _settings.celery_broker_url or _settings.redis_url
_BACKEND = _settings.celery_result_backend or _settings.redis_url

celery_app = Celery("manu", broker=_BROKER, backend=_BACKEND)

# Сброс engine при инициализации worker'а (важно для asyncpg + prefork pool)
from celery.signals import worker_process_init
import logging

_logger = logging.getLogger(__name__)
_handler = logging.StreamHandler(sys.stdout)
_handler.setLevel(logging.INFO)
_formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
_handler.setFormatter(_formatter)
_logger.addHandler(_handler)
_logger.setLevel(logging.INFO)
_logger.propagate = True

# Register signal handler immediately at module level
print("REGISTERING worker_process_init SIGNAL HANDLER", flush=True)
_logger.info("REGISTERING worker_process_init SIGNAL HANDLER")

@worker_process_init.connect
def _reset_engine_on_worker_init(**kwargs):
    print("WORKER_PROCESS_INIT SIGNAL RECEIVED", flush=True)
    _logger.info("worker_process_init signal received, resetting engine")
    import app.db.session as _session
    # Properly dispose old engine to close parent's connections
    if _session._engine is not None:
        print("Disposing old engine", flush=True)
        _logger.info("Disposing old engine")
        # Use sync engine disposal to avoid greenlet issues
        _session._engine.sync_engine.dispose()
    _session._engine = None
    _session._session_factory = None
    print("Engine reset complete", flush=True)

# Register signal handler immediately
print("REGISTERED worker_process_init SIGNAL HANDLER", flush=True)
_logger.info("REGISTERED worker_process_init SIGNAL HANDLER")

# Автоматический поиск задач без импорта на уровне модуля
celery_app.autodiscover_tasks([
    "app.workers.tasks",
    "app.workers.hourly_tasks",
])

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
    worker_pool="gevent",
    beat_schedule={
        # Свип запланированных публикаций (§6.12): публикует только те посты,
        # у которых approval актуален — проверка выполняется внутри
        # PublishingService.publish (assert_publishable + content hash).
        "publish-due-posts": {
            "task": "app.workers.tasks.publish_due_posts",
            "schedule": float(_settings.publish_sweep_interval),
        },
        # Доставка transactional outbox уведомлений модерации (Этап 5):
        # уведомление уходит только после commit транзакции submit.
        "deliver-notification-outbox": {
            "task": "app.workers.tasks.deliver_notification_outbox",
            "schedule": float(_settings.notification_outbox_interval),
        },
        # Генерация контента вынесена на Hermes (cron-джоб в профиле manu,
        # helper manu_push_post.py) — Celery-задача generate-hourly-posts отключена.
    },
)

