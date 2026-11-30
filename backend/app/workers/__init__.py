"""Фоновые задачи MANU AI (ADR-003).

Пакет содержит Celery-приложение (`celery_app`) и задачи (`tasks`).

Запуск:
    celery -A app.workers.celery_app worker --loglevel=info
    celery -A app.workers.celery_app beat --loglevel=info --scheduler redbeat.RedBeatScheduler
"""

from app.workers.celery_app import celery_app

__all__ = ["celery_app"]
