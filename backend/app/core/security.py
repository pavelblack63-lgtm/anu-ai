"""Безопасность: хэширование паролей и JWT (Этап 2).

Пароли — argon2id. Секрет JWT берётся только из окружения; при его
отсутствии выпуск токенов запрещён (fail-closed).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()

# Signed jti distinguishes tokens issued after durable revocation migration.
DURABLE_JTI_PREFIX = "db2:"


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
        # jti — идентификатор конкретного токена для отзыва при logout
        "jti": DURABLE_JTI_PREFIX + uuid.uuid4().hex,
    }
    token = jwt.encode(payload, secret, algorithm=algorithm)
    return token, int((expires - now).total_seconds())


@dataclass(frozen=True)
class TokenClaims:
    """Разобранные claims access-токена."""

    user_id: uuid.UUID
    jti: str | None
    expires_at: datetime


def decode_access_token_claims(
    token: str,
    *,
    secret: str,
    algorithm: str = "HS256",
) -> TokenClaims:
    """Проверяет JWT и возвращает user_id, jti и срок действия."""
    if not secret:
        raise SecurityConfigError("JWT_SECRET не настроен")
    try:
        payload = jwt.decode(token, secret, algorithms=[algorithm])
        user_id = uuid.UUID(str(payload["sub"]))
        expires_ts = int(payload["exp"])
        expires_at = datetime.fromtimestamp(expires_ts, tz=UTC)
        jti_raw = payload.get("jti")
        jti = str(jti_raw) if jti_raw else None
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError) as exc:
        raise TokenError("Недействительный токен") from exc
    return TokenClaims(user_id=user_id, jti=jti, expires_at=expires_at)


def decode_access_token(
    token: str,
    *,
    secret: str,
    algorithm: str = "HS256",
) -> uuid.UUID:
    """Проверяет JWT и возвращает user_id."""
    return decode_access_token_claims(token, secret=secret, algorithm=algorithm).user_id
