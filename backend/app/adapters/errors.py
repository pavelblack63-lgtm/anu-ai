"""Ошибки внешних адаптеров (Hermes, LLM).

Единая иерархия, чтобы сервисы MANU не зависели от конкретного транспорта.
"""

from __future__ import annotations


class AdapterError(Exception):
    """Базовая ошибка адаптера."""


class AdapterUnavailable(AdapterError):
    """Адаптер/провайдер не настроен или недоступен."""


class AdapterTimeout(AdapterError):
    """Превышен таймаут вызова."""


class AdapterAuthError(AdapterError):
    """Провайдер отклонил авторизацию (HTTP 401/403)."""


class AdapterResponseError(AdapterError):
    """Провайдер вернул некорректный ответ."""


class CapabilityNotSupported(AdapterError):
    """Запрошенная возможность не поддерживается провайдером."""


class AdapterUncertain(AdapterError):
    """Неизвестно, выполнилось ли действие (нельзя слепо повторять)."""


class AIUnavailable(AdapterError):
    """Нет ни Hermes, ни LLM для выполнения задачи."""


class StorageError(AdapterError):
    """Ошибка локального хранилища медиа."""


class MediaValidationError(AdapterError):
    """Медиа не прошло валидацию (размер, MIME, путь)."""
