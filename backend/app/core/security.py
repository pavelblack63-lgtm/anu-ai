"""Безопасность: хэширование паролей и JWT (Этап 2).

Пароли — argon2id. Секрет JWT берётся только из окружения; при его
отсутствии выпуск токенов запрещён (fail-closed).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()


class TokenError(Exception):
    """Токен отсутствует, просрочен или недействителен."""


class SecurityConfigError(Exception):
    """Не задан секрет JWT."""


def hash_password(password: str) -> str:
    """argon2id-хэш пароля."""
    if not password:
        raise ValueError("Пустой пароль")
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Проверка пароля без утечки деталей."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    user_id: uuid.UUID,
    *,
    secret: str,
    algorithm: str = "HS256",
    expires_minutes: int = 60,
) -> tuple[str, int]:
    """Создаёт JWT. Возвращает (token, expires_in_seconds)."""
    if not secret:
        raise SecurityConfigError("JWT_SECRET не настроен")
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=expires_minutes)
    payload = {
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=algorithm)
    return token, int((expires - now).total_seconds())


def decode_access_token(
    token: str,
    *,
    secret: str,
    algorithm: str = "HS256",
) -> uuid.UUID:
    """Проверяет JWT и возвращает user_id."""
    if not secret:
        raise SecurityConfigError("JWT_SECRET не настроен")
    try:
        payload = jwt.decode(token, secret, algorithms=[algorithm])
        return uuid.UUID(str(payload["sub"]))
    except (jwt.InvalidTokenError, KeyError, ValueError) as exc:
        raise TokenError("Недействительный токен") from exc
