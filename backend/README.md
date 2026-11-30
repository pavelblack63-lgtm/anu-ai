"""MANU AI backend package.

Исходный код приложения: `app/`. Требования: `pyproject.toml`.

Запуск API:      uvicorn app.main:app
Миграции:        alembic upgrade head
Тесты:           pytest
Фоновые задачи:  celery -A app.workers.celery_app worker
Планировщик:     celery -A app.workers.celery_app beat

Полная документация — в корне репозитория: ../README.md и ../docs/.
"""
