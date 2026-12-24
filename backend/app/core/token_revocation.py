"""Долговечный отзыв JWT в PostgreSQL, независимо от Redis."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import DURABLE_JTI_PREFIX
from app.domain.models import RevokedAccessToken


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
    # Старые токены могли быть отозваны только в потерянной памяти процесса.
    # При переходе на долговечное хранилище они требуют повторного входа.
    return stored is not None or not jti.startswith(DURABLE_JTI_PREFIX)
