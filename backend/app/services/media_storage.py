"""Общая фабрика локального хранилища медиа.

Используется API (DI), Celery-задачами и сервисами (карточка согласования):
один источник правил media_root / max_bytes / allowed_mime, без импортов из
api-слоя в services/workers.
"""

from __future__ import annotations

from pathlib import Path

from app.adapters.storage.local import LocalStorageAdapter
from app.core.config import get_settings


def media_root() -> Path:
    """Корень локального хранилища медиа."""
    settings = get_settings()
    if settings.media_root:
        return Path(settings.media_root)
    # app/services/media_storage.py → parents[3] == корень проекта
    return Path(__file__).resolve().parents[3] / "data" / "media"


def build_media_storage() -> LocalStorageAdapter:
    """Новый адаптер локального хранилища по текущим настройкам."""
    settings = get_settings()
    allowed = {item.strip() for item in settings.media_allowed_mime.split(",")}
    return LocalStorageAdapter(
        media_root(),
        max_bytes=settings.media_max_file_bytes,
        allowed_mime=allowed,
    )
