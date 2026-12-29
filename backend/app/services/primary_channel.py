"""Основной канал редакции определяется по Telegram ID, независимо от порядка импорта."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.models import Channel


async def primary_channel(session: AsyncSession) -> Channel | None:
    telegram_id = get_settings().telegram_channel_id
    # Архив Telegram Desktop и Bot API используют разные формы одного ID.
    # При наличии обеих записей выбираем точное совпадение с конфигурацией.
    alternate_id = -1_000_000_000_000 - telegram_id
    return await session.scalar(
        select(Channel)
        .where(Channel.telegram_id.in_((telegram_id, alternate_id)))
        .order_by((Channel.telegram_id == telegram_id).desc())
        .limit(1)
    )


async def is_primary_channel(session: AsyncSession, channel_id: UUID) -> bool:
    channel = await primary_channel(session)
    return channel is not None and channel.id == channel_id
