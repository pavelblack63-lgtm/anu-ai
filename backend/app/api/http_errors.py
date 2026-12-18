"""Преобразование ошибок адаптеров в HTTP-ответы.

Сообщения не содержат секретов: адаптеры не включают API-ключи в тексты.
"""

from __future__ import annotations

from fastapi import HTTPException, status

from app.adapters.errors import (
    AdapterAuthError,
    AdapterError,
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
    AIUnavailable,
    CapabilityNotSupported,
)


def adapter_error_to_http(exc: AdapterError) -> HTTPException:
    if isinstance(exc, (AdapterUnavailable, AIUnavailable)):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, AdapterTimeout):
        return HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc))
    if isinstance(exc, AdapterAuthError):
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    if isinstance(exc, CapabilityNotSupported):
        return HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc))
    if isinstance(exc, AdapterResponseError):
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
