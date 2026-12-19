"""Долговечный отзыв access-токенов. Redis читается только для старых записей."""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.models import RevokedAccessToken

logger = logging.getLogger("manu.token_revocation")
KEY_PREFIX = "revoked:jti:"
_legacy_client = None


async def revoke(session: AsyncSession, jti: str, expires_at: datetime) -> None:
    """Сохранить отзыв в транзакции logout вместе с записью аудита."""
    await session.execute(
        delete(RevokedAccessToken).where(RevokedAccessToken.expires_at <= func.now())
    )
    stmt = insert(RevokedAccessToken).values(jti=jti, expires_at=expires_at)
    await session.execute(stmt.on_conflict_do_nothing(index_elements=[RevokedAccessToken.jti]))


async def is_revoked(session: AsyncSession, jti: str) -> bool:
    """Активный отзыв из PostgreSQL не зависит от Redis или процесса API."""
    stored = await session.scalar(
        select(RevokedAccessToken.jti).where(
            RevokedAccessToken.jti == jti, RevokedAccessToken.expires_at > func.now()
        )
    )
    return stored is not None or await _legacy_is_revoked(jti)


async def _legacy_is_revoked(jti: str) -> bool:
    """Сохраняет старые Redis-отзывы до их естественного истечения при обновлении."""
    global _legacy_client
    redis_url = get_settings().redis_url.strip()
    if not redis_url:
        return False

    try:
        if _legacy_client is None:
            from redis.asyncio import Redis

            _legacy_client = Redis.from_url(
                redis_url, socket_timeout=0.25, socket_connect_timeout=0.25
            )
        return bool(await _legacy_client.exists(KEY_PREFIX + jti))
    except Exception:
        # Не логировать DSN/чувствительные данные из исключения клиента.
        logger.warning("Legacy Redis denylist недоступен; отзывы PostgreSQL сохранены")
        return False
